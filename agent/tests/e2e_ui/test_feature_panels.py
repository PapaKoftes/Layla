"""Automation rules and "How you work": each is used the way an operator would, against the real server."""
from __future__ import annotations

import json
import urllib.request

import pytest

try:
    import pytest_playwright  # noqa: F401
    from playwright.sync_api import Page, expect
except ImportError:
    pytest.skip("e2e_ui: see requirements-e2e.txt", allow_module_level=True)

from tests.e2e_ui.test_ui_smoke import _dismiss_wizard

pytestmark = pytest.mark.e2e_ui


def _get(url: str) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=15).read())


def _open(page: Page, base_url: str, group: str, action: str, panel: str):
    _dismiss_wizard(page)
    page.on("dialog", lambda d: d.accept())
    page.goto(f"{base_url}/ui", wait_until="domcontentloaded", timeout=90000)
    expect(page.locator("#msg-input")).to_be_visible(timeout=45000)
    page.locator(f"#{group} > summary").click()
    page.locator(f'#{group} [data-action="{action}"]').click()
    expect(page.locator(f"{panel} .mac-item").first).to_be_visible(timeout=15000)
    return page.locator(panel)


def test_an_automation_rule_can_be_added_switched_off_and_deleted(page: Page, base_url: str) -> None:
    panel = _open(page, base_url, "sidebar-group-work", "openAutomation", "#automation")
    panel.locator('[name="name"]').fill("e2e <b>rule</b>")
    panel.locator('[name="event"]').select_option("schedule")
    panel.locator('[name="action"]').select_option("reindex")
    panel.get_by_role("button", name="Add rule").click()
    expect(panel.locator(".auto-msg")).to_have_text("Say which folder to re-index.")
    panel.locator('[name="root"]').fill("C:/projects/shelf")
    panel.locator('[name="every_minutes"]').fill("60")
    panel.get_by_role("button", name="Add rule").click()

    row = panel.locator("[data-rule]", has_text="e2e <b>rule</b>")
    expect(row).to_contain_text("every 60 min")
    row.locator(".auto-on").click()
    expect(row.locator(".auto-on")).not_to_be_checked()

    def stored():
        return [r for r in _get(f"{base_url}/automation/rules")["rules"] if r["name"] == "e2e <b>rule</b>"]

    page.wait_for_function("() => !document.querySelector('#automation .auto-on').checked")
    with page.expect_response(lambda r: r.request.method == "GET" and r.url.endswith("/automation/rules")):
        panel.locator(".sysdiag-refresh").click()
    assert [(r["event"], r["params"], r["enabled"]) for r in stored()] == [
        ("schedule", {"every_minutes": 60, "root": "C:/projects/shelf"}, False)]
    row.locator(".mac-del").click()
    expect(row).to_have_count(0)
    assert stored() == []
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()


def test_a_note_about_how_you_work_reaches_what_layla_is_told(page: Page, base_url: str) -> None:
    panel = _open(page, base_url, "sidebar-group-memory", "openManual", "#operating-manual")
    panel.locator('[name="text"]').fill("e2e prefers short answers")
    panel.get_by_role("button", name="Add note").click()
    row = panel.locator("[data-note]", has_text="e2e prefers short answers")
    expect(row).to_have_count(1)
    assert "e2e prefers short answers" in _get(f"{base_url}/manual/summary")["summary"]
    row.locator(".mac-del").click()
    expect(row).to_have_count(0)
    assert "e2e prefers" not in _get(f"{base_url}/manual/summary")["summary"]


def test_a_tool_can_be_reserved_for_an_aspect_and_released(page: Page, base_url: str) -> None:
    panel = _open(page, base_url, "sidebar-group-layla", "openToolLocks", "#tool-locks")
    panel.locator('[name="token"]').fill("no_such_tool")
    panel.get_by_role("button", name="Reserve").click()
    expect(panel.locator(".sysdiag-err")).to_have_text("Choose who may use it.")
    panel.get_by_label("Brigid").check()
    panel.get_by_role("button", name="Reserve").click()
    expect(panel.locator(".sysdiag-err")).to_contain_text("no such tool")
    panel.locator('[name="token"]').fill("generate_gcode")
    panel.get_by_role("button", name="Reserve").click()
    row = panel.locator('[data-lock="generate_gcode"]')
    expect(row).to_contain_text("Only Brigid · 1 tool")
    assert _get(f"{base_url}/aspects/tool-locks")["locks"] == {"generate_gcode": ["brigid"]}
    row.locator(".mac-del").click()
    expect(row).to_have_count(0)
    assert _get(f"{base_url}/aspects/tool-locks")["locks"] == {}


def test_a_goal_can_be_moved_paused_resumed_and_finished(page: Page, base_url: str) -> None:
    panel = _open(page, base_url, "sidebar-group-work", "openGoals", "#goals")
    panel.locator('[name="title"]').fill("e2e <i>shelf</i>")
    panel.get_by_role("button", name="Add goal").click()
    row = panel.locator("[data-goal]", has_text="e2e <i>shelf</i>")
    row.locator('[name="pct"]').fill("40")
    row.locator('[name="note"]').fill("cut the sides")
    row.get_by_role("button", name="Update").click()
    expect(row).to_contain_text("40% · on track")
    expect(row).to_contain_text("Last note: cut the sides")
    row.get_by_role("button", name="Pause").click()
    expect(row).to_contain_text("paused")
    row.get_by_role("button", name="Resume").click()
    expect(row).to_contain_text("40% · on track")
    row.get_by_role("button", name="Done").click()
    expect(row).to_have_count(0)
    got = _get(f"{base_url}/goals")
    assert "e2e <i>shelf</i>" not in [g["title"] for g in got["goals"] + got["paused"]]


@pytest.mark.parametrize("width", [800, 1024, 1211, 1440])
def test_the_page_is_never_wider_than_the_window(page: Page, base_url: str, width: int) -> None:
    _dismiss_wizard(page)
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{base_url}/ui", wait_until="load", timeout=90000)
    expect(page.locator("#msg-input")).to_be_visible(timeout=45000)
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    box = page.locator('.topbar [data-action="toggleRightPanel"]').bounding_box()
    assert box and box["x"] + box["width"] <= width


def test_an_aspect_can_be_switched_off_and_on_without_a_reload(page: Page, base_url: str) -> None:
    panel = _open(page, base_url, "sidebar-group-layla", "openAspectSwitch", "#aspect-switch")
    boxes = {a: panel.locator(f'input[value="{a}"]') for a in ("morrigan", "brigid")}
    for box in boxes.values():
        box.uncheck()
    expect(page.locator("#btn-morrigan")).to_be_hidden()
    expect(page.locator("#btn-brigid")).to_have_count(0)
    expect(page.locator("#sidebar-voices-active")).not_to_contain_text("Morrigan")
    assert {a["id"] for a in _get(f"{base_url}/aspects")["aspects"] if not a["enabled"]} == {"morrigan", "brigid"}
    for box in boxes.values():
        box.check()
    expect(page.locator("#btn-brigid")).to_have_count(1)
    expect(page.locator("#aspect-opt-morrigan")).not_to_have_attribute("style", "display: none;")


def _ready(page: Page, base_url: str) -> None:
    _dismiss_wizard(page)
    page.on("dialog", lambda d: d.accept())
    page.goto(f"{base_url}/ui", wait_until="domcontentloaded", timeout=90000)
    expect(page.locator("#msg-input")).to_be_visible(timeout=45000)


def test_a_forked_chat_can_be_compared_with_its_original(page: Page, base_url: str) -> None:
    from layla.memory import conversations as C  # same data dir as the server (LAYLA_DATA_DIR is inherited)

    C.create_conversation("e2e-root", title="Shelf plan")
    for role, text in (("user", "Plan a shelf"), ("assistant", "Oak or pine?")):
        C.append_conversation_message("e2e-root", role, text)
    fork = C.fork_conversation("e2e-root", new_title="Shelf in oak")
    C.append_conversation_message("e2e-root", "user", "Pine <i>please</i>")
    C.append_conversation_message(fork["id"], "user", "Oak please")
    _ready(page, base_url)
    row = page.locator(f'[data-conv-id="{fork["id"]}"]')
    expect(row).to_have_count(1, timeout=15000)
    expect(page.locator('[data-conv-id="e2e-root"] button', has_text="⇄")).to_have_count(0)
    row.locator("button", has_text="⇄").dispatch_event("click")
    panel = page.locator("#branches")
    expect(panel.locator(".sysdiag-muted")).to_have_text("2 messages in common, then:")
    expect(panel.locator(".mac-item").nth(0)).to_contain_text("Oak please")
    expect(panel.locator(".mac-item").nth(1)).to_contain_text("Pine <i>please</i>")


def test_decisions_are_searchable_and_a_learned_skill_can_be_forgotten(page: Page, base_url: str) -> None:
    from services.memory import decision_memory as dm
    from services.skills import skill_acquisition as sa
    from tests.test_skill_acquisition import _RUN

    assert sa.acquire_from_run(_RUN, name="e2e-skill")["ok"], "PROBE BROKEN"
    for goal, chosen in (("Which wood for the shelf", "Oak"), ("Which glue to use", "PVA")):
        dm.record_decision(goal, chosen)
    _ready(page, base_url)
    page.evaluate("window.openIntelligence ? window.openIntelligence() : document.querySelector('[data-action=\"openIntelligence\"]').click()")
    panel = page.locator("#intelligence")
    expect(panel.locator(".intel-dlist")).to_contain_text("Which glue to use", timeout=15000)
    panel.locator(".intel-dsearch").fill("shelf")
    expect(panel.locator(".intel-dlist")).not_to_contain_text("glue")
    expect(panel.locator(".intel-dlist")).to_contain_text("Which wood for the shelf")
    panel.locator('[data-forget="e2e-skill"]').click()
    expect(panel.locator('[data-forget="e2e-skill"]')).to_have_count(0)
    assert sa.get_learned_skill("e2e-skill") is None


def test_a_memory_conflict_can_be_settled(page: Page, base_url: str) -> None:
    from services.memory.consistency_guard import list_conflicts
    from tests.test_consistency_guard import _flagged, _left

    old, new, _cid = _flagged("The e2e retry limit is 3 attempts before giving up", "The e2e retry limit is 5 attempts before giving up")
    _ready(page, base_url)
    page.evaluate("document.querySelector('[data-action=\"runMemorySelfCheck\"]').click()")
    row = page.locator("[data-conflict]", has_text="e2e retry limit")
    expect(row).to_have_count(1, timeout=30000)
    row.locator('[data-keep="new"]').dispatch_event("click")
    expect(row).to_have_count(0)
    assert new in _left() and old not in _left() and list_conflicts() == []


def test_a_tool_can_be_switched_off_for_everyone(page: Page, base_url: str) -> None:
    panel = _open(page, base_url, "sidebar-group-layla", "openToolLocks", "#tool-locks")
    panel.locator('[name="token"]').fill("wiki_search")
    panel.get_by_role("button", name="Switch off for all").click()
    row = panel.locator('[data-off="wiki_search"]')
    expect(row).to_contain_text("Switched off · 1 tool")
    assert _get(f"{base_url}/aspects/tool-locks")["off"] == ["wiki_search"]
    row.locator(".mac-del").click()
    expect(row).to_have_count(0)
    assert _get(f"{base_url}/aspects/tool-locks")["off"] == []


def test_a_plugin_dropped_in_is_picked_up_and_can_be_switched_off(page: Page, base_url: str, tmp_path) -> None:
    import os
    from pathlib import Path

    (tmp_path / "shelf").mkdir()
    (tmp_path / "shelf" / "plugin.yaml").write_text("name: Shelf <b>helper</b>\nversion: 1.2.0\n", encoding="utf-8")
    cfg = Path(os.environ["LAYLA_DATA_DIR"]) / "runtime_config.json"
    before = cfg.read_text(encoding="utf-8-sig") if cfg.exists() else "{}"
    cfg.write_text(json.dumps({**json.loads(before), "plugins_dir": str(tmp_path)}), encoding="utf-8")
    _ready(page, base_url)
    page.locator("#sidebar-group-layla > summary").click()
    page.locator('[data-action="openPlugins"]').click()
    panel = page.locator("#plugins")
    box = panel.locator('input[value="shelf"]')
    for _ in range(40):  # the server re-reads its config file every few seconds
        panel.get_by_role("button", name="Reload plugins").click()
        page.wait_for_timeout(250)
        if box.count():
            break
    expect(panel.locator(".mac-name")).to_have_text("Shelf <b>helper</b>")
    with page.expect_response(lambda r: r.url.endswith("/plugins/shelf/enabled")) as switched:
        box.uncheck()
    assert switched.value.ok
    expect(box).not_to_be_checked()
    assert [p["enabled"] for p in _get(f"{base_url}/plugins")["plugins"]] == [False]
    box.check()
    expect(box).to_be_checked()
