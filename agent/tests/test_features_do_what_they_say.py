"""Features that answered "ok" and did nothing, or the wrong thing. Found by using each one end to end, 2026-12-20."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from services.automation import rules_engine as ru


@pytest.fixture()
def rules(tmp_path, monkeypatch):
    monkeypatch.setattr(ru, "_db_path", lambda: tmp_path / "automation.db")
    return ru


@pytest.fixture()
def client():
    import main

    return TestClient(main.app, client=("127.0.0.1", 5000))


@pytest.fixture()
def cfg_file(tmp_path, monkeypatch):
    import runtime_safety as rs

    p = tmp_path / "runtime_config.json"
    p.write_text('{"temperature": 0.3}', encoding="utf-8")
    monkeypatch.setattr(rs, "CONFIG_FILE", p)
    rs.invalidate_config_cache()
    yield p
    rs.invalidate_config_cache()


def test_a_scheduled_rule_fires_when_its_interval_has_passed_and_not_before(rules):
    rules.add_rule("hourly", "schedule", "log", params={"every_minutes": 60})
    rules.add_rule("daily", "schedule", "log")
    rules.set_enabled(rules.add_rule("off", "schedule", "log", params={"every_minutes": 5})["id"], False)
    now = time.time()
    names = lambda r: [x["rule"] for x in r["results"]]  # noqa: E731
    assert names(rules.run_due_schedules(now + 59 * 60)) == []
    assert names(rules.run_due_schedules(now + 61 * 60)) == ["hourly"]
    assert set(names(rules.run_due_schedules(now + 25 * 3600))) == {"hourly", "daily"}


def test_firing_restarts_the_interval(rules):
    rules.add_rule("hourly", "schedule", "log", params={"every_minutes": 60})
    later = time.time() + 61 * 60
    assert rules.run_due_schedules(later)["fired"] == 1
    assert rules.list_rules()[0]["fire_count"] == 1 and rules.list_rules()[0]["last_fired"]


def test_the_scheduler_runs_scheduled_rules(monkeypatch):
    from layla.scheduler import jobs
    from layla.scheduler.registry import create_scheduler

    job = {j.id: j for j in create_scheduler({}).get_jobs()}["automation_schedule"]
    ran = []
    monkeypatch.setattr(ru, "run_due_schedules", lambda: ran.append(1))
    jobs._automation_schedule_job()
    assert ran and job.trigger.interval.total_seconds() == 300


@pytest.mark.parametrize("kind", ["file_created", "file_modified"])
def test_the_watcher_reports_what_actually_happened(tmp_path, monkeypatch, kind):
    from services.memory.knowledge_watcher import KnowledgeWatcher

    f = tmp_path / "note.md"
    f.write_text("hello", encoding="utf-8")
    seen = []
    monkeypatch.setattr(ru, "dispatch_event", lambda ev, payload=None: seen.append((ev, payload)))
    w = KnowledgeWatcher({"knowledge_watch_dirs": [str(tmp_path)]})
    monkeypatch.setattr(w, "_should_ingest", lambda: True)
    monkeypatch.setattr(w, "_ingest_file", lambda p: None)
    monkeypatch.setattr(w._tracker, "has_changed", lambda p: True)
    w._on_file_change(f, kind=kind)
    assert seen == [(kind, {"path": str(f)})]


def test_reindex_on_commit_indexes_the_committed_repo(rules, monkeypatch):
    import services.workspace.repo_indexer as ri

    roots = []
    monkeypatch.setattr(ri, "index_workspace_repo", lambda root: roots.append(root) or {"indexed": 3})
    rules.add_rule("r", "git_commit", "reindex")
    assert rules.dispatch_event("git_commit", {"repo": "C:/work/shelf"})["results"][0]["indexed"] == 3
    rules.add_rule("m", "manual", "reindex")
    assert rules.dispatch_event("manual", {})["results"][0]["ok"] is False
    assert roots == ["C:/work/shelf"]


def test_changing_a_rule_is_local_only(rules, monkeypatch):
    import main

    rid = rules.add_rule("r", "manual", "log")["id"]
    monkeypatch.setattr("services.safety.auth.is_direct_local", lambda *a: False)
    c = TestClient(main.app, client=("127.0.0.1", 5000))
    assert c.delete(f"/automation/rules/{rid}").status_code == 403
    assert c.post(f"/automation/rules/{rid}/enabled?enabled=false").status_code == 403
    assert rules.list_rules()[0]["enabled"] is True


def test_goals_say_so_when_nothing_changed(client, isolated_db):
    gid = client.post("/goals", json={"title": "Finish the shelf"}).json()["goal_id"]
    assert client.post("/goals", json={"title": "  "}).status_code == 400
    assert client.post(f"/goals/{gid}/progress", json={"progress_pct": 40}).status_code == 200
    assert client.post("/goals/nope/progress", json={"progress_pct": 40}).status_code == 404
    assert client.post(f"/goals/{gid}/status", json={"status": "banana"}).status_code == 400
    assert client.post("/goals/nope/status", json={"status": "done"}).status_code == 404
    assert client.get("/goals").json()["goals"][0]["progress_pct"] == 40
    assert client.post(f"/goals/{gid}/status", json={"status": "done"}).status_code == 200
    assert client.get("/goals").json()["goals"] == []


def test_the_response_language_is_saved_alone(client, cfg_file):
    assert client.post("/language/response", json={"language": "German"}).json()["response_language"]
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert set(saved) == {"temperature", "response_language"}, "computed defaults must not be frozen into the file"
    assert client.post("/language/response", json={"language": "klingonese"}).json()["ok"] is False
    assert json.loads(cfg_file.read_text(encoding="utf-8")) == saved


def test_the_obsidian_vault_survives_a_restart(tmp_path, cfg_file, monkeypatch):
    from services.infrastructure import obsidian_sync as ob

    monkeypatch.setattr(ob, "_vault_config", {})
    vault = tmp_path / "vault"
    vault.mkdir()
    assert ob.set_vault_path(str(vault))["ok"]
    assert json.loads(cfg_file.read_text(encoding="utf-8")) == {"temperature": 0.3, "obsidian_vault_path": str(vault)}
