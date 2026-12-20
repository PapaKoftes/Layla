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
