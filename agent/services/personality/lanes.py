"""Expert lanes: which aspect owns which field (one owner for lane routing, out-of-lane and council).

Each aspect's ``personalities/<id>.json`` carries a ``lane``: the fields she owns, the words that mark a request
as hers (``signals``), her ``school`` (positions she holds on contested questions), her lived ``background`` and
her ``evidence`` standard. Nothing here names an aspect: a new or swapped-in aspect takes part by declaring a lane.

Persona text alone barely changes accuracy and irrelevant persona detail hurts it, so the lane is enforced by
routing and by the reply contract, not only by voice:
- a request that clearly belongs to one field goes to that field's owner when no aspect was chosen;
- an aspect chosen by the operator but asked outside her lane says so, gives at most a short labelled outsider
  take, names the owner and asks whether to switch (operator's choice, 2026-12-19);
- a judgement question that spans two or more fields gets a one-round council: each owner's position from her
  own field, then where they disagree. One round on the original question - debate drifts when it runs on.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

logger = logging.getLogger("layla")

_DECISION_RE = re.compile(
    r"\b(?:should\s+(?:i|we)|which\s+(?:is|one|would)|what(?:'s| is)\s+(?:the\s+)?best|best\s+way|better|"
    r"versus|vs\.?|or\s+should|pros\s+and\s+cons|trade-?offs?|worth\s+it|recommend|would\s+you|"
    r"is\s+it\s+(?:a\s+)?(?:good|bad)\s+idea|right\s+(?:choice|approach|way))\b",
    re.IGNORECASE,
)
_MIN_OWNER_SCORE = 2  # one stray word is not a field


def lane(aspect: dict | None) -> dict:
    """The aspect's lane, or {} when she declares none (then she takes no part in lane routing)."""
    ln = (aspect or {}).get("lane")
    return ln if isinstance(ln, dict) else {}


def _signal_re(signal: str) -> re.Pattern:
    # Whole word or phrase, plural allowed; "c++" and "g-code" contain non-word characters, so bound on
    # letters/digits.
    return re.compile(r"(?<![a-z0-9])" + re.escape(signal.lower()) + r"(?:s|es)?(?![a-z0-9])")


_RE_CACHE: dict[str, re.Pattern] = {}


def lane_score(aspect: dict, text: str) -> int:
    """How strongly ``text`` belongs to the aspect's fields: one point per signal, two for a phrase."""
    t = (text or "").lower()
    score = 0
    for s in lane(aspect).get("signals") or []:
        s = str(s).strip().lower()
        if not s:
            continue
        rx = _RE_CACHE.get(s)
        if rx is None:
            rx = _RE_CACHE[s] = _signal_re(s)
        if rx.search(t):
            score += 2 if " " in s else 1
    return score


def ranked(text: str, aspects: list[dict]) -> list[tuple[int, dict]]:
    """Aspects with a lane, best match first (score > 0 only)."""
    out = [(lane_score(a, text), a) for a in aspects if lane(a)]
    out = [x for x in out if x[0] > 0]
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def owner(text: str, aspects: list[dict], *, sole_claim: bool = False) -> dict | None:
    """The aspect whose field ``text`` clearly belongs to: score >= 2 and strictly ahead of the next.

    ``sole_claim``: also accept a single signal when no other field has any claim ("is this p-value
    meaningful?"). Used for routing; out-of-lane needs the strict rule so one stray word never interrupts."""
    r = ranked(text, aspects)
    if not r:
        return None
    if len(r) > 1 and r[1][0] == r[0][0]:
        return None
    if r[0][0] >= _MIN_OWNER_SCORE or (sole_claim and len(r) == 1):
        return r[0][1]
    return None


def addressed(text: str, aspects: list[dict]) -> dict | None:
    """The aspect the operator spoke to by name: "@Nyx ...", "Morrigan, ...", "hey Echo ...", "ask Brigid ...".

    A bare name is not an address: "echo hello" is a shell command."""
    for a in aspects:
        n = re.escape(str(a.get("name") or a.get("id") or "").strip().lower())
        if n and re.search(
            rf"(?:^|\s)@{n}\b|^\s*{n}\s*[,:]|^\s*(?:hey|hi|hello|ok|okay|yo|ask)\s+{n}\b", (text or "").lower()
        ):
            return a
    return None


_MAX_MEMBERS = 3
_JUDGED: dict[tuple, tuple[float, list[str] | None]] = {}
_JUDGED_LOCK = threading.Lock()
_RETRY_SECONDS = 30.0  # after a failed judgement, so one slow engine costs a turn one wait, not one per caller


def judged(text: str, aspects: list[dict], cfg: dict[str, Any]) -> list[dict] | None:
    """The aspects whose fields ``text`` is in, main one first, as judged by the model; None = no judgement.

    Signals only know the words they list. On 34 everyday questions they had not been tuned on, they named the
    right aspect for 11, the small embedder for 20 at best, and Qwen4 for 33 in ~0.4 s. Only a ready model server
    is asked (never a model inside this process: on a slow CPU the question would cost more than the answer)."""
    if not cfg.get("aspect_lane_model_enabled", True):
        return None
    from services.agent.goal_context import get_previous_message

    t = " ".join((text or "").split())[:800]
    before = " ".join(get_previous_message().split())[:400]
    owners = [a for a in aspects if lane(a)]
    if not t or (len(t.split()) < 3 and not before) or len(owners) < 2:
        return None
    n = _MAX_MEMBERS if _DECISION_RE.search(t) else 1
    roster = "\n".join(f"{a['id']}: {_fields(a, 12)}" for a in owners)
    key = (t, before, n, roster)
    with _JUDGED_LOCK:
        hit = _JUDGED.get(key)
    if hit is None or (hit[1] is None and time.monotonic() - hit[0] > _RETRY_SECONDS):
        from services.llm.gbnf_grammar import run_remote_choice

        ask = ("Answer with the one id whose field it is." if n == 1 else
               "Answer with the id whose field it is. Add a second or third id, comma-separated, only if the "
               "decision itself also needs that expert's field.")
        ids = run_remote_choice(
            cfg,
            "Decide whose field the user's message is in. Judge what it is about, not single words.\n" + roster
            + "\nnone: small talk, everyday requests, device or file commands, general facts outside every field "
            f"above\n{ask}\n\n"
            + (f"If the message only makes sense as a follow-up, its field is that of the message before it.\n"
               f"Message before it: {before}\n" if before else "")
            + f"Message: {t}\nField:",
            [str(a["id"]) for a in owners] + ["none"], max_items=n,
        )
        hit = (time.monotonic(), ids)
        with _JUDGED_LOCK:
            if len(_JUDGED) >= 256:
                _JUDGED.clear()
            _JUDGED[key] = hit
        logger.debug("lane judged: %s", ids)
    if hit[1] is None:
        return None
    by_id = {str(a["id"]): a for a in owners}
    return [by_id[i] for i in hit[1] if i in by_id]


def field_owner(text: str, aspects: list[dict], cfg: dict[str, Any], *, sole_claim: bool = False) -> dict | None:
    """Whose field ``text`` is in: at once when only one aspect's signals fire, else as the model judges it, else
    the signals' best. ("Store the passwords of my web app's users" scores two for code and one for security.)"""
    own = owner(text, aspects)
    if own is not None and len(ranked(text, aspects)) == 1:
        return own
    j = judged(text, aspects, cfg)
    if j:
        return j[0]
    if j is not None:
        return own
    return own or owner(text, aspects, sole_claim=sole_claim)


def out_of_lane_owner(active: dict | None, text: str, aspects: list[dict],
                      cfg: dict[str, Any] | None = None) -> dict | None:
    """The owner when the active aspect is asked about another aspect's field and has no claim to it herself."""
    if not active or not lane(active):
        return None
    own = field_owner(text, aspects, {"aspect_lane_model_enabled": False} if cfg is None else cfg)
    if own is None or own.get("id") == active.get("id"):
        return None
    if owner(text, aspects) is own and lane_score(active, text) > 0:  # she has a claim too
        return None
    return own


def council(text: str, aspects: list[dict], cfg: dict[str, Any] | None = None) -> list[dict]:
    """Two or three aspects for a judgement question that spans their fields, else []."""
    if not _DECISION_RE.search(text or ""):
        return []
    members = judged(text, aspects, {"aspect_lane_model_enabled": False} if cfg is None else cfg)
    if members is None:
        members = [a for _, a in ranked(text, aspects)[:_MAX_MEMBERS]]
    return members if len(members) >= 2 else []


def single_field(text: str, aspects: list[dict], cfg: dict[str, Any]) -> bool:
    """True when the model was free to name several aspects for this decision and named exactly one."""
    if not cfg.get("aspect_lanes_enabled", True) or not _DECISION_RE.search(text or ""):
        return False
    return len(judged(text, aspects, cfg) or []) == 1


def _fields(a: dict, n: int = 3) -> str:
    return ", ".join(str(f) for f in (lane(a).get("fields") or [])[:n])


def head_block(aspect: dict, aspects: list[dict]) -> str:
    """Lane contract for the active aspect's system head: school, background, evidence, who owns what else."""
    ln = lane(aspect)
    if not ln:
        return ""
    name = aspect.get("name") or aspect.get("id") or "this aspect"
    lines = [f"Your lane ({name}): {_fields(aspect, 8)}."]
    school = [str(s) for s in (ln.get("school") or [])][:5]
    if school:
        lines.append("Your school (hold these positions; argue them when relevant):")
        lines.extend(f"- {s}" for s in school)
    if ln.get("background"):
        lines.append(f"Your background (it shapes your judgement): {ln['background']}")
    if ln.get("evidence"):
        lines.append(f"Your evidence standard: {ln['evidence']} If you can't meet it, say you are unsure.")
    others = [a for a in aspects if lane(a) and a.get("id") != aspect.get("id")]
    if others:
        lines.append("Other fields belong to: " + "; ".join(f"{a.get('name')} ({_fields(a, 2)})" for a in others)
                     + ". Do not answer those as an expert.")
    return "\n".join(lines)


def out_of_lane_directive(active: dict, own: dict) -> str:
    """Reply contract when the active aspect is outside her lane (operator's chosen behaviour)."""
    o = own.get("name") or "the owner"
    return (
        f"\n\n[Lane: this question is {o}'s field ({_fields(own)}), not yours ({_fields(active, 2)}). Say so in one "
        f"sentence. Then give at most a 2-3 sentence take labelled \"Outside my field:\", from your own field's "
        f"angle only, and do not present it as expert advice. End by asking whether to switch to {o}.]"
    )


def council_directive(members: list[dict]) -> str:
    """Reply contract for a one-round council of the owning aspects."""
    briefs = []
    for m in members:
        ln = lane(m)
        school = "; ".join(str(s) for s in (ln.get("school") or [])[:2])
        bg = str(ln.get("background") or "")[:160]
        briefs.append(f"- {m.get('name')} ({_fields(m, 2)}). School: {school} Background: {bg}")
    names = ", ".join(str(m.get("name")) for m in members)
    first = members[0].get("name")
    return (
        "\n\n[Council: this is a judgement call that spans several fields. Answer as a council of " + names + ":\n"
        + "\n".join(briefs)
        + "\nWrite one short section per member, headed **Name (field):**, 2-4 sentences, from her own field, "
        "school and experience only. Members disagree where their fields do; do not blend them into one view. "
        "Then **Where they disagree:** the real trade-off in one or two lines. Then **" + str(first) + "'s "
        "call:** one line. Facts come from the tool results above, the knowledge given, or the speaker's own "
        "field; otherwise say 'unsure'.]"
    )


_HEADING_RE = re.compile(r"^\s*(?:#{1,6}\s*)?\*\*([^*(\n]+?)\s*\(([^)\n]+)\)\s*:?\s*\*\*")


def is_council_heading(text: str, aspects: list[dict]) -> bool:
    """``text`` opens with a council section heading: "**Brigid (CNC machining and CAM):**".

    The reply cleaner removes an aspect's own name label; this tells the two apart by the field in the brackets
    (a self-label carries her title there: "**Morrigan (The Blade):**")."""
    m = _HEADING_RE.match(text or "")
    if not m:
        return False
    name, said = m.group(1).strip().lower(), m.group(2).strip().lower()
    return any(
        str(a.get("name") or "").lower() == name and any(str(f).lower() in said for f in lane(a).get("fields") or [])
        for a in aspects
    )


_DIRECTIVE_RE = re.compile(r"\n\n\[(?:Lane|Council): .*\]\s*$", re.DOTALL)


def split_directive(goal: str) -> tuple[str, str]:
    """(goal without the lane/council directive, the directive or ""). The directive rides at the end of the
    goal so the streamed reply gets it; the multi-call debate engine strips it before prompting each aspect."""
    g = goal or ""
    m = _DIRECTIVE_RE.search(g)
    return (g[: m.start()], g[m.start():]) if m else (g, "")


def route_for_turn(active: dict | None, text: str, aspects: list[dict], cfg: dict[str, Any]) -> dict:
    """What the lanes say about this turn: {"council": [...], "out_of_lane": owner|None, "directive": str}."""
    if not cfg.get("aspect_lanes_enabled", True):
        return {"council": [], "out_of_lane": None, "directive": ""}
    members = council(text, aspects, cfg) if cfg.get("aspect_council_enabled", True) else []
    if len(members) >= 2:
        return {"council": members, "out_of_lane": None, "directive": council_directive(members)}
    own = out_of_lane_owner(active, text, aspects, cfg)
    if own is not None:
        return {"council": [], "out_of_lane": own, "directive": out_of_lane_directive(active, own)}
    return {"council": [], "out_of_lane": None, "directive": ""}
