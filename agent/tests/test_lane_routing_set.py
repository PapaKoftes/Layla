"""Everyday questions, labelled with the aspect whose field they are in (None = nobody's: the default answers).

Lanes are only as good as their signals: an expert whose field is not recognised is never asked."""
from __future__ import annotations

import pytest

import orchestrator
from services.personality import lanes

CASES = [
    ("what clearance should I leave between two 3d printed parts", "brigid"),
    ("how do I read a value from a PLC over OPC UA without losing samples", "brigid"),
    ("what does H7/g6 mean for a shaft", "brigid"),
    ("which power supply do I need for four stepper motors", "brigid"),
    ("my cabinet hinges don't line up", "brigid"),
    ("how long should passwords be and should we force rotation", "cassandra"),
    ("I think my server got hacked, what do I do first", "cassandra"),
    ("my test only fails sometimes in the full run", "cassandra"),
    ("do a threat model of my home server", "cassandra"),
    ("it keeps crashing after a few hours", "cassandra"),
    ("can I use a GPL library in my closed source product", "lilith"),
    ("is it ok for my boss to read my email", "lilith"),
    ("how do I negotiate my salary", "lilith"),
    ("what does an NDA actually forbid", "lilith"),
    ("I need a name for my new product", "eris"),
    ("pick a colour palette for my website", "eris"),
    ("the brainstorming session was useless, how do we get better ideas", "eris"),
    ("write a short scene between two thieves with sharp dialogue", "eris"),
    ("how should I version my REST API", "morrigan"),
    ("what does this function argument do", "morrigan"),
    ("how do I resolve this merge conflict", "morrigan"),
    ("how do I judge whether a paper is reliable", "nyx"),
    ("what sample size do I need", "nyx"),
    ("does correlation here mean causation", "nyx"),
    ("I keep procrastinating on everything", "echo"),
    ("I feel overwhelmed and can't sleep", "echo"),
    ("what is a good recipe for lasagna", None),
    ("what's the weather like tomorrow", None),
    ("remind me to call the dentist", None),
    ("translate good morning to Finnish", None),
]


@pytest.mark.parametrize(("msg", "aid"), CASES)
def test_the_field_owner_is_recognised(msg, aid):
    aspects = [a for a in orchestrator._load_aspects() if not a.get("custom")]
    own = lanes.owner(msg, aspects, sole_claim=True)
    assert (own or {}).get("id") == aid, [(s, a["id"]) for s, a in lanes.ranked(msg, aspects)]
