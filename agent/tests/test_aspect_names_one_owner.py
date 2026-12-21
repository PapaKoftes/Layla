"""Leaked speaker labels are recognised for every loaded aspect, not for a fixed list of names."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import services.agent.response_builder as rb
from services.personality.aspect_data import aspect_names

NAMES = aspect_names()


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("leak", ["[{n}]: Use a jig.", "Cut it at 18 mm. [{n}]: Use a jig.", "Cut it. [{n}'s critique]: Use a jig.",
                                  "Cut it at 18 mm. {n}. Hello.", "Cut it at 18 mm.\nYou are {n} \u2014 keeper of the forge"])
def test_the_reply_loses_the_label_and_keeps_the_answer(name, leak):
    out = rb.strip_junk_from_reply(leak.format(n=name))
    assert name not in out and ("Cut it" in out or "Use a jig" in out)


@pytest.mark.parametrize("name", NAMES)
def test_the_live_stream_loses_it_too(name):
    assert rb.stream_marker_re().sub("", f"[{name.upper()}] Cut").strip() == "Cut"


def test_a_title_that_is_only_a_name_is_dropped():
    from services.agent import title_synthesizer as ts

    clean = next(f for n, f in vars(ts).items() if n.startswith("_clean") and callable(f))
    assert "Brigid" in NAMES and clean("Brigid:") == "" and clean("Brigid: a new shelf")


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_ui_uses_the_live_roster(tmp_path):
    src = Path("ui/services/utils.js").read_text(encoding="utf-8")
    (tmp_path / "utils.mjs").write_text(src, encoding="utf-8")
    (tmp_path / "run.mjs").write_text("""
import { cleanLaylaText as clean, setAspectLabels, stripSigils } from './utils.mjs';
const texts = ['Brigid: Cut it.', '\u2692 Brigid: Cut it.', 'Cut it. [Brigid]: Use a jig.', '<b>Brigid:</b> Cut it.', '- Cut it.', '**Nova (v2)**: Cut it.', 'Echo: a repetition.'];
const before = texts.map((t) => clean(t, 'brigid'));
setAspectLabels([{id:'echo',name:'Echo',sym:'\u25ce'},{id:'brigid',name:'Brigid',sym:'\u2692'},{id:'nova',name:'Nova (v2)',sym:'-'}]);
console.log(JSON.stringify({ before, after: texts.map((t) => clean(t, 'brigid')), spoken: stripSigils('\u2692 go - on') }));
""", encoding="utf-8")
    r = subprocess.run(["node", "run.mjs"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert "Brigid" in got["before"][2], "PROBE BROKEN: the seed already knows Brigid"
    assert got["after"][:2] == ["Cut it.", "Cut it."] and "Brigid" not in got["after"][2] and got["after"][3] == "Cut it."
    assert got["after"][4] == "- Cut it.", "a custom sigil of '-' must not eat list bullets"
    assert got["after"][6] == "Echo: a repetition." and got["spoken"].strip() == "go - on"
