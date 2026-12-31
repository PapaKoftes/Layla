"""Update Layla when installed from a release ZIP (no git). Dev installs keep using `auto_updater.apply_update` (git pull)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

logger = logging.getLogger("layla")


def is_installed_mode() -> bool:
    """True when launcher/installer set per-user data dir (packaged Windows install)."""
    return bool((os.environ.get("LAYLA_DATA_DIR") or "").strip())


def install_root() -> Path:
    """Directory containing `agent/` (repo root in dev, ``%LOCALAPPDATA%\\Programs\\Layla`` when packaged)."""
    raw = (os.environ.get("LAYLA_INSTALL_ROOT") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    # agent/services/this_file.py -> agent -> parent
    return Path(__file__).resolve().parent.parent.parent


def fetch_latest_release(repo: str) -> dict | None:
    repo = (repo or "").strip().strip("/")
    if not repo or "/" not in repo:
        return None
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        req = Request(url, headers={"User-Agent": "layla-local-updater"})
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        logger.warning("fetch_latest_release failed: %s", e)
        return None


def _pick_zip_asset(assets: list, *, preferred_version: str = "") -> dict | None:
    """
    Pick the best ZIP asset from a GitHub release.

    Preference order:
    - name contains the preferred_version (if provided)
    - name contains 'layla'
    - name contains 'agent'
    - fallback: first .zip
    """
    zips = [a for a in (assets or []) if str(a.get("name", "")).lower().endswith(".zip")]
    if not zips:
        return None
    pv = (preferred_version or "").strip().lower()
    def _score(a: dict) -> tuple[int, int, int]:
        name = str(a.get("name", "")).lower()
        return (
            1 if pv and pv in name else 0,
            1 if "layla" in name else 0,
            1 if "agent" in name else 0,
        )
    return sorted(zips, key=_score, reverse=True)[0]


def _expected_sha256(assets: list, name: str) -> str:
    """The SHA256 the release lists for ``name`` in its SHA256SUMS.txt (written by build_installer.ps1), or ""."""
    sums = next((a for a in (assets or []) if str(a.get("name", "")) == "SHA256SUMS.txt"), None)
    if not sums or not sums.get("browser_download_url"):
        return ""
    try:
        req = Request(str(sums["browser_download_url"]), headers={"User-Agent": "layla-local-updater"})
        with urlopen(req, timeout=60) as resp:
            text = resp.read(65536).decode("utf-8", "replace")
    except Exception as e:
        logger.warning("SHA256SUMS.txt fetch failed: %s", e)
        return ""
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and len(parts[0]) == 64:
            return parts[0].lower()
    return ""


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def assert_zip_extract_safe(zf: zipfile.ZipFile, dest: Path) -> None:
    """Raise ValueError if any archive member would extract outside ``dest`` (zip slip)."""
    dest_res = dest.resolve()
    for member in zf.infolist():
        name = member.filename or ""
        if name.startswith("/") or ".." in Path(name).parts:
            raise ValueError(f"unsafe_zip_entry:{name!r}")
        resolved = (dest / name).resolve()
        resolved.relative_to(dest_res)


def find_agent_package_in_extract(extract_root: Path) -> Path | None:
    """Locate the `agent` tree (main.py + agent_loop.py + services/)."""
    for main in sorted(extract_root.rglob("main.py")):
        d = main.parent
        try:
            if (d / "agent_loop.py").is_file() and (d / "services").is_dir():
                return d
        except OSError:
            continue
    return None


def apply_release_update() -> dict:
    """Download latest release ZIP, merge `agent/` into install tree, run DB migrate."""
    import runtime_safety as rs
    from services.infrastructure.auto_updater import check_update
    from version import __version__

    cfg = rs.load_config()
    repo = str(cfg.get("github_repo") or "").strip()
    if not repo:
        return {"ok": False, "error": "github_repo_not_configured"}

    chk = check_update(__version__, repo)
    if not chk or not chk.get("ok"):
        return chk or {"ok": False, "error": "update_check_failed"}
    if not chk.get("update_available"):
        return {"ok": True, "message": "Already up to date", "restart_required": False}

    payload = fetch_latest_release(repo)
    if not payload:
        return {"ok": False, "error": "release_fetch_failed"}
    asset = _pick_zip_asset(payload.get("assets") or [], preferred_version=str(chk.get("latest_version") or ""))
    if not asset or not asset.get("browser_download_url"):
        return {"ok": False, "error": "no_zip_asset_in_release"}

    dest_agent = install_root() / "agent"
    try:
        dest_agent = dest_agent.resolve()
    except OSError:
        pass
    if not dest_agent.is_dir():
        return {"ok": False, "error": "agent_dir_not_found"}

    url = str(asset["browser_download_url"])
    # The zip replaces Layla's own code, so it must match the checksum the release build listed for it.
    expected = _expected_sha256(payload.get("assets") or [], str(asset.get("name") or ""))
    if not expected:
        return {"ok": False, "error": "no_checksum_for_update_zip"}
    data_dir = rs.resolve_layla_data_dir()
    staging_parent = (data_dir or dest_agent.parent) / "updates"
    staging_parent.mkdir(parents=True, exist_ok=True)
    zpath = staging_parent / "layla_release_download.zip"

    try:
        req = Request(url, headers={"User-Agent": "layla-local-updater"})
        with urlopen(req, timeout=600) as resp, open(zpath, "wb") as out:
            shutil.copyfileobj(resp, out)
    except Exception as e:
        return {"ok": False, "error": f"download_failed: {e}"}
    got = _file_sha256(zpath)
    if got != expected:
        zpath.unlink(missing_ok=True)
        logger.error("update zip checksum mismatch: expected %s, got %s", expected, got)
        return {"ok": False, "error": "update_zip_checksum_mismatch"}

    try:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            with zipfile.ZipFile(zpath, "r") as zf:
                try:
                    assert_zip_extract_safe(zf, tdp)
                except ValueError as ve:
                    return {"ok": False, "error": str(ve)}
                zf.extractall(tdp)
            new_agent = find_agent_package_in_extract(tdp)
            if not new_agent:
                return {"ok": False, "error": "agent_tree_not_found_in_zip"}
            # Build manifest of new files for stale cleanup.
            new_files: set[Path] = set()
            for root, _dirs, files in os.walk(new_agent):
                rel = Path(root).relative_to(new_agent)
                for fn in files:
                    new_files.add((rel / fn))

            # Remove stale files in destination (safe subset).
            # This avoids old modules lingering when a file is deleted in a new release.
            try:
                for root, _dirs, files in os.walk(dest_agent):
                    rel_root = Path(root).relative_to(dest_agent)
                    for fn in files:
                        rel = rel_root / fn
                        if rel in new_files:
                            continue
                        if rel.suffix.lower() not in (".py", ".json", ".md", ".txt", ".js", ".css", ".html", ".svg"):
                            continue
                        try:
                            (dest_agent / rel).unlink(missing_ok=True)
                        except Exception:
                            pass
            except Exception:
                pass

            for root, _dirs, files in os.walk(new_agent):
                rel = Path(root).relative_to(new_agent)
                target_dir = dest_agent / rel
                target_dir.mkdir(parents=True, exist_ok=True)
                for fn in files:
                    try:
                        shutil.copy2(Path(root) / fn, target_dir / fn)
                    except PermissionError as pe:
                        return {"ok": False, "error": f"permission_denied: {pe}", "hint": "This Layla was installed for all users (Program Files). Run the new installer to update it."}
    finally:
        try:
            zpath.unlink(missing_ok=True)
        except Exception:
            try:
                if zpath.exists():
                    zpath.unlink()
            except Exception:
                pass

    try:
        rs.invalidate_config_cache()
    except Exception:
        pass
    try:
        from layla.memory.migrations import migrate

        migrate()
    except Exception as e:
        logger.warning("post-update migrate: %s", e)

    return {
        "ok": True,
        "message": "Release files merged into agent/. Restart Layla to load the new build.",
        "restart_required": True,
    }
