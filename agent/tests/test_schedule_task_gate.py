"""A scheduled job calls its tool directly, so a tool that needs approval must never become one."""
import pytest

import runtime_safety
from layla.tools.impl import automation
from layla.tools.registry import TOOLS

GATED = sorted({n for n, m in TOOLS.items() if m.get("require_approval") or m.get("dangerous")}
               | (set(runtime_safety.DANGEROUS_TOOLS) & set(TOOLS)))


@pytest.fixture()
def jobs(monkeypatch):
    added = []

    class Scheduler:
        def add_job(self, fn, trigger, id, replace_existing):
            added.append(id)

    monkeypatch.setattr(automation, "_get_scheduler", Scheduler)
    monkeypatch.setattr(automation, "_SCHEDULED_JOBS", {})
    return added


def test_no_gated_tool_can_be_scheduled(jobs):
    assert {"shell", "write_file", "run_python"} <= set(GATED), "PROBE BROKEN"
    got = {n: automation.schedule_task(n) for n in GATED}
    assert [n for n, r in got.items() if r.get("reason") != "not_schedulable"] == [] and jobs == []


def test_a_harmless_tool_still_can(jobs):
    assert automation.schedule_task("list_dir", {"path": "."}, cron_expr="0 8 * * *")["ok"] and len(jobs) == 1


def test_a_denied_tool_cannot(jobs, monkeypatch):
    base = runtime_safety.load_config()
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {**base, "tools_deny": ["list_*"]})
    assert "tools_deny" in automation.schedule_task("list_dir")["error"] and jobs == []


def test_the_http_route_is_covered_too(jobs):
    from fastapi.testclient import TestClient

    import main

    r = TestClient(main.app, client=("127.0.0.1", 5000)).post("/schedule", json={"tool_name": "shell", "args": {}})
    assert r.json()["reason"] == "not_schedulable" and jobs == []


@pytest.mark.parametrize("gone", [True, False])
def test_only_a_client_that_left_is_not_a_server_error(gone):
    import asyncio

    from starlette.requests import Request

    import main

    async def receive():
        if gone:
            return {"type": "http.disconnect"}
        await asyncio.sleep(60)

    async def call_next(_):
        raise RuntimeError("No response returned.")

    req = Request({"type": "http", "method": "GET", "path": "/x", "headers": []}, receive)
    if gone:
        assert asyncio.run(main.trace_id_middleware(req, call_next)).status_code == 499
    else:
        with pytest.raises(RuntimeError):
            asyncio.run(main.trace_id_middleware(req, call_next))
