"""Release ZIP layout helper tests."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from services.infrastructure.release_updater import assert_zip_extract_safe, find_agent_package_in_extract


def test_assert_zip_extract_safe_rejects_zip_slip(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "x")
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        with pytest.raises(ValueError, match="unsafe_zip_entry"):
            assert_zip_extract_safe(zf, tmp_path)


def test_find_agent_package_in_extract(tmp_path: Path) -> None:
    agent = tmp_path / "nested" / "Layla" / "agent"
    (agent / "services").mkdir(parents=True)
    (agent / "main.py").write_text("#", encoding="utf-8")
    (agent / "agent_loop.py").write_text("#", encoding="utf-8")
    found = find_agent_package_in_extract(tmp_path)
    assert found == agent.resolve()


def _fake_release(tmp_path: Path, monkeypatch, *, sums: str | None, version: str = "9.9.9"):
    """A release laid out the way build_installer.ps1 + release.yml publish it, served from file:// URLs."""
    import hashlib
    import zipfile

    import runtime_safety as rs
    from services.infrastructure import auto_updater
    from services.infrastructure import release_updater as ru

    name = f"Layla-agent-{version}.zip"
    zpath = tmp_path / "rel" / name
    zpath.parent.mkdir()
    with zipfile.ZipFile(zpath, "w") as zf:   # git archive --format=zip HEAD agent -> entries under agent/
        zf.writestr("agent/main.py", "# new build\n")
        zf.writestr("agent/agent_loop.py", "")
        zf.writestr("agent/services/__init__.py", "")
    digest = hashlib.sha256(zpath.read_bytes()).hexdigest()
    assets = [{"name": name, "browser_download_url": zpath.as_uri()}]
    if sums is not None:
        s = tmp_path / "rel" / "SHA256SUMS.txt"
        s.write_text(sums.format(digest=digest, name=name), encoding="ascii")
        assets.append({"name": "SHA256SUMS.txt", "browser_download_url": s.as_uri()})

    root = tmp_path / "install"
    (root / "agent").mkdir(parents=True)
    (root / "agent" / "main.py").write_text("# old build\n", encoding="utf-8")
    monkeypatch.setattr(rs, "load_config", lambda: {"github_repo": "o/r"})
    monkeypatch.setattr(rs, "resolve_layla_data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(auto_updater, "check_update",
                        lambda *a, **k: {"ok": True, "update_available": True, "latest_version": version})
    monkeypatch.setattr(ru, "fetch_latest_release", lambda repo: {"assets": assets})
    monkeypatch.setattr(ru, "install_root", lambda: root)
    return ru, root


def test_update_installs_a_zip_whose_checksum_matches(tmp_path: Path, monkeypatch) -> None:
    ru, root = _fake_release(tmp_path, monkeypatch, sums="{digest}  {name}\n")
    r = ru.apply_release_update()
    assert r.get("ok") is True, r
    assert (root / "agent" / "main.py").read_text() == "# new build\n"


def test_update_refuses_a_zip_that_does_not_match_or_has_no_checksum(tmp_path: Path, monkeypatch) -> None:
    ru, root = _fake_release(tmp_path, monkeypatch, sums="{z}  {name}\n".replace("{z}", "0" * 64))
    assert ru.apply_release_update().get("error") == "update_zip_checksum_mismatch"
    assert (root / "agent" / "main.py").read_text() == "# old build\n", "a mismatched zip was installed"


def test_update_refuses_a_release_without_checksums(tmp_path: Path, monkeypatch) -> None:
    ru, root = _fake_release(tmp_path, monkeypatch, sums=None)
    assert ru.apply_release_update().get("error") == "no_checksum_for_update_zip"
    assert (root / "agent" / "main.py").read_text() == "# old build\n"
