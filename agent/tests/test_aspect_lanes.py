"""Expert lanes: who answers, what an aspect does outside her field, when a council sits, and that a doc's
aspect reaches retrieval. Asserts the mapping (which aspect), not just that something was returned."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import orchestrator
from services.personality import lanes

FEEDS = "What feeds and speeds for a 6 mm two-flute end mill in aluminium?"
SPAN = "Should I use an Arduino or write a Python service to drive the stepper motor?"


@pytest.fixture()
def aspects():
    return [a for a in orchestrator._load_aspects() if not a.get("custom")]


def _by(aspects, aid):
    return next(a for a in aspects if a["id"] == aid)


def test_every_aspect_declares_a_complete_lane(aspects):
    for a in aspects:
        ln = lanes.lane(a)
        for key in ("fields", "signals", "school", "background", "evidence"):
            assert ln.get(key), f"{a['id']} lane lacks {key}"


def test_no_field_has_two_owners(aspects):
    seen: dict[str, str] = {}
    for a in aspects:
        for f in lanes.lane(a)["fields"]:
            assert f not in seen, f"{f!r} owned by both {seen.get(f)} and {a['id']}"
            seen[f] = a["id"]


@pytest.mark.parametrize(("msg", "aid"), [
    (FEEDS, "brigid"),
    ("Refactor this Python module to use async", "morrigan"),
    ("Is this p-value meaningful with n=12?", "nyx"),
    ("brainstorm a logo and a brand name", "eris"),
    ("what does the GDPR say about consent", "lilith"),
])
def test_unforced_request_goes_to_the_field_owner(msg, aid):
    assert orchestrator.select_aspect(msg)["id"] == aid


@pytest.mark.parametrize("msg", ["Morrigan, " + FEEDS, "@morrigan " + FEEDS, "hey Morrigan " + FEEDS])
def test_an_aspect_spoken_to_by_name_answers_even_outside_her_field(msg):
    assert orchestrator.select_aspect(msg)["id"] == "morrigan"


def test_a_shell_echo_is_not_an_address(aspects):
    assert lanes.addressed("echo hello world", aspects) is None


def test_forced_aspect_is_never_overridden():
    assert orchestrator.select_aspect(FEEDS, force_aspect="echo")["id"] == "echo"


def test_outside_her_field_she_names_the_owner_and_offers_to_switch(aspects):
    r = lanes.route_for_turn(_by(aspects, "morrigan"), FEEDS, aspects, {})
    assert r["out_of_lane"]["id"] == "brigid"
    assert "Outside my field:" in r["directive"] and "switch to Brigid" in r["directive"]
    assert lanes.route_for_turn(_by(aspects, "brigid"), FEEDS, aspects, {})["directive"] == ""


@pytest.mark.parametrize("msg", ["hello", "thanks!", "what's the capital of France?"])
def test_small_talk_gets_no_lane_directive(aspects, msg):
    for a in aspects:
        assert lanes.route_for_turn(a, msg, aspects, {})["directive"] == ""


def test_council_sits_only_on_a_judgement_across_fields(aspects):
    m = _by(aspects, "morrigan")
    assert [a["id"] for a in lanes.route_for_turn(m, SPAN, aspects, {})["council"]] == ["brigid", "morrigan"]
    # Same fields, no judgement asked for.
    assert lanes.route_for_turn(m, "Connect the Arduino stepper to a Python service", aspects, {})["council"] == []
    # Judgement, one field.
    assert lanes.route_for_turn(m, "Should I refactor this Python module?", aspects, {})["council"] == []


def test_toggles_switch_it_off(aspects):
    m = _by(aspects, "morrigan")
    assert lanes.route_for_turn(m, FEEDS, aspects, {"aspect_lanes_enabled": False})["directive"] == ""
    assert lanes.route_for_turn(m, SPAN, aspects, {"aspect_council_enabled": False})["council"] == []


@pytest.fixture()
def model_says(monkeypatch):
    """Stand in for the model server: answers with ``ids`` and records what it was asked."""
    import services.llm.gbnf_grammar as g

    asked: list[dict] = []

    def say(*ids):
        lanes._JUDGED.clear()
        monkeypatch.setattr(g, "run_remote_choice", lambda cfg, prompt, choices, **k: (
            asked.append({"prompt": prompt, "choices": choices, **k}), list(ids) if ids != (None,) else None)[1])
        return asked

    yield say
    lanes._JUDGED.clear()


def test_the_model_decides_when_the_words_do_not(aspects, model_says):
    q = "my girlfriend is mad at me"
    assert lanes.owner(q, aspects, sole_claim=True) is None
    asked = model_says("echo")
    assert lanes.field_owner(q, aspects, {})["id"] == "echo"
    assert lanes.field_owner(q, aspects, {})["id"] == "echo" and len(asked) == 1  # one question per turn
    assert q in asked[0]["prompt"] and set(asked[0]["choices"]) == {a["id"] for a in aspects} | {"none"}
    r = lanes.route_for_turn(_by(aspects, "brigid"), q, aspects, {})
    assert r["out_of_lane"]["id"] == "echo"
    assert lanes.route_for_turn(_by(aspects, "echo"), q, aspects, {})["directive"] == ""


def test_a_stray_word_does_not_beat_the_model(aspects, model_says):
    q = "write a haiku about rust"
    assert lanes.owner(q, aspects, sole_claim=True)["id"] == "morrigan"
    model_says("eris")
    assert lanes.field_owner(q, aspects, {}, sole_claim=True)["id"] == "eris"


def test_the_model_can_say_it_is_nobodys_field(aspects, model_says):
    model_says("none")
    assert lanes.field_owner("write down the word rust", aspects, {}, sole_claim=True) is None


def test_clear_words_small_talk_and_the_toggle_never_ask_the_model(aspects, model_says):
    asked = model_says("eris")
    assert lanes.field_owner(FEEDS, aspects, {})["id"] == "brigid"
    lanes.field_owner("hello there", aspects, {})
    lanes.field_owner("my girlfriend is mad at me", aspects, {"aspect_lane_model_enabled": False})
    assert asked == []


def test_the_model_seats_the_council_and_silence_falls_back_to_words(aspects, model_says):
    q = "is it worth it to leave my job and sell furniture"
    asked = model_says("lilith", "brigid", "echo")
    assert [a["id"] for a in lanes.council(q, aspects, {})] == ["lilith", "brigid", "echo"]
    assert asked[0]["max_items"] == 3
    model_says("lilith")
    assert lanes.council(q, aspects, {}) == []
    asked = model_says(None)
    n = len(asked)
    assert [a["id"] for a in lanes.council(SPAN, aspects, {})] == ["brigid", "morrigan"]
    lanes.council(SPAN, aspects, {})
    assert len(asked) == n + 1  # a failed engine is not asked again by every caller of the turn


def test_auto_selection_uses_the_model_on_the_operators_own_words(model_says):
    asked = model_says("echo")
    got = orchestrator.select_aspect("[Active workspace: C:/py/api-backend]\n\nhow do I get better at remembering names")
    assert got["id"] == "echo" and "Active workspace" not in asked[0]["prompt"]


def test_the_councils_first_speaker_keeps_her_heading():
    """The cleaner that removes "Morrigan:" also ate the first council heading, so her section had no name."""
    from services.agent.response_builder import stream_safe_prefix, strip_junk_from_reply

    body = "**Brigid (CNC machining and CAM):** Buy a proven controller.\n\n**Morrigan (software engineering):** Agreed."
    assert strip_junk_from_reply(body).startswith("**Brigid (CNC machining and CAM):**")
    out, n = "", 0
    for i in range(1, len(body) + 1):
        d, n = stream_safe_prefix(body[:i], n)
        out += d
    assert out.startswith("**Brigid (CNC machining and CAM):**")
    assert strip_junk_from_reply("**Morrigan (The Blade):** Use a set.") == "Use a set."


def test_debate_engine_leaves_a_lane_routed_turn_alone(aspects):
    from services.planning.debate_engine import should_auto_deliberate

    d = lanes.route_for_turn(_by(aspects, "morrigan"), SPAN, aspects, {})["directive"]
    assert should_auto_deliberate(SPAN, None, {}) != "solo"
    assert should_auto_deliberate(SPAN + d, None, {}) == "solo"
    assert lanes.split_directive(SPAN + d) == (SPAN, d)


def test_a_new_aspect_file_takes_part_with_no_code_change(tmp_path, monkeypatch, aspects):
    new = {"id": "hestia", "name": "Hestia", "lane": {
        "fields": ["cooking"], "signals": ["sourdough", "oven spring"], "school": ["s"], "background": "b", "evidence": "e"}}
    roster = [*aspects, new]
    assert lanes.owner("why is there no oven spring in my sourdough", roster)["id"] == "hestia"


def test_every_aspect_ships_with_a_knowledge_pack(aspects):
    """A new expert without a knowledge base is only a voice."""
    root = Path(__file__).resolve().parents[2] / "knowledge" / "packs"
    owned = {json.loads(p.read_text(encoding="utf-8"))["aspect"] for p in root.glob("*/pack.json")}
    assert {a["id"] for a in aspects} <= owned


def test_knowledge_docs_reach_their_aspect():
    """Pack docs say "aspect:" (singular). Only "aspects:" was parsed, so none of them was tied to an aspect."""
    from layla.memory.vector_store import _parse_knowledge_front_matter

    root = Path(__file__).resolve().parents[2] / "knowledge" / "packs"
    for pack in ("fabrication", "embedded"):
        man = json.loads((root / pack / "pack.json").read_text(encoding="utf-8"))
        assert man["aspect"] == "brigid"
        for md in (root / pack).glob("*.md"):
            assert _parse_knowledge_front_matter(md.read_text(encoding="utf-8"))["aspects"] == ["brigid"], md.name
    assert _parse_knowledge_front_matter("---\naspects: nyx, echo\n---\nx")["aspects"] == ["nyx", "echo"]
    assert _parse_knowledge_front_matter('---\naspect: ""\n---\nx')["aspects"] == []
