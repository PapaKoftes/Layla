"""
Plugin loader. Scans plugins/*/plugin.yaml and registers skills (and optionally tools).

load_plugins() can run at any time: it first takes back everything plugins registered before, so a plugin that was
changed, removed or switched off (config ``plugins_disabled``) is picked up without a restart. Reading the current
state is current_plugins(); it runs no plugin code.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

logger = logging.getLogger("layla")

from runtime_safety import REPO_ROOT  # noqa: E402 — one owner for the repo_root path

_lock = threading.RLock()
_last: dict | None = None
_tools: set[str] = set()
_skills: set[str] = set()
_capabilities: list[tuple[str, str]] = []


def load_plugins(cfg: dict | None = None) -> dict:
    """
    (Re)load plugins from plugins_dir (default: repo_root/plugins).
    Returns {"skills_added", "tools_added", "capabilities_added", "errors", "plugins"}.
    """
    global _last
    with _lock:
        _unload()
        _last = _load(cfg)
        return _last


def current_plugins(cfg: dict | None = None) -> dict:
    """What is loaded now (loads once if nothing has been loaded yet)."""
    with _lock:
        return _last if _last is not None else load_plugins(cfg)


def _unload() -> None:
    from capabilities.registry import CAPABILITIES
    from layla.skills.registry import SKILLS
    from layla.tools.registry import TOOLS
    from services.infrastructure.mcp_client import clear_plugin_mcp_servers

    for name in _tools:
        TOOLS.pop(name, None)
    for name in _skills:
        SKILLS.pop(name, None)
    for cap, impl_id in _capabilities:
        CAPABILITIES[cap] = [i for i in CAPABILITIES.get(cap, []) if i.id != impl_id]
    _tools.clear()
    _skills.clear()
    _capabilities.clear()
    clear_plugin_mcp_servers()


def _register_tools(name: str, tools_module: Path, errors: list[str]) -> int:
    """Run a plugin's register(tools). It gets a copy, so it can add tools but not replace one that exists."""
    import importlib.util

    from layla.tools.registry import TOOLS

    spec = importlib.util.spec_from_file_location(f"plugin_{name}_tools", tools_module)
    mod = importlib.util.module_from_spec(spec)
    # From source, not through the .pyc cache, which misses a same-size edit within the same second.
    exec(spec.loader.source_to_code(tools_module.read_bytes(), str(tools_module)), mod.__dict__)
    if not hasattr(mod, "register"):
        return 0
    offered, added = dict(TOOLS), 0
    mod.register(offered)
    for tool, entry in offered.items():
        if tool not in TOOLS:
            TOOLS[tool] = entry
            _tools.add(tool)
            added += 1
        elif entry is not TOOLS[tool]:
            errors.append(f"{name}.tools: {tool} already exists; the plugin's version was not used")
    return added


def _load(cfg: dict | None) -> dict:
    plugins_dir = REPO_ROOT / "plugins"
    raw = (cfg or {}).get("plugins_dir")
    if raw:
        plugins_dir = Path(raw).expanduser().resolve()

    result = {"skills_added": 0, "tools_added": 0, "capabilities_added": 0, "errors": [], "plugins": []}
    disabled = {str(p) for p in ((cfg or {}).get("plugins_disabled") or [])}

    # A6a: executing a plugin's tools.py runs ARBITRARY Python in Layla's main process. That must
    # be opt-in — default OFF — so merely dropping a directory into plugins/ (or sharing a
    # malicious plugin) can't silently gain code execution at startup. Prompt-only skills/
    # capabilities (declarative text) still load; only the code path is gated. Set
    # plugins_enabled=true (an explicit operator action) to allow plugin code.
    _plugin_code_allowed = bool((cfg or {}).get("plugins_enabled", False))

    if not plugins_dir.exists():
        return result

    for plugin_path in sorted(plugins_dir.iterdir()):
        # "_name" / ".name" folders are templates and examples (plugins/_example, agent/plugins/_template),
        # never live plugins.
        if not plugin_path.is_dir() or plugin_path.name.startswith(("_", ".")):
            continue
        manifest_path = plugin_path / "plugin.yaml"
        if not manifest_path.exists():
            continue
        try:
            import yaml

            raw_yaml = manifest_path.read_text(encoding="utf-8")
            if len(raw_yaml) > 256_000:
                result["errors"].append(f"{plugin_path.name}: plugin.yaml too large, skipped")
                continue
            data = yaml.safe_load(raw_yaml)
        except Exception as e:
            result["errors"].append(f"{plugin_path.name}: yaml parse failed: {e}")
            continue
        if not isinstance(data, dict):
            result["errors"].append(f"{plugin_path.name}: plugin.yaml must be a mapping at root")
            continue

        name = data.get("name") or plugin_path.name
        row = {"id": plugin_path.name, "name": str(name), "description": str(data.get("description") or ""),
               "version": str(data.get("version") or ""), "enabled": plugin_path.name not in disabled}
        result["plugins"].append(row)
        if not row["enabled"]:
            continue
        skills = data.get("skills") or []
        tools = data.get("tools") or []
        capabilities = data.get("capabilities") or []

        # BL-153: MCP-only plugins — register any MCP stdio servers this plugin declares.
        mcp_servers = data.get("mcp_servers") or []
        if mcp_servers and isinstance(mcp_servers, list):
            try:
                from services.infrastructure.mcp_client import register_plugin_mcp_servers
                n = register_plugin_mcp_servers([s for s in mcp_servers if isinstance(s, dict)])
                if n:
                    result.setdefault("mcp_servers", 0)
                    result["mcp_servers"] += n
            except Exception as e:
                result["errors"].append(f"{name}: mcp_servers register failed: {e}")
        if skills and not isinstance(skills, list):
            result["errors"].append(f"{name}: skills must be a list")
            skills = []
        if tools and not isinstance(tools, list):
            result["errors"].append(f"{name}: tools must be a list")
            tools = []
        if capabilities and not isinstance(capabilities, list):
            result["errors"].append(f"{name}: capabilities must be a list")
            capabilities = []

        for s in skills:
            if isinstance(s, dict) and s.get("name") and s.get("tools"):
                try:
                    from layla.skills.registry import SKILLS
                    skill_name = (s.get("name") or "").strip()
                    if skill_name and skill_name not in SKILLS:
                        SKILLS[skill_name] = {
                            "description": s.get("description", ""),
                            "tools": s["tools"] if isinstance(s["tools"], list) else [],
                            "execution_steps": s.get("execution_steps", []),
                        }
                        _skills.add(skill_name)
                        result["skills_added"] += 1
                except Exception as e:
                    result["errors"].append(f"{name}.{s.get('name', '?')}: {e}")

        if tools:
            try:
                tools_module = plugin_path / "tools.py"
                if tools_module.exists() and not _plugin_code_allowed:
                    result["errors"].append(
                        f"{name}.tools: plugin code NOT executed — set plugins_enabled=true to allow "
                        f"plugins to run Python (default off for safety)."
                    )
                    logger.warning("plugin '%s' has tools.py but plugins_enabled is off — skipping code exec", name)
                elif tools_module.exists():
                    result["tools_added"] += _register_tools(name, tools_module, result["errors"])
            except Exception as e:
                result["errors"].append(f"{name}.tools: {e}")

        for c in capabilities:
            if not isinstance(c, dict):
                result["errors"].append(f"{name}.capabilities: entry is not an object, skipped")
                continue
            cap_name = (c.get("capability") or "").strip()
            impl_id = (c.get("id") or "").strip()
            if not cap_name or not impl_id:
                result["errors"].append(f"{name}.capabilities: missing capability or id, skipped")
                continue
            if len(cap_name) > 120 or len(impl_id) > 120:
                result["errors"].append(f"{name}.capabilities.{impl_id}: id/capability too long, skipped")
                continue
            try:
                from capabilities.registry import CAPABILITIES, CapabilityImpl, register_implementation

                deps = c.get("dependencies")
                if not isinstance(deps, list):
                    deps = []
                impl = CapabilityImpl(
                    id=impl_id,
                    package=str(c.get("package") or "")[:200],
                    module_path=str(c.get("module_path") or "layla.tools.registry")[:300],
                    description=str(c.get("description") or "")[:2000],
                    min_python=str(c.get("min_python") or "3.11")[:20],
                    dependencies=[str(x)[:120] for x in deps[:50]],
                    config_keys=list(c.get("config_keys") or []) if isinstance(c.get("config_keys"), list) else [],
                    is_default=bool(c.get("is_default", False)),
                )
                if any(i.id == impl_id for i in CAPABILITIES.get(cap_name, [])):
                    result["errors"].append(f"{name}.capabilities.{impl_id}: already exists, skipped")
                    continue
                register_implementation(cap_name, impl)
                _capabilities.append((cap_name, impl_id))
                result["capabilities_added"] += 1
            except Exception as e:
                result["errors"].append(f"{name}.capabilities.{impl_id}: {e}")

    if _tools:
        from layla.tools.registry import validate_tools_registry

        validate_tools_registry()  # fills in the description, category and risk a plugin left out
    return result
