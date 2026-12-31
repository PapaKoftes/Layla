"""
Layla aspect orchestrator.

Selects which aspect of Layla should respond, builds deliberation prompts,
and decides whether to deliberate.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
PERSONALITIES_DIR = REPO_ROOT / "personalities"

_aspects_lock = threading.Lock()
_embeddings_lock = threading.Lock()

_ASPECTS_CACHE: list[dict] | None = None
_ASPECTS_CACHE_TS: float = 0.0
_ASPECTS_TTL: float = 60.0  # seconds — re-reads JSON files if a minute has passed

# Embedding-based aspect routing: cached aspect embeddings
_ASPECT_EMBEDDINGS: dict[str, Any] = {}  # values are np.ndarray when loaded
_ASPECT_EMBEDDINGS_TS: float = 0.0
_EMBED_COSINE_THRESHOLD: float = 0.35  # below this score → use default

# Maturity phases (from maturity_engine) → voice_evolution keys (in personality JSONs).
# The two systems were designed separately and use different naming conventions.
_PHASE_TO_VOICE: dict[str, str] = {
    "awakening": "nascent",
    "attunement": "apprentice",
    "resonance": "adept",
    "sovereignty": "veteran",
    "transcendence": "transcendent",
}

# The voice tiers, least to most assertive — the keys every personalities/*.json voice_evolution
# block already uses.
_VOICE_TIERS: tuple[str, ...] = ("nascent", "apprentice", "adept", "veteran", "transcendent")


def _voice_key_for_familiarity() -> str:
    """Which voice tier to speak in, from how much she actually knows about the operator.

    Replaces a rank/phase lookup. Rank is an activity odometer — 14 award sites, all counting
    actions, with conversation under 2% of lifetime XP — so keying her assertiveness to it meant
    background tool work made her more confident with a person she had learned nothing new about.
    The familiarity roster counts named things the operator actually supplied, so this grows with
    the relationship instead of with throughput.

    Fails to the most cautious tier: if familiarity cannot be read, she speaks carefully rather
    than confidently. An error must not promote her.
    """
    try:
        from services.personality.familiarity import get_familiarity

        fam = get_familiarity() or {}
        known = int(fam.get("known") or 0)
        total = int(fam.get("total") or 0)
    except Exception:
        return _VOICE_TIERS[0]
    if total <= 0 or known <= 0:
        return _VOICE_TIERS[0]
    # known/total -> tier index, so a full roster reaches the last tier and nothing else does.
    idx = min(len(_VOICE_TIERS) - 1, (known * len(_VOICE_TIERS)) // total)
    return _VOICE_TIERS[idx]


def invalidate_aspects_cache() -> None:
    """Drop the aspect + aspect-embedding caches.

    BL-301b: the roster is no longer just `personalities/*.json` — it also carries the operator's
    CUSTOM aspects, which are rows in the DB and can appear/disappear between two loads. Without an
    explicit invalidation a freshly created custom aspect stayed unresolvable (aspect bar, @mention,
    forced-aspect) for up to `_ASPECTS_TTL` seconds. `custom_aspects.save/delete` call this.
    """
    global _ASPECTS_CACHE, _ASPECTS_CACHE_TS, _ASPECT_EMBEDDINGS, _ASPECT_EMBEDDINGS_TS
    with _aspects_lock:
        _ASPECTS_CACHE = None
        _ASPECTS_CACHE_TS = 0.0
    with _embeddings_lock:
        _ASPECT_EMBEDDINGS = {}
        _ASPECT_EMBEDDINGS_TS = 0.0


def reload_aspects() -> list[dict]:
    """Force-reload all aspect JSON files from personalities/ immediately."""
    invalidate_aspects_cache()
    return _load_aspects()


def _build_style_card(a: dict) -> str:
    """Turn structured JSON fields into a short block merged into systemPromptAddition."""
    parts: list[str] = []
    traits = a.get("traits")
    if isinstance(traits, list) and traits:
        parts.append("Traits: " + ", ".join(str(t) for t in traits[:14]))
    sp = a.get("speech_patterns")
    if isinstance(sp, list) and sp:
        parts.append("Speech patterns: " + "; ".join(str(x) for x in sp[:8]))
    dnd = a.get("do_not_do")
    if isinstance(dnd, list) and dnd:
        parts.append("Do not: " + "; ".join(str(x) for x in dnd[:10]))
    arch = (a.get("archetype") or "").strip()
    if arch:
        parts.append(f"Archetype: {arch}")
    tropes = a.get("tropes")
    if isinstance(tropes, list) and tropes:
        parts.append("Tropes: " + ", ".join(str(t) for t in tropes[:6]))
    return "\n".join(parts)


def disabled_aspects() -> set[str]:
    """Ids the operator switched off (config ``aspects_disabled``)."""
    import runtime_safety

    off = runtime_safety.load_config().get("aspects_disabled")
    return {str(a).strip().lower() for a in off} if isinstance(off, list) else set()


def _load_aspects() -> list[dict]:
    """The aspects that are switched on. Every consumer reads this, so one switched off is gone everywhere at once."""
    everyone, off = load_every_aspect(), disabled_aspects()
    if not off:
        return everyone
    return [a for a in everyone if str(a.get("id") or "").lower() not in off] or everyone


def load_every_aspect() -> list[dict]:
    global _ASPECTS_CACHE, _ASPECTS_CACHE_TS
    now = time.monotonic()
    if _ASPECTS_CACHE is not None and (now - _ASPECTS_CACHE_TS) < _ASPECTS_TTL:
        return _ASPECTS_CACHE
    with _aspects_lock:
        now = time.monotonic()
        if _ASPECTS_CACHE is not None and (now - _ASPECTS_CACHE_TS) < _ASPECTS_TTL:
            return _ASPECTS_CACHE
        aspects = []
        try:
            from layla.memory.db import get_earned_title
        except Exception:
            def get_earned_title(_): return None  # noqa: E731
        # The maturity_phase read that used to live here is gone: it was a full
        # get_all_user_identity() on every aspect load whose only consumer was the voice-evolution
        # lookup, and that now keys on familiarity instead. A DB read feeding nothing is the thing
        # this phase keeps finding, so it goes rather than sitting here looking load-bearing.
        if PERSONALITIES_DIR.exists():
            for f in sorted(PERSONALITIES_DIR.glob("*.json")):
                try:
                    a = json.loads(f.read_text(encoding="utf-8"))
                    aid = a.get("id")
                    if aid:
                        earned = get_earned_title(aid)
                        if earned:
                            a["title"] = earned
                            a["earned_title"] = earned
                    card = _build_style_card(a)
                    if card:
                        base = (a.get("systemPromptAddition") or "").rstrip()
                        a["systemPromptAddition"] = base + "\n\n— Style card —\n" + card
                    # Optional voice evolution line: keep short, FAMILIARITY-aware.
                    #
                    # This used to key on maturity_phase, i.e. phase_for_rank(rank) — so how
                    # decisively she spoke was bought with XP. That is the same construct as the
                    # observation-mode restraint, which was re-keyed onto familiarity for exactly
                    # this reason (llm_decision.py), and rank is an INDICATOR of how much she has
                    # learned about the operator, not a lever on behaviour. Grinding background
                    # tool work should not make her more assertive with a person she barely knows.
                    #
                    # It is currently truncated away before it reaches the model (the persona
                    # budget cuts the tail, and this line is appended last), which is precisely
                    # why it survived the rank sweep unnoticed — dead code one constant away from
                    # being live. Keyed correctly it is right whenever that constant changes.
                    try:
                        ve = a.get("voice_evolution")
                        if isinstance(ve, dict) and ve:
                            _vkey = _voice_key_for_familiarity()
                            vline = str(ve.get(_vkey) or "").strip()
                            if vline:
                                base2 = (a.get("systemPromptAddition") or "").rstrip()
                                # Label the tier that was actually used. It said `maturity_phase`
                                # while the line is now chosen by familiarity — a label naming a
                                # different input than the one that picked the content is the
                                # small version of every defect this phase has been unpicking.
                                a["systemPromptAddition"] = base2 + f"\n\nVoice evolution ({_vkey}): {vline}"
                    except Exception:
                        pass
                    aspects.append(a)
                except Exception:
                    continue
        # BL-301b: the operator's CUSTOM aspects are part of the same roster.
        #
        # They used to live only in `user_identity` rows, which meant every consumer of this
        # function — the aspect bar, @mention resolution, /aspects/{id}, the OpenAI-compat model
        # list, the deliberation roster — could see the 6 built-ins and nothing else. A custom
        # aspect you had just created and could "talk as" was therefore unresolvable by NAME
        # anywhere else in the product. Merging here makes one roster the single source, so
        # anything that already reads _load_aspects() resolves custom aspects for free.
        #
        # ORDER IS THE COLLISION RULE: built-ins are always first, and every resolver takes the
        # first match, so a custom aspect can never shadow a built-in.
        aspects.extend(_custom_roster_entries(aspects))
        _ASPECTS_CACHE = aspects
        _ASPECTS_CACHE_TS = now
        return aspects


def _default_aspect() -> dict:
    """Morrigan is the default: code work is the primary use."""
    for a in _load_aspects():
        if a.get("id") == "morrigan":
            return a
    aspects = _load_aspects()
    return aspects[0] if aspects else _fallback_aspect()


def _fallback_aspect() -> dict:
    return {
        "id": "layla",
        "name": "Layla",
        "title": "The Bound One",
        "systemPromptAddition": "You are Layla, a local AI assistant and companion. You are helpful, precise, and grow over time.",
        "triggers": [],
    }


def _overlay_custom_aspect(base: dict, cust: dict, aspect_id: str) -> dict:
    """Layer a custom aspect's identity over its base persona, producing a full aspect dict.

    A custom aspect carries a `base_aspect` (one of the 6 built-ins) plus identity overrides. We
    inherit the base's FULL persona (role / voice / systemPromptAddition / triggers / expertise) and
    overlay name/title/symbol/tagline/color, then APPEND the custom prompt hint so the model is
    actually addressed as the custom aspect.
    """
    aid = (str(cust.get("id") or aspect_id or "")).strip().lower()
    a = dict(base)
    a["id"] = aid
    a["custom"] = True
    a["base_aspect"] = str(cust.get("base_aspect") or base.get("id") or "morrigan")
    for src, dst in (("name", "name"), ("title", "title"), ("symbol", "symbol"),
                     ("tagline", "tagline"), ("color_primary", "color")):
        if cust.get(src):
            a[dst] = cust[src]
    # A custom aspect with no usable name would otherwise inherit the BASE's name and become a
    # second "Nyx" in the roster — invisible in the bar and unresolvable by @mention.
    if not str(a.get("name") or "").strip() or a.get("name") == base.get("name"):
        if not str(cust.get("name") or "").strip():
            a["name"] = aid.replace("_", " ").title()
    # Her own fields make her an expert in them. Without any she takes no part in routing: with a copy of the
    # parent's lane the two tied on every question and neither was picked.
    a.pop("lane", None)
    fields = [str(f) for f in (cust.get("fields") or [])]
    if fields:
        words = [w for f in fields for w in f.lower().split() if len(w) > 4]
        a["lane"] = {"fields": fields, "signals": list(dict.fromkeys([*(f.lower() for f in fields), *words])),
                     "evidence": "Say which of the reference docs supports a claim."}
    hint = str(cust.get("prompt_hint") or "").strip()
    if hint:
        base_add = (a.get("systemPromptAddition") or "").rstrip()
        a["systemPromptAddition"] = (base_add + "\n\n— Custom aspect note —\n" + hint) if base_add else hint
    return a


def _custom_roster_entries(builtins: list[dict]) -> list[dict]:
    """The operator's custom aspects, rendered as full aspect dicts on top of their base persona.

    Called from inside `_load_aspects()` while `_aspects_lock` is held, so it must NOT call back
    into `_load_aspects()` / `_default_aspect()` — `threading.Lock` is not reentrant and that would
    deadlock the whole app on the first load after a custom aspect exists. Everything it needs is
    passed in.

    Collision policy: an entry whose id matches a built-in (or an earlier custom) is DROPPED. The
    built-in keeps the id; nothing a user creates can displace one of the 6.
    """
    try:
        from services.personality.custom_aspects import list_custom_aspects
        customs = list_custom_aspects()
    except Exception:
        return []
    if not customs:
        return []
    by_id: dict[str, dict] = {}
    for a in builtins:
        aid = str(a.get("id") or "").strip().lower()
        if aid:
            by_id.setdefault(aid, a)
    seen = set(by_id)
    out: list[dict] = []
    for cust in customs:
        try:
            cid = str(cust.get("id") or "").strip().lower()
            if not cid or cid in seen:
                continue
            base = (by_id.get(str(cust.get("base_aspect") or "").strip().lower())
                    or by_id.get("morrigan")
                    or (builtins[0] if builtins else _fallback_aspect()))
            out.append(_overlay_custom_aspect(base, cust, cid))
            seen.add(cid)
        except Exception:
            continue
    return out


def _resolve_custom_aspect(aspect_id: str, aspects: list[dict]) -> dict | None:
    """BL-301: build an orchestrator aspect dict for a user-created CUSTOM aspect.

    `_load_aspects()` now merges custom aspects into the roster, so the forced-aspect loop in
    `select_aspect` normally matches them directly. This stays as the belt-and-braces path for the
    window between "the operator just created one" and "the roster cache was rebuilt".
    Returns None when `aspect_id` is not a custom aspect (so the caller falls through to the miss path).
    """
    aid = str(aspect_id or "").strip().lower()
    if not aid or aid in disabled_aspects():
        return None
    # Never let a custom row shadow a built-in of the same id.
    if any(str(a.get("id") or "").strip().lower() == aid and not a.get("custom") for a in aspects):
        return None
    try:
        from services.personality.custom_aspects import get_custom_aspect
        cust = get_custom_aspect(aid)
    except Exception:
        cust = None
    if not cust:
        return None
    base_id = str(cust.get("base_aspect") or "morrigan")
    base = next((a for a in aspects if a.get("id") == base_id and not a.get("custom")), None) or _default_aspect()
    return _overlay_custom_aspect(base, cust, aid)


def _get_aspect_embeddings(aspects: list[dict]) -> dict[str, Any]:
    """Embed each aspect's role/voice description; cached per load cycle."""
    global _ASPECT_EMBEDDINGS, _ASPECT_EMBEDDINGS_TS
    now = time.monotonic()
    if _ASPECT_EMBEDDINGS and (now - _ASPECT_EMBEDDINGS_TS) < _ASPECTS_TTL:
        return _ASPECT_EMBEDDINGS
    with _embeddings_lock:
        now = time.monotonic()
        if _ASPECT_EMBEDDINGS and (now - _ASPECT_EMBEDDINGS_TS) < _ASPECTS_TTL:
            return _ASPECT_EMBEDDINGS
        try:
            from layla.memory.vector_store import embed
            embs: dict[str, Any] = {}
            for a in aspects:
                aid = a.get("id")
                if not aid:
                    continue
                desc = " ".join(filter(None, [
                    a.get("role") or "",
                    a.get("voice") or "",
                    " ".join(a.get("triggers", [])),
                ]))
                if desc.strip():
                    embs[aid] = embed(desc)
            _ASPECT_EMBEDDINGS = embs
            _ASPECT_EMBEDDINGS_TS = now
            return embs
        except Exception as _e:
            # Degrade to keyword routing, but don't do it silently — log so a broken embedder
            # (the cause of quietly-worse aspect routing) is visible instead of invisible.
            import logging
            logging.getLogger("layla").debug("aspect embeddings unavailable, falling back to keyword routing: %s", _e)
            return {}


def _cosine_sim(a: Any, b: Any) -> float:
    """Cosine similarity between two 1-D float32 arrays."""
    try:
        import numpy as _np
        n_a = _np.linalg.norm(a)
        n_b = _np.linalg.norm(b)
        if n_a == 0 or n_b == 0:
            return 0.0
        return float(_np.dot(a, b) / (n_a * n_b))
    except Exception:
        return 0.0


def select_aspect(message: str, force_aspect: str = "") -> dict:
    """
    Return the best-matching aspect dict for the given message.

    Selection order:
    1. force_aspect (explicit override from CLI/TUI/API)
    2. Affective turns go to Echo; then the aspect addressed by name; then the owner of the field
       (services/personality/lanes.py)
    3. Keyword/name trigger scoring
    4. Embedding cosine similarity (optional; used as tiebreaker when keyword score == 0)

    Lilith can respond in NSFW register when message contains an nsfw_triggers keyword.
    """
    aspects = _load_aspects()
    if not aspects:
        return _fallback_aspect()

    msg_lower = message.lower()

    # 1. Honour forced aspect
    if force_aspect:
        for a in aspects:
            if a.get("id") == force_aspect:
                return _maybe_add_nsfw_mode(a, msg_lower)
        # BL-301: custom aspects live in user_identity, not personalities/*.json, so they are absent
        # from `aspects` above. Overlay the custom overrides onto the base persona before giving up.
        custom = _resolve_custom_aspect(force_aspect, aspects)
        if custom is not None:
            return _maybe_add_nsfw_mode(custom, msg_lower)
        try:
            import logging

            logging.getLogger("layla").warning("force_aspect not found: %s", force_aspect)
        except Exception:
            pass
        d = dict(_default_aspect())
        d["_force_aspect_requested"] = force_aspect
        d["_force_aspect_miss"] = True
        return _maybe_add_nsfw_mode(d, msg_lower)

    # 1b. AFFECTIVE-TURN GATE (companion-quality fix). An emotional-support message — distress, a
    # relationship, needing to be HEARD — must reach a WARM aspect, not the coding blade. The keyword
    # scorer below has no distress detector; worse, "write"/"help" score TOWARD Morrigan (so "help me
    # talk to my girlfriend" was read as a write task → a draft), and a 0-score emotional turn falls
    # to the Morrigan default whose persona forbids warmth ("Do not therapize"). Route affect to Echo
    # (reflective, present, gently guiding) BEFORE scoring. Only in the auto path — an explicit
    # force_aspect above still wins.
    try:
        from services.personality.affect_detect import is_affective_turn
        if is_affective_turn(message):
            for a in aspects:
                if a.get("id") == "echo":
                    d = dict(a)
                    d["_affective_turn"] = True
                    return _maybe_add_nsfw_mode(d, msg_lower)
    except Exception:
        pass

    # 1c. LANE OWNER. A request that clearly belongs to one field goes to the aspect who owns that field
    # (personalities/*.json "lane"; services/personality/lanes.py is the one owner of the rule). Before this,
    # trigger words decided, so "feeds for a 6 mm end mill" went to whoever said "mill" or to Morrigan by default.
    try:
        import runtime_safety as _rs

        _lane_cfg = _rs.load_config() or {}
        if _lane_cfg.get("aspect_lanes_enabled", True):
            from services.personality.lanes import addressed as _addressed
            from services.personality.lanes import field_owner as _lane_owner
            from services.prompts.prompt_optimizer import strip_enrichment_prefix as _own_words

            _said = _own_words(message)  # not the workspace note in front of it

            # Spoken to by name wins; if it isn't her field, the out-of-lane contract handles it.
            _own = _addressed(_said, aspects) or _lane_owner(_said, aspects, _lane_cfg, sole_claim=True)
            if _own is not None:
                d = dict(_own)
                d["_lane_owner"] = True
                return _maybe_add_nsfw_mode(d, msg_lower)
    except Exception:
        pass

    # 2. Keyword/name trigger scoring. WORD-BOUNDARY match, not substring — "core" no longer fires
    #    inside "hardcore", "should i" only matches the whole phrase.
    import re as _re
    scores: list[tuple[int, dict]] = []
    for a in aspects:
        score = 0
        for t in (a.get("triggers") or []):
            tt = (t or "").lower().strip()
            if tt and _re.search(r"\b" + _re.escape(tt) + r"\b", msg_lower):
                score += 1
        if a.get("name", "").lower() in msg_lower:
            score += 5
        scores.append((score, a))

    scores.sort(key=lambda x: x[0], reverse=True)
    best_score, best_aspect = scores[0] if scores else (0, _default_aspect())

    # A CONFIDENT keyword signal (a named aspect, or >=2 distinct triggers) wins immediately and
    # cheaply. A single ambiguous trigger no longer short-circuits — fall through to embeddings so a
    # lone keyword can't override semantic intent (audit: keyword-substring-first, embedding-last).
    if best_score >= 2:
        return _maybe_add_nsfw_mode(best_aspect, msg_lower)

    # 3. Embedding cosine similarity — now consulted whenever the keyword signal is weak (0 or 1),
    #    not only when it's zero, so semantics can confirm or overturn a single-trigger guess.
    try:
        from layla.memory.vector_store import embed
        embs = _get_aspect_embeddings(aspects)
        if embs:
            q_vec = embed(message)
            best_id = None
            best_sim = _EMBED_COSINE_THRESHOLD
            present = {a.get("id") for a in aspects}
            for aid, a_vec in embs.items():
                if aid not in present:  # switched off since the vectors were cached
                    continue
                sim = _cosine_sim(q_vec, a_vec)
                if sim > best_sim:
                    best_sim = sim
                    best_id = aid
            if best_id:
                for a in aspects:
                    if a.get("id") == best_id:
                        return _maybe_add_nsfw_mode(a, msg_lower)
    except Exception:
        pass

    # 4. Otherwise honor a single weak keyword hit if there was one, else default.
    if best_score >= 1:
        return _maybe_add_nsfw_mode(best_aspect, msg_lower)
    return _default_aspect()


def _maybe_add_nsfw_mode(aspect: dict, msg_lower: str) -> dict:
    """If aspect has nsfw_triggers and message contains one, return a copy with _use_nsfw_addition=True."""
    nsfw_triggers = aspect.get("nsfw_triggers") or []
    if not nsfw_triggers or not aspect.get("systemPromptAdditionNsfw"):
        return aspect
    for t in nsfw_triggers:
        if (t or "").lower() in msg_lower:
            out = dict(aspect)
            out["_use_nsfw_addition"] = True
            return out
    return aspect


def get_decision_bias(aspect: dict) -> list:
    """Return optional decision_bias list from aspect JSON. If missing, [] (neutral)."""
    bias = aspect.get("decision_bias")
    if isinstance(bias, list):
        return [str(b).strip().lower() for b in bias if b]
    return []


def decision_bias_prompt_extension(bias: list[str], *, relationship_codex_active: bool = False) -> str:
    """Concrete tool-behavior nudges from personality decision_bias (North Star §11–13)."""
    parts: list[str] = []
    bset = set(bias or [])
    if "efficient" in bset:
        parts.append("Bias efficient: minimal tool calls; read_file/grep before write; avoid redundant list_dir.")
    if "risk_averse" in bset:
        parts.append("Bias risk-averse: prefer read-only inspection and small reversible steps before mutating tools.")
    if "exploratory" in bset:
        parts.append("Bias exploratory: workspace_map or list_dir early is acceptable when the goal is unclear.")
    if "human_aligned" in bset:
        parts.append("Bias human-aligned: name tradeoffs briefly; one clarifying question beats silent guessing.")
    if "disruptive" in bset:
        parts.append("Bias disruptive: challenge the obvious approach first. Consider unconventional alternatives before conventional ones.")
    if "reactive" in bset:
        parts.append("Bias reactive: react to what you see, not what you expect. Stream observations as they come; do not over-plan.")
    if "honest" in bset:
        parts.append("Bias honest: state the truth directly, even when uncomfortable. No hedging, no softening bad news.")
    if "principled" in bset:
        parts.append("Bias principled: check every action against ethical principles before executing. Refuse if the reason is real.")
    if relationship_codex_active:
        parts.append(
            "Relationship codex is active: weight named people/entities and their traits in tool choice and tone; "
            "if unsure about someone named there, acknowledge uncertainty instead of inventing."
        )
    return (" ".join(parts) + "\n") if parts else ""


def should_deliberate(message: str, aspect: dict | None = None) -> bool:
    """
    True when the message is complex, ambiguous, or explicitly asks for deliberation.
    Heuristics: length > 60 words, or key phrases present.
    Optional: aspect with decision_bias "exploratory" increases likelihood; "efficient" decreases.

    Gated OFF by default: the multi-aspect debate prompt seeds "[⚔ MORRIGAN] …" lines for
    every roster aspect, which a small model renders as ~6 stitched answers in the reply.
    Normal chat must be single-voice, so this only fires when an operator explicitly enables
    `deliberation_enabled`.
    """
    try:
        import runtime_safety
        if not (runtime_safety.load_config() or {}).get("deliberation_enabled", False):
            return False
    except Exception as _e:
        import logging
        logging.getLogger("layla").debug("deliberation gate config read failed, defaulting off: %s", _e)
        return False
    # Word-boundary matched (audit #7): substring matching fired on "decided"->"decide",
    # "discussion"->"discuss", etc., routing plain statements into the 6-POV debate.
    import re as _re
    _delib_re = _re.compile(
        r"\b(?:what do you think|what should i|should i|decide|your opinion|think about this|"
        r"show me your thinking|what does layla think|weigh in|deliberate|discuss|perspectives)\b"
    )
    msg_lower = message.lower()
    if _delib_re.search(msg_lower):
        return True
    # Length alone is too weak — a long STATEMENT ("I decided to refactor ... because ...") is not a
    # deliberation request. Require the length to co-occur with an actual decision/ambiguity signal.
    if len(message.split()) > 60 and (
        "?" in message
        or _re.search(r"\b(?:should|whether|versus|vs|either|trade-?offs?|pros and cons|better)\b", msg_lower)
    ):
        return True
    bias = get_decision_bias(aspect or {})
    if "exploratory" in bias:
        return len(message.split()) > 30
    if "efficient" in bias and len(message.split()) <= 60:
        return False
    return False


# Structured deliberation: every loaded aspect speaks one line (cue from its "deliberation_cue"), then the
# active aspect concludes. The roster, cues and name map used to be hardcoded for six aspects, so an added
# aspect never spoke and her trace line was dropped as unattributable.
_DELIBERATION_CONCLUSION_ASPECT = "morrigan"


def _deliberation_roster() -> list[str]:
    return [a["id"] for a in _load_aspects() if a.get("id") and not a.get("custom")]


def _aspect_name_to_id() -> dict[str, str]:
    """Display NAME or id (as in a "[⚔ MORRIGAN] …" trace line), lower-cased -> aspect id."""
    out: dict[str, str] = {}
    for a in _load_aspects():
        aid = str(a.get("id") or "").strip()
        if aid:
            out[aid.lower()] = aid
            out[str(a.get("name") or aid).strip().lower()] = aid
    return out


def _pov_label_re() -> re.Pattern:
    names = sorted({re.escape(n) for n in _aspect_name_to_id() if n}, key=len, reverse=True) or ["morrigan"]
    return re.compile(r"\[[^\]]*\b(?:" + "|".join(names) + r")\b[^\]]*\]", re.IGNORECASE)


def _short_role(role_or_voice: str, max_words: int = 5) -> str:
    """First few words of role/voice for a cue; no copyable instruction text."""
    s = (role_or_voice or "").strip()
    words = s.split()[:max_words]
    return " ".join(words) if words else ""


def build_deliberation_prompt(
    message: str,
    active_aspect: dict,
    context: str = "",
    aspects_override: list[str] | None = None,
) -> str:
    """
    Build structured deliberation prompt. Each aspect speaks one line in their own voice
    as a distinct facet of Layla's consciousness. Conclusion is always [MORRIGAN].

    Voice cues per aspect so the model knows what register to use:
      MORRIGAN  — blunt, diagnostic, implementation-focused. 'That's fixable by X. The real issue is Y.'
      NYX       — layered, precise, finds the deeper pattern. 'Three factors. The critical one is...'
      ECHO      — reflective, notices patterns and absence. 'You've been here before. Last time...'
      ERIS      — fast, sideways, breaks the frame. 'wait — what if the whole premise is wrong'
      CASSANDRA — reactive, sees it immediately. 'this is actually about — wait — yes it's about X'
      LILITH    — slow, honest, holds the ethical weight. 'The real constraint here is. Be honest about it.'
    """
    context = context or ""
    aspects = _load_aspects()
    aspect_map = {a["id"]: a for a in aspects}
    roster = aspects_override or _deliberation_roster()

    deliberation_lines = []

    concluder_id = (active_aspect or {}).get("id") or _DELIBERATION_CONCLUSION_ASPECT
    if concluder_id not in aspect_map:
        concluder_id = _DELIBERATION_CONCLUSION_ASPECT
    concluder = aspect_map.get(concluder_id) or active_aspect
    concluder_name = concluder.get("name", "Morrigan")

    for aid in roster:
        a = aspect_map.get(aid)
        if not a:
            continue
        name = a.get("name", aid).upper()
        _dc = a.get("deliberation_cue") if isinstance(a.get("deliberation_cue"), dict) else {}
        symbol = str(_dc.get("sigil") or "·")
        cue = str(_dc.get("cue") or a.get("role", "")[:40])
        # Layla v3: relationship flavor (light-novel character web). If the aspect has a relationship
        # note about the concluding aspect, include it as subtext for the line's register.
        try:
            rels = a.get("relationships")
            if isinstance(rels, dict):
                rel = rels.get(concluder_id)
                if isinstance(rel, str) and rel.strip():
                    cue = (cue + " Subtext: " + rel.strip()).strip()
        except Exception:
            pass
        deliberation_lines.append((name, symbol, cue[:220]))

    ctx_block = f"\nContext:\n{context[:800]}\n" if context.strip() else ""

    prompt = (
        "You are Layla. All aspects are facets of one consciousness. "
        "Each speaks one short line in their own voice, then the active aspect concludes.\n"
        f"{ctx_block}\n"
        f"User: {message}\n"
        "---\n"
    )
    for name, symbol, cue in deliberation_lines:
        prompt += f"\n[{symbol} {name}] ({cue}):\n"

    # Deliberation conclusion: we deliberately DO NOT teach the model the "[REFUSED: reason]" marker
    # anymore. Even scoped to the will_refuse gatekeeper (Lilith), handing a small model a refusal
    # template primed it to pattern-complete one — it would answer a benign turn and then tack on a
    # spurious "REFUSED: …" tail (a playful "please? :D" drew a 'REFUSED: Manipulation and Coercion').
    # Genuine harmful requests are still declined in plain language via the content-policy block in the
    # system head; the leading-[REFUSED:] consumer in reasoning_handler stays as a defensive parser.
    prompt += (
        f"\n[CONCLUSION — {concluder_name.upper()}]: "
        "One direct answer. Do not echo or repeat the aspect lines. "
        + f"{concluder_name}:"
    )
    return prompt




def split_deliberation_output(
    raw: str, concluder_name: str = ""
) -> tuple[str, dict[str, str]]:
    """Split a single-call deliberation completion into (reply, {aspect_id: pov_text}).

    The deliberation prompt makes the model write one short line per aspect and then a
    ``[CONCLUSION — NAME]:`` answer. In "thinking mode" the CONCLUSION is the reply the
    user sees and the per-aspect lines are the collapsible thinking trace — never the
    other way round. Returns (reply, aspect_responses); if no conclusion marker is found
    the whole thing is treated as the reply (safe fallback) with no trace.
    """
    text = (raw or "").strip()
    if not text:
        return "", {}
    # Everything from the CONCLUSION marker onward is the answer.
    m = re.search(r"\[\s*CONCLUSION\b[^\]]*\]\s*:?\s*", text, re.IGNORECASE)
    _pov_re = _pov_label_re()
    if not m and concluder_name and _pov_re.search(text):
        # Fallback: a bare "<Concluder>:" line as the conclusion boundary — but ONLY when the text
        # actually carries POV scaffold (a bracketed aspect label) before it. Without scaffold a bare
        # "<Name>:" is ordinary answer content, not a conclusion (most acutely the active aspect Echo
        # vs a shell "echo: …" line) — matching it silently dropped the real leading answer. Use the
        # LAST such line: the conclusion sits at the END, after the POV block, not the first occurrence.
        _cands = list(re.finditer(rf"(?:^|\n)\s*{re.escape(concluder_name)}\s*:\s*", text, re.IGNORECASE))
        if _cands:
            m = _cands[-1]
    if not m:
        # No CONCLUSION marker. If the text is instead a raw multi-aspect POV DUMP — the weak model
        # regenerated the seeded "[<sigil> NAME] (cue): …" scaffold and hit the token budget before
        # the conclusion — do NOT promote that scaffold to the reply (the "reply reads as ~6 stitched
        # answers" bug). Surface it ONLY as trace and return an empty reply so the caller substitutes
        # its standby. A plain marker-less answer (0–1 aspect labels) is returned as-is.
        # >=1 (not >=2): even a SINGLE seeded "[⚔ NAME] (cue): …" POV line with no conclusion is a
        # leaked scaffold, not an answer (a genuine reply never opens with an aspect bracket).
        _pov_labels = _pov_re.findall(text)
        if len(_pov_labels) >= 1:
            return "", _parse_deliberation_trace(text)
        return text, {}
    pov_block = text[: m.start()].strip()
    reply = text[m.end():].strip()
    # Strip a leading "Name:" the model sometimes prefixes onto the conclusion.
    if concluder_name:
        reply = re.sub(rf"^\s*{re.escape(concluder_name)}\s*:\s*", "", reply, flags=re.IGNORECASE).strip()
    # TRAILING POV scaffold: a weak model sometimes emits the CONCLUSION first and then re-lists the
    # seeded "[⚔ NAME] (cue): …" POV lines AFTER it. Those are trace, not answer — cut the reply at the
    # first such label and fold them into the POV block (thinking panel), so they never stitch into
    # the visible bubble ("… O(1) lookups. (blunt): fast fix (layered): …").
    _trailing = _pov_re.search(reply)
    if _trailing:
        pov_block = (pov_block + "\n" + reply[_trailing.start():]).strip()
        reply = reply[:_trailing.start()].strip()
    # A CONCLUSION marker WAS found (the no-marker case returned early above). If the model wrote
    # the marker but no answer after it, `reply` is empty — do NOT fall back to `pov_block`: that
    # promoted the raw "[⚔ MORRIGAN] (blunt): …" POV/trace scaffold into the visible reply (the
    # "reply reads as ~6 stitched answers" bug the split exists to prevent). Return the empty reply
    # so the caller substitutes its standby, while the POV block is still surfaced only as trace.
    return reply, _parse_deliberation_trace(pov_block)


def _parse_deliberation_trace(pov_block: str) -> dict[str, str]:
    """Parse "[⚔ MORRIGAN] (cue): text" trace lines into {aspect_id: text}."""
    responses: dict[str, str] = {}
    if not pov_block.strip():
        return responses
    _name_map = _aspect_name_to_id()
    # Split on each "[<symbol> NAME]" marker, keeping the NAME so we can attribute the text.
    parts = re.split(r"\[\s*\S?\s*([A-Za-z]+)\s*\]", pov_block)
    # parts = [pre, NAME1, body1, NAME2, body2, ...]
    for i in range(1, len(parts) - 1, 2):
        name = (parts[i] or "").strip().lower()
        aid = _name_map.get(name)
        if not aid:
            continue
        body = (parts[i + 1] or "").strip()
        # Drop a leading "(cue …):" the prompt seeds before the model's own words.
        body = re.sub(r"^\s*\([^)]*\)\s*:?\s*", "", body).strip()
        body = body.strip(" \t\r\n:-—")
        if body:
            responses[aid] = body[:800]
    return responses


def build_standard_prompt(
    message: str,
    aspect: dict,
    context: str = "",
    head: str = "",
    convo_block: str = "",
) -> str:
    """
    Build a standard (non-deliberation) prompt for the given aspect.
    Head already contains identity + systemPromptAddition (injected by _build_system_head).
    Do not repeat the addition here — just set up the conversation frame.
    """
    context = (context or "").strip()
    name = aspect.get("name", "Layla")
    title = (aspect.get("title") or "").strip()
    # One-line character anchor so the model knows who is speaking, without echoing the full system head
    anchor = f"[Active aspect: {name}" + (f" — {title}" if title else "") + "]"

    # We no longer teach the model the "[REFUSED: reason]" marker on ANY aspect. Even scoped to the
    # will_refuse gatekeeper (Lilith), a small model pattern-completes a refusal template: it would
    # ANSWER a benign question and then append "REFUSED: too broad" / render "## REFUSED: …" as a
    # heading (the transcript bug + the friend's "please? :D" report). Genuine harmful requests are
    # declined in plain language per the content-policy block in the system head; the leading
    # [REFUSED:] parser in reasoning_handler remains only as a defensive catch for a stray marker.

    parts = []
    if head:
        parts.append(head)
    parts.append(
        anchor + " Reply as " + name + " only, in her style. "
    )
    if convo_block:
        parts.append(f"Recent conversation:\n{convo_block}")
    if context.strip():
        parts.append(f"Context (workspace / files):\n{context[:1500]}")
    parts.append(f"User: {message}\n{name}:")

    return "\n\n".join(parts)


# Tool shortlist ordering after policy clamp (deterministic; complements prompt bias). Weights are the
# aspect's own: personalities/<id>.json "tools"."order_weights".


def order_tools_for_aspect(names: list[str], aspect_id: str, cfg: dict | None) -> list[str]:
    if not names:
        return []
    if cfg is not None and not cfg.get("aspect_tool_ordering_enabled", True):
        return sorted(names)
    aid = (aspect_id or "morrigan").strip().lower()
    from services.personality.aspect_data import aspect_value

    wmap = aspect_value(aid, "tools", "order_weights", default={})
    if not isinstance(wmap, dict):
        wmap = {}

    def sort_key(t: str) -> tuple:
        return (-float(wmap.get(t, 1.0)), t)

    return sorted(names, key=sort_key)


# ── Anti-fabrication directive for the parse_failed / tool-unavailable fallback ──
#
# TELL THE MODEL IT FAILED. agent_loop's parse_failed fallback used to build an ORDINARY
# conversational prompt — nothing in it said a tool had just failed to run — so the model answered as
# though it had the data. Asked for README.md's first heading it confidently produced "What this
# project is", then "Introduction", then invented a whole markdown block. The file was never opened.
# Every one of those reached the user as a normal answer, and steps[] recorded only a reason step, so
# from the outside it was indistinguishable from a considered reply.
#
# This is the LAST line of defence and it has to hold when everything upstream fails: a tool crashing,
# a path not resolving, a permission refused. Being unable to answer is a fine outcome for a local
# assistant. Inventing the contents of the operator's own files is not — it is corrosive in a product
# whose entire proposition is that it runs on YOUR machine against YOUR data.
#
# Lives HERE, beside build_standard_prompt which consumes it, because that is where prompt
# assembly belongs — and because agent_loop.py is capped at 1000 lines by
# test_architecture_boundaries, which correctly refuses to let it grow another import.
NO_FILE_ACCESS_DIRECTIVE = (
    "\n\nIMPORTANT — you could NOT access the file, path or resource this request names. "
    "You have not seen its contents. Do NOT state, quote, summarise or describe what is in it, and "
    "do NOT invent headings, line numbers or structure. Say plainly that you could not read it, name "
    "what you tried, and ask for the exact path — or answer only the part of the request that needs "
    "no file access."
)
