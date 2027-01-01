"""
Response text cleaning and formatting for the agent loop.

Extracted from agent_loop.py — Phase 2 decomposition.
These functions clean model output before it reaches the user.
"""
import functools
import json
import logging
import re
import time
from collections.abc import Callable

logger = logging.getLogger("layla")


def is_junk_reply(content: str) -> bool:
    """True if content is junk that must never reach the user.

    Catches:
    - empty / whitespace-only
    - repeated 'assistant: I replied.' echo loops
    - raw decision-JSON blobs (model confusing tool-decision format with final reply)
    """
    if not content or not content.strip():
        return True
    s = content.strip().lower()
    if s == "i replied." or s == "assistant: i replied.":
        return True
    remainder = re.sub(r"\s*assistant\s*:\s*i\s+replied\.\s*", " ", s, flags=re.IGNORECASE).strip()
    if len(remainder) < 15 and ("assistant" in s and "i replied" in s):
        return True
    stripped = content.strip()
    if stripped.startswith("{"):
        _decision_keys = ("\"action\"", "\"tool\"", "\"thought\"", "\"ok\"", "\"objective_complete\"", "\"args\"")
        hits = sum(1 for k in _decision_keys if k in stripped)
        if hits >= 2:
            return True
        # A raw tool-RESULT dict ({"ok": false, "error": "…"} / {"ok": true, "_empty_output": true})
        # has only ONE decision key, so it slipped past the >=2 check and leaked verbatim into the
        # /agent bubble. If the WHOLE reply parses to a dict whose keys are ALL internal tool-result/
        # status keys (no prose), it is scaffolding, never a user reply.
        if stripped.endswith("}"):
            try:
                import json as _json
                _obj = _json.loads(stripped)
                _tool_keys = {
                    "ok", "error", "reason", "message", "_empty_output", "action", "tool", "thought",
                    "args", "objective_complete", "status", "path", "output", "result", "tool_calls",
                    "memories", "approval_id", "approval_required", "stdout", "stderr", "returncode",
                }
                if isinstance(_obj, dict) and _obj and all(str(k) in _tool_keys for k in _obj):
                    return True
            except Exception:
                pass
    return False


# Signals that a question genuinely needs tools/context (workspace, memory, web, exec,
# or the user's own data) — if any appears, it is NOT self-contained and the agent should
# be free to use tools. Kept as multi-word phrases so common words don't over-trigger.
_NEEDS_TOOLS_SIGNALS = (
    # workspace / files / code-in-repo
    "this file", "the file", "this repo", "the repo", "this project", "my project",
    "the code", "this code", "my code", "the codebase", "workspace", "directory",
    "read ", "open ", "edit ", "create a file", "write a file", "save ", "delete ",
    "list dir", "list the", "in the folder", "the function ", "this function",
    # memory / recall / personal data
    "remember", "recall", "we discussed", "did we", "last time", "earlier you",
    "my note", "our conversation", "what did we", "what's my", "what is my", "my name",
    "my todo", "my goal", "my plan",
    # web / current events
    "search for", "google", "look up", "latest", "current news", "today's", "weather",
    "browse", "http://", "https://", "www.",
    # exec / system. NB "install " keeps the trailing space so the imperative ("install numpy")
    # triggers but the adjective ("installed features", "what's installed") does NOT — the latter
    # is a question about state she can answer directly, not a command to run.
    "run ", "execute", "install ", "pip ", "npm ", "git ", "the terminal", "shell command",
    "compile", "build the",
    # file write / path operations
    "write path", "write to", "with content", "append to", "save to", "overwrite",
    "output to", "into the file", "write file",
)

# The subset of tool signals a general how-to / explain question would NEVER contain —
# memory/personal/web/exec. These VETO the general-QA fast-path shortcut (unlike the soft
# file/read/open/code signals, which a legitimate "how do I read a file?" question does mention).
_HARD_TOOL_SIGNALS = (
    "remember", "recall", "we discussed", "did we", "last time", "earlier you",
    "my note", "our conversation", "what did we", "what's my", "what is my", "my name",
    "my todo", "my goal", "my plan", "my project", "my code",
    "search for", "google", "look up", "latest", "current news", "today's", "weather",
    "browse", "http://", "https://", "www.",
    "run ", "execute", "install ", "pip ", "npm ", "git ", "the terminal", "shell command",
)

# a filesystem path (Windows drive, or a path starting with / ./ ../ ~/) → needs a tool.
# Deliberately narrow so casual slashes ("km/h", "and/or") don't trigger it.
_PATH_RE = re.compile(r"[A-Za-z]:[\\/]|(?:^|\s)(?:\.{1,2}/|~/|/)[\w.-]+/")
_FILENAME_RE = re.compile(
    r"\b[\w-]+\.(?:txt|py|json|md|js|ts|jsx|tsx|csv|ya?ml|html?|css|xml|cpp?|hpp?|java|go|"
    r"rs|sh|toml|ini|log|pdf|png|jpe?g|gguf|env|cfg|sql|rb|php)\b",
    re.IGNORECASE,
)

# A general how-to / explain / define / code-generation question is answerable from the model
# itself even when it mentions read/open/write/file/code — it asks ABOUT a concept, it does not
# ask Layla to operate on the user's files. Without this, "how do I read a file in python?"
# trips the broad "read " signal below and gets routed into (failing) tool calls.
_GENERAL_QA_PREFIXES = (
    "how do i", "how do you", "how can i", "how would i", "how to", "how does", "how is",
    "what is", "what's", "what are", "what does", "whats the", "explain", "define", "describe",
    "why ", "when should", "when do", "difference between", "compare ", "pros and cons",
    "write a function", "write a python", "write a script", "give me an example",
    "show me an example", "example of", "teach me", "help me understand", "can you explain",
)
# Signals that a question points at a CONCRETE file/repo/workspace (these genuinely need tools
# and so must veto the general-QA short-circuit above).
_WORKSPACE_REF_SIGNALS = (
    "this file", "the file", "this repo", "the repo", "this project", "my project",
    "the code", "this code", "my code", "the codebase", "workspace", "in the folder",
    "the function ", "this function", "my note", "our conversation",
)
# Possessive reference to the user's STORED personal data (regardless of interrogative form): these
# need memory/tools to answer, so an IMPERATIVE like "summarize my emails" / "check my calendar" is NOT
# self-contained (audit #4 — the old guard required a '?', so possessive imperatives fell through to
# self-contained and the model hallucinated an answer with tools suppressed). Gated on a personal-DATA
# noun so genuinely self-contained possessives ("write a poem about my dog") are unaffected.
_PERSONAL_DATA_RE = re.compile(
    r"\b(?:my|our)\b[^?.!\n]{0,30}?\b(?:e-?mails?|calendar|schedule|meeting\s+notes?|meetings?|"
    r"notes?|files?|documents?|docs?|messages?|inbox|tasks?|to-?dos?|todo\s*list|goals?|plans?|"
    r"drafts?|history|memories|reminders?|contacts?|conversations?|chats?|projects?|folders?|"
    r"appointments?|events?)\b",
    re.IGNORECASE,
)


# Work on code that already exists ("fix the failing tests", "add a dark mode to the app"). Answered without tools she
# can only talk about code she has not opened. Verbs that are also everyday words need an unmistakable software noun.
_CODE_NOUN = (r"(?:modules?|parsers?|apps?|application|apis?|endpoints?|backend|frontend|servers?|unit\s+tests?|test\s+suite|"
              r"components?|codebase|repo(?:sitory)?|login|database|scripts?|cli|middleware|routers?)")
_WORK_REQUEST_RE = re.compile(
    r"^(?:(?:please|now|then|ok(?:ay)?|can\s+you|could\s+you|analy[sz]e\s+and|review\s+and)[\s,]+)*"
    r"(?:(?:fix|debug|refactor|rename|migrate|optimi[sz]e|lint|deploy|implement)\b[^\n]{0,80}?\b(?:the|this|that|my|our|all)\s"
    r"[^\n]{0,40}?\b(?:" + _CODE_NOUN + r"|tests?|bugs?|class(?:es)?|methods?|functions?|builds?|errors?|crash(?:es)?|flow|ui|page)\b"
    r"|(?:add|write|update|change|remove|improve|analy[sz]e|review|extend)\b[^\n]{0,80}?\b(?:the|this|that|my|our)\s"
    r"[^\n]{0,40}?\b" + _CODE_NOUN + r"\b)",
    re.IGNORECASE,
)


def _signals(words: tuple[str, ...]) -> re.Pattern:
    """Any of ``words``, starting at a word start: "run " is not in "overrun ", "git " is not in "digit "."""
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + ")")


_NEEDS_TOOLS_RE, _HARD_TOOL_RE = _signals(_NEEDS_TOOLS_SIGNALS), _signals(_HARD_TOOL_SIGNALS)
_PASTED_RE = re.compile(r"```|:\s*\S")  # the material is in the message itself


def is_self_contained_question(goal: str) -> bool:
    """True when a goal is answerable from the model alone — no tools/files/memory/web.

    Used to keep the agent from wasting its tool budget (and hitting max-tool-calls) on
    general-knowledge / math / writing / translation / reasoning questions it can just
    answer. Conservative: any signal that real context is needed returns False.
    """
    g = (goal or "").strip()
    gl = g.lower()
    if not g or len(g) > 2000:
        return False
    # Greetings / acknowledgements / tiny chit-chat → answer directly in a SINGLE voice
    # (no tools, no planning, and critically no multi-aspect deliberation — for "hi" that
    # concatenated several aspects' greetings into a repeating loop with stray [REFUSED:] tags).
    if re.match(
        r"^(hi+|hey+|hello+|yo|sup|hiya|howdy|greetings|gm|gn|"
        r"good\s?(morning|afternoon|evening|night)|thx|thanks?|thank\s?you|ty|"
        r"ok(ay)?|k|yes|yep|yeah|no|nope|cool|nice|great|awesome|sure|"
        r"how\s?are\s?you|how'?s\s?it\s?going|what'?s\s?up|wassup|hru)[\s!.?,]*$",
        gl,
    ):
        return True
    # Non-greeting inputs shorter than 3 chars ("x", "?") aren't real questions — let the loop decide.
    if len(g) < 3:
        return False
    # "Search your memory for ..." / "do you remember ..." needs search_memories. Without this, the router's
    # fast path answered it straight from the model and the agent loop (and its memory tools) never ran:
    # 0 of 12 live runs searched. The pattern has one owner, the intent router.
    from services.tools.intent_router import _is_memory_lookup

    if _is_memory_lookup(g):
        return False
    # General how-to / explain / code-generation Q&A is self-contained even when it mentions
    # file/read/write/code words — but only if it doesn't point at a concrete file/repo/path AND
    # carries no hard tool signal (memory/personal/web/exec, e.g. "what's my name?").
    _points_at_workspace = bool(
        _PATH_RE.search(g) or _FILENAME_RE.search(g)
        or any(s in gl for s in _WORKSPACE_REF_SIGNALS)
    )
    _hard = bool(_HARD_TOOL_RE.search(gl)) or bool(_PERSONAL_DATA_RE.search(gl))
    if not _points_at_workspace and not _hard and any(gl.startswith(p) for p in _GENERAL_QA_PREFIXES):
        return True
    if _NEEDS_TOOLS_RE.search(gl):
        return False
    if _WORK_REQUEST_RE.search(g) and not _PASTED_RE.search(g):
        return False
    # a filesystem path or a filename with a known extension → a tool is needed
    if _PATH_RE.search(g) or _FILENAME_RE.search(g):
        return False
    # A possessive reference to the user's stored personal data implies memory/tools — whether phrased
    # as a question ("what's in my todo list?") OR an imperative ("summarize my emails") (audit #4).
    if _PERSONAL_DATA_RE.search(gl):
        return False
    return True


def looks_like_raw_tool_dict(text: str) -> bool:
    """True when `text` is a dumped tool-result dict leaking through as an 'answer'.

    The agent sometimes finishes a run having only made tool calls (no natural-language
    reason step); the raw `{"ok": false, "error": ...}` then leaks to the user. Detect
    that shape so callers can synthesize a real answer instead of showing JSON.
    """
    t = (text or "").strip()
    # Strip a markdown code fence — models almost always wrap JSON in ```json … ```.
    _m = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", t, re.DOTALL | re.IGNORECASE)
    if _m:
        t = _m.group(1).strip()
    if not ((t.startswith("{") and t.endswith("}")) or (t.startswith("[") and t.endswith("]"))):
        return False
    try:
        d = json.loads(t)
    except Exception:
        return False
    # Unwrap a single-element list wrapper: [{"ok": false, …}].
    if isinstance(d, list):
        d = d[0] if len(d) == 1 and isinstance(d[0], dict) else None
    if not isinstance(d, dict):
        return False
    keys = set(d.keys())
    return bool(keys & {"ok", "error", "reason", "_deterministic_return", "_empty_output", "message"})


def synthesize_direct_answer(goal: str, *, aspect_id: str = "", max_tokens: int = 320) -> str:
    """Answer the user's question directly from the model (no tools).

    The escape hatch for trivial Q&A the agent wrongly routed into (failed) tool calls:
    ask the model to just answer. Best-effort — returns "" if the model is unavailable.
    """
    g = (goal or "").strip()
    if not g:
        return ""
    try:
        from services.llm.llm_gateway import run_completion
        prompt = (
            "Answer the user's question or request directly, correctly, and concisely. "
            "Do not mention tools, files, or steps — just give the answer.\n\n"
            f"User: {g}\nAnswer:"
        )
        out = run_completion(prompt, max_tokens=max_tokens, temperature=0.2, stream=False)
        if isinstance(out, dict):
            text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content", "") or ""
            text = clean_response_text(text)
            text = truncate_at_next_user_turn(text).strip()
            if text and not looks_like_raw_tool_dict(text):
                return text
    except Exception as e:  # noqa: BLE001
        logger.debug("synthesize_direct_answer failed: %s", e)
    return ""


def quick_reply_for_trivial_turn(goal: str) -> str:
    """Return instant deterministic replies for tiny chat turns."""
    g = (goal or "").strip()
    if not g:
        return ""
    import runtime_safety

    if runtime_safety.load_config().get("force_full_pipeline", False):  # debugging: every turn runs the whole loop
        return ""
    gl = g.lower()
    if gl.startswith("reply exactly "):
        exact = g[len("reply exactly "):].strip().strip("\"'`")
        return exact[:120]
    if gl.startswith("say exactly "):
        exact = g[len("say exactly "):].strip().strip("\"'`")
        return exact[:120]
    if gl in {"ok", "okay", "yes", "yep", "no", "nope"}:
        return "Got it."
    if re.match(
        r"^(how are you( doing)?|what'?s up|wassup|how'?s it going|you good)\??$",
        gl,
    ):
        return "I'm good. What do you need?"
    return ""


def truncate_at_next_user_turn(text: str) -> str:
    """Keep only the first reply; cut at the first 'User:' so we don't save/show the model continuing the dialogue."""
    if not text or not text.strip():
        return (text or "").strip()
    t = text.strip()
    # A leading fake "User:"/"Human:"/"You:" turn (any case) — strip it, keep the real reply that
    # follows, then RE-STRIP a leading speaker label the turn-removal just EXPOSED. strip_junk_from_reply
    # runs its label strip BEFORE this truncate, so an "<Aspect>:" hidden on line 2 behind the fake
    # "User:" line survived (the "two tags" role-play leak); re-running the strip here closes it.
    if re.match(r"^\s*(?:User|Human|You)\s*:", t, re.IGNORECASE):
        m = re.search(r"^\s*(?:User|Human|You)\s*:[^\n]*?\s+([A-Za-z]+)\s*:", t, re.IGNORECASE)
        if m:
            t = t[m.start(1):].strip()
        else:
            first_line_end = t.find("\n")
            if first_line_end != -1:
                t = t[first_line_end + 1:].strip()
            else:
                # No newline: the real answer is on the SAME line after the fake "Human:" label. Deleting
                # the whole line discarded it → empty reply → the router's "couldn't generate" standby.
                # Strip only the leading role label and keep the answer that follows it.
                t = re.sub(r"^\s*(?:User|Human|You)\s*:\s*", "", t, flags=re.IGNORECASE).strip()
        # Re-strip the exposed head: an aspect label ("Morrigan:") and/or a bare role line
        # ("Assistant\n", "Human:") the model stacked behind the fake turn. Bounded loop for stacks.
        for _ in range(3):
            _before = t
            t = _strip_leading_speaker_label(t).strip()
            t = re.sub(r"^[ \t]*(?:Assistant|Bot|AI|Human|User|You)[ \t]*(?::[ \t]*|\n+)", "", t, flags=re.IGNORECASE).strip()
            if t == _before:
                break
    # Fenced code regions: a "User:" INSIDE a ``` / ~~~ block is legitimate content (a chat-transcript
    # example, a YAML/log snippet), NOT the model role-playing the next turn — never cut there, or an
    # answer showing a sample dialogue was silently chopped mid-code-block (with an unclosed fence).
    _fence_spans = []
    _open = None
    for _fm in re.finditer(r"(?m)^[ \t]*(`{3,}|~{3,})", t):
        _ch = _fm.group(1)[0]
        if _open is None:
            _open = (_fm.start(), _ch)
        elif _ch == _open[1]:
            _fence_spans.append((_open[0], _fm.end()))
            _open = None
    if _open is not None:
        _fence_spans.append((_open[0], len(t)))  # unclosed fence runs to the end

    def _in_fence(idx: int) -> bool:
        return any(a <= idx < b for a, b in _fence_spans)

    # Cut where the model starts role-playing the NEXT turn — either the USER side
    # ("User:"/"You:"/"Human:") OR its OWN side ("Assistant:"/"Bot:"/"AI:", the weak-model
    # "answer\nAssistant: anything else?" self-continuation). Word boundary + a real boundary
    # (line start / after newline / after sentence-ending punctuation) so an ordinary
    # "thank you:" mid-prose is not mistaken for a turn — e.g. "…grass is green. You: hey there".
    # Aspect NAMES are deliberately NOT cut here (a "Echo:" glossary reply must survive); the
    # leading aspect self-label is already handled by strip_junk_from_reply upstream.
    _user_side = ("user", "you", "human")
    for mt in re.finditer(r"\b(User|You|Human|Assistant|Bot|AI)\s*:", t, re.IGNORECASE):
        i = mt.start()
        if _in_fence(i):
            continue
        _label = mt.group(1).lower()
        prev = t[:i].rstrip()
        _line_start = (i == 0 or t[i - 1] == "\n")
        # Case rule: a LINE-START label is an unambiguous turn in any case (weak models lowercase
        # role tags — "Paris.\nuser: thanks"). A MID-SENTENCE ". label:" is only a turn when the
        # tag is Capitalized; a lowercase mid-line "…thank you:" stays prose.
        if not _line_start:
            if not (prev and prev[-1] in ".!?"):
                continue
            if not mt.group(1)[0].isupper():
                continue
        if _label in _user_side:
            # A MID-LINE ". You:" that PAIRS with a following assistant/aspect turn is a quoted dialogue
            # EXAMPLE the user asked for ("Sure. You: Hi. Assistant: Hello!") — not the model role-playing
            # the next turn, so don't cut it. A LINE-START "User:" is the common next-turn hallucination.
            if not _line_start and re.search(
                r"\b(?:Assistant|Bot|AI|Layla|" + _aspect_names_alt() + r")\s*:",
                t[mt.end():mt.end() + 200], re.IGNORECASE,
            ):
                continue
        else:
            # Assistant/Bot/AI side: an "Assistant:" that RESPONDS to a shown "User:"/"You:" turn just
            # before it is the reply half of a quoted dialogue example — keep it. A fabricated own-turn
            # ("answer.\nAssistant: anything else?") has ordinary prose (not a role turn) before it.
            if re.search(r"\b(?:User|You|Human)\s*:", t[max(0, i - 120):i], re.IGNORECASE):
                continue
        cut = t[:i].strip()
        return cut if cut else t
    return t


# Bracketed control/scaffold tags stripped from streamed + final output. The trailing
# alternation matches per-aspect deliberation scaffold like "[⚔ MORRIGAN]" / "[✦ NYX]"
# (the [^\]]* before the name absorbs the sigil) so multi-aspect debate lines can never
# leak into a reply even if deliberation is somehow triggered.
_STREAM_MARKER_RE = re.compile(
    r"\[(?:EARNED_TITLE|TOOL|REFUSED|INQUIRY|MERGE|THINK|PLAN|STEP|ANSWER|CONCLUSION|"
    r"ASPECT|NOTE|SYSTEM|CONTEXT|Active aspect|"
    r"[^\]]*\b(?:ASPECT_NAMES))\b[^\]]*\]",
    re.IGNORECASE,
)
# Generic bracketed ALL-CAPS scaffold catch-all — parity with the done-frame strip (see the
# "[AFFIRMATIVE: …]/[OBSERVATION: …]" rule below). The enumerated set above can't cover the tags a
# weak model INVENTS; without this in the streaming filter a closed "[OBSERVATION: …]" flashed live
# in the bubble for the whole generation and only vanished at the done frame. NOT case-insensitive
# (must be genuinely ALL-CAPS) so title-case "[Note: …]" prose is untouched; TOOL stays excluded
# (it is a truncation point handled separately).
_STREAM_ALLCAPS_MARKER_RE = re.compile(r"\[(?!TOOL\b)[A-Z][A-Z0-9_]{2,}\s*:[^\]]*\]")

# Canonical persona/aspect labels. A weak model routinely opens its reply with a speaker tag that
# MIRRORS the UI's own aspect chip ("Morrigan:", "⚔ Morrigan:", "**Morrigan:**", "## Morrigan",
# "Layla ⚔ Morrigan:", a bare sigil) — so the same tag renders TWICE ("two tags, one broken").
# The old strip only caught the bare `Name:` form. _strip_leading_speaker_label() below covers the
# full decorated/sigil/heading/Layla/newline vocabulary, NAME-GATED so a real heading ("## Overview")
# or prose that merely starts with a word is never touched.
# Names and sigils come from the loaded aspects (personalities/*.json), so an added aspect's self-label is
# stripped too; the literals are only the floor if the aspects cannot be read.
_ASPECT_NAMES_FLOOR = ("Layla", "Morrigan", "Nyx", "Echo", "Eris", "Cassandra", "Lilith")
_ASPECT_SIGILS_FLOOR = "⚔✦◎⚡⌖⊛"


def _aspect_names_base() -> tuple[str, ...]:
    try:
        from services.personality.aspect_data import aspect_names

        names = [n for n in aspect_names() if n]
    except Exception:
        names = []
    out = ["Layla"] + [n for n in (names or list(_ASPECT_NAMES_FLOOR)) if n != "Layla"]
    return tuple(dict.fromkeys(out))


def _aspect_names_alt() -> str:
    """The loaded aspects' names as a regex alternation, without "Layla"."""
    return "|".join(re.escape(n) for n in _aspect_names_base() if n != "Layla")


@functools.lru_cache(maxsize=8)
def _with_aspect_names(pattern: re.Pattern, names: str) -> re.Pattern:
    """A module-level pattern with its ASPECT_NAMES placeholder filled in, recompiled only when the aspects change."""
    return re.compile(pattern.pattern.replace("ASPECT_NAMES", names), pattern.flags)


def stream_marker_re() -> re.Pattern:
    return _with_aspect_names(_STREAM_MARKER_RE, _aspect_names_alt())


def _aspect_sigils() -> str:
    try:
        from services.personality.aspect_data import aspect_sigils

        s = aspect_sigils()
    except Exception:
        s = ""
    return "".join(dict.fromkeys(_ASPECT_SIGILS_FLOOR + s))

# Custom (operator-created) aspect display names, resolved lazily + cached so a leading
# 'CustomName:' label is stripped on EVERY reply path (fast-path, /v1, Ollama, /voice, deliberation)
# without threading extra_names through each call site. Invalidated by custom_aspects.save/delete.
_custom_names_cache: tuple[str, ...] | None = None


def reset_custom_aspect_name_cache() -> None:
    global _custom_names_cache
    _custom_names_cache = None


def _known_custom_aspect_names() -> tuple[str, ...]:
    global _custom_names_cache
    if _custom_names_cache is not None:
        return _custom_names_cache
    out: list[str] = []
    try:
        from services.personality.custom_aspects import list_custom_aspects
        for a in list_custom_aspects():
            if not isinstance(a, dict):
                continue
            n = str(a.get("name") or "").strip()
            # Skip built-ins (already covered) and absurd/blank names.
            if n and n.lower() not in {b.lower() for b in _aspect_names_base()} and 1 <= len(n) <= 60 and n not in out:
                out.append(n)
    except Exception:
        pass
    _custom_names_cache = tuple(out)
    return _custom_names_cache


def _strip_leading_speaker_label(t: str, extra_names: tuple[str, ...] = (), active_names: set[str] | None = None) -> str:
    """Remove a leading speaker/persona label that mirrors the UI's aspect chip.

    NAME-GATED: the label must contain 'Layla', a Layla sigil, or a (built-in or custom) aspect
    name — so a legitimate markdown heading ('## Overview') or prose beginning with an ordinary
    word is never stripped. Handles: bare 'Morrigan:', 'Layla:', sigil forms '⚔ Morrigan[:]',
    markdown '**Morrigan:**' / '## Morrigan' / '> Morrigan:', name-on-its-own-line 'Morrigan\\n',
    the composite 'Layla ⚔ Morrigan:', and a bare leading sigil. Only strips when real prose
    follows (never nukes the whole reply — that would trip the empty-reply fallback).

    ``active_names`` (lower-cased): when provided, a BARE (undecorated) 'Name:' / 'Name\\n' is stripped
    ONLY if Name is in this set (the active aspect + 'Layla' + customs). This preserves a definitional
    reply whose SUBJECT is an aspect-name word ('Echo: a repetition of sound') for a NON-active aspect,
    while still removing the active aspect's self-label. Decorated forms (sigil/markdown/dash/bracket/
    paren/composite) are unambiguous self-labels and always strip. When None (streaming / no aspect
    context) the bare form strips defensively for all names, as before."""
    if not t:
        return t
    names = tuple(n for n in (_aspect_names_base() + tuple(extra_names) + _known_custom_aspect_names()) if n)
    if not names:
        return t
    if "(" in t[:160]:  # a council's first section heading is content, not a self-label
        try:
            import orchestrator
            from services.personality.lanes import is_council_heading

            if is_council_heading(t, orchestrator._load_aspects()):
                return t
        except Exception as e:
            logger.debug("council heading check failed: %s", e)
    name_alt = "|".join(re.escape(n) for n in names)
    # Tolerate a trailing VS16 (U+FE0F) emoji variation selector on the sigil ("⚔️ Morrigan:") — the
    # bare codepoint is in _aspect_sigils() but the presentation selector after it broke the ^ anchor.
    sig = "[" + _aspect_sigils() + "]️?"
    # `core` = optional "Layla", a sigil on EITHER side of the name (sigil-then-name "⚔ Morrigan"
    # AND name-then-sigil "Morrigan ⚡"), and an optional aspect name — requiring ≥1 real token.
    # Name boundary: "(?![A-Za-z0-9])" instead of "\b" so a name wrapped in UNDERSCORE emphasis
    # ("__Nyx__:") is still recognized — "\b" fails between "x" and "_" (both word chars), which let
    # the whole "__Nyx__:" label leak. It still rejects "Nyxlike" (followed by a letter) as prose.
    _nb = r"(?![A-Za-z0-9])"
    core = (
        r"(?:Layla" + _nb + r"[ \t]*)?(?:" + sig + r"[ \t]*)?(?:(?:" + name_alt + r")" + _nb + r"[ \t]*)?(?:" + sig + r"[ \t]*)?"
    )
    # Decoration allowed BETWEEN the name and the ':' — the chip anchor "[Active aspect: Morrigan —
    # The Blade]" gets reformatted by the model as "Morrigan (The Blade):", "Morrigan [The Blade]:",
    # "Morrigan — The Blade:", "Morrigan, The Blade:", or a parenthesized sigil "Morrigan (⚔):". The
    # LABEL group still gates on a real name, so "(Coding): …" alone (no name) is never stripped.
    # The dash/comma facet must be TITLE-CASE (start with an uppercase letter) — otherwise a legitimate
    # reply that opens with an aspect name + a lowercase sentence connective ("Morrigan, in short: …",
    # "Eris, discovered in 2005, is: …") had its whole leading clause silently deleted as a fake label.
    # (?-i:[A-Z]) forces case-sensitivity for the facet's first letter despite the patterns' IGNORECASE
    # flag — with a plain [A-Z] under IGNORECASE a lowercase connective ("in short") still matched.
    deco_after = r"(?:[ \t]*\([^)\n]*\))?(?:[ \t]*\[[^\]\n]{1,30}\])?(?:[ \t]*[-–—,][ \t]*(?-i:[A-Z])[^:\n]{0,29})?"
    # Case 1 — colon-terminated, optionally wrapped in markdown emphasis/heading/blockquote.
    # The label's OPENING emphasis is captured as `em`; a trailing emphasis marker is consumed ONLY
    # when it matches that opening ("**Morrigan**:" / "**Morrigan:**"). Without an opening emphasis no
    # trailing marker is eaten — otherwise the answer's OWN bold ("Morrigan: **Use a set.**") lost its
    # leading "**" and stranded the closing one ("Use a set.**").
    pat_colon = re.compile(
        r"^[ \t]*(?:>[ \t]*)?(?:#{1,6}[ \t]*)?(?P<em>[*_]{1,2})?[ \t]*"
        r"(?P<label>" + core + r")" + deco_after +
        # exactly ONE closing marker, on ONE side of the colon (never both — the other "**" is the
        # answer's own emphasis): "**Morrigan**:" (before) OR "**Morrigan:**" (after) OR bare ":".
        r"(?(em)(?:(?P=em)[ \t]*:[ \t]*|[ \t]*:[ \t]*(?P=em)[ \t]*|[ \t]*:[ \t]*)|[ \t]*:[ \t]*)",
        re.IGNORECASE,
    )
    # Case 2 — the label sits alone on the first line (newline-terminated).
    pat_line = re.compile(
        r"^[ \t]*(?:>[ \t]*)?(?:#{1,6}[ \t]*)?(?:[*_]{1,2})?[ \t]*"
        r"(?P<label>" + core + r")" + deco_after + r"(?:[*_]{1,2})?[ \t]*\n+",
        re.IGNORECASE,
    )
    # Case 3 — DECORATED label (heading/emphasis/blockquote/sigil present) then whitespace+prose.
    # A bare name+space is intentionally NOT matched here (that needs a colon/newline) so prose
    # like "Echo the input back" is untouched.
    pat_dec = re.compile(
        r"^[ \t]*(?P<deco>(?:>[ \t]*)|(?:#{1,6}[ \t]*)|(?:[*_]{1,2})|(?:" + sig + r"[ \t]*))"
        r"(?:>[ \t]*|#{1,6}[ \t]*|[*_]{1,2}|[ \t])*"
        r"(?P<label>" + core + r")(?:[*_]{1,2})?[ \t]+(?=\S)",
        re.IGNORECASE,
    )
    # Case 4 — dash-separated label: "Morrigan - <prose>" / "⚔ Nyx — <prose>" (spaced hyphen or
    # en/em dash, no colon). Name-gated; the REQUIRED surrounding spaces keep "Morrigan-based"
    # (no spaces) and ordinary hyphenated prose safe.
    pat_dash = re.compile(
        r"^[ \t]*(?:>[ \t]*)?(?:#{1,3}[ \t]*)?(?:[*_]{1,2})?[ \t]*"
        r"(?P<label>" + core + r")(?:[*_]{1,2})?[ \t]+[-–—][ \t]+(?=\S)",
        re.IGNORECASE,
    )
    # Case 5 — name-then-sigil with only WHITESPACE before the prose ("Morrigan ⚔ <answer>", no colon/
    # dash/newline). `core` already allows a trailing sigil; the four patterns above all need a colon/
    # newline/dash/leading-deco, so this space-only form slipped through. The loop guards this pattern on
    # an ACTUAL sigil in the match (a sigil never appears in legit prose) so a bare "Morrigan the goddess"
    # head is NOT stripped — only a sigil-bearing self-label.
    pat_sig = re.compile(
        r"^[ \t]*(?P<label>" + core + r")(?=\S)",
        re.IGNORECASE,
    )

    def _has_token(label: str) -> bool:
        if re.search(sig, label):
            return True
        return bool(re.search(r"\b(?:" + name_alt + r")\b", label, re.IGNORECASE))

    for pat in (pat_colon, pat_line, pat_dash, pat_dec, pat_sig):
        m = pat.match(t)
        if not m:
            continue
        label = m.group("label") or ""
        deco = m.groupdict().get("deco") or ""
        if not _has_token(label) and not re.search(sig, deco):
            continue
        # pat_sig (name-then-sigil, whitespace-only separator) is only a self-label when a SIGIL is
        # actually present — "Morrigan the goddess" (bare name + prose) must stay untouched.
        if pat is pat_sig and not re.search(sig, m.group(0)):
            continue
        # The bare dash form "Name - <prose>" (no sigil, no colon) is ambiguous: aspect names are also
        # common words/mythic figures, so "Echo - repeat the last thing", "Eris - dwarf planet …" are
        # legit prose, not self-labels. Only strip it when there IS a self-label signal — a sigil in the
        # match, OR the post-dash clause is TITLE-CASE (a facet/answer opener like "Here is …").
        if pat is pat_dash and not re.search(sig, m.group(0)):
            _after = t[m.end():m.end() + 1]
            if _after and not _after.isupper():
                continue
        # Active-aspect gate for the BARE colon/newline form ("Echo:" / "Echo\n"): when we know the
        # active aspect, a bare aspect-name label for a NON-active aspect is a definition subject, not a
        # self-label — keep it ("Echo: a repetition of sound"). Decorated matches (a sigil/markdown/
        # paren/bracket/dash/comma in the matched span) are unambiguous self-labels and always strip.
        if active_names is not None and pat in (pat_colon, pat_line):
            _matched = m.group(0)
            # Strong self-label signals: sigil, markdown emphasis, paren/bracket/dash/comma facet. A
            # heading '#'/blockquote '>' is EXCLUDED — '## Morrigan' can be a section heading whose
            # subject is the name, so it is gated on the active aspect like the bare 'Name:' form.
            _decorated = bool(re.search(r"[*_()\[\]—–,-]", _matched) or re.search(sig, _matched))
            if not _decorated:
                _nm = re.search(r"(?:" + name_alt + r")", label, re.IGNORECASE)
                if _nm and _nm.group(0).lower() not in active_names:
                    continue
        rest = t[m.end():].lstrip()
        if not rest:
            return t  # never nuke the whole reply
        return rest
    return t


def stream_safe_prefix(raw: str, already_emitted: int) -> tuple[str, int]:
    """Incremental marker filter for the streaming hot path.

    Returns ``(delta, new_emitted_len)`` — the next chunk safe to send to the client and the
    updated emitted length. Holds back everything from an UNCLOSED ``[`` (a marker still being
    generated) and strips any COMPLETE ``[MARKER …]`` before emitting, so control tags never
    flash mid-stream. The final done-frame still runs full strip_junk_from_reply.
    """
    safe_end = len(raw)
    lb = raw.rfind("[")
    if lb != -1 and "]" not in raw[lb:]:
        safe_end = lb  # a bracket is open — hold from it until it closes (or the stream ends)
    # [TOOL is a TRUNCATION point, not a self-contained tag: everything after it is leaked tool
    # scaffolding ("[TOOL: web_search]\nquery:…\nRAW RESULTS: {…}"). _STREAM_MARKER_RE only removes the
    # closed "[TOOL: …]" bracket and let the raw body flash live; mirror the done-frame's
    # truncate-from-TOOL so the tool internals never render during streaming.
    _tool = re.search(r"\[TOOL\b", raw[:safe_end], re.IGNORECASE)
    if _tool:
        safe_end = min(safe_end, _tool.start())
    # Hold from an UNCLOSED reasoning-trace tag (<think>/<reasoning>/…) so a CoT model's chain of
    # thought never flashes live; once the closing tag streams in, _strip_reasoning_traces removes it.
    _rt = re.search(r"<(?:think|thinking|reasoning|scratchpad|reflection)\b", raw[:safe_end], re.IGNORECASE)
    if _rt and not re.search(r"</(?:think|thinking|reasoning|scratchpad|reflection)\s*>", raw[_rt.start():safe_end], re.IGNORECASE):
        safe_end = min(safe_end, _rt.start())
    # Also hold from a trailing PARTIAL '<' opener the tokenizer split across chunks ('<', '<t',
    # '<thi' before the whole '<think>' — the word-boundary regex above needs the full tag). Without
    # this the '<' fragment leaked live and, once the block later stripped, the emit counter desynced
    # and sliced into the answer ("<eal answer."). Mirror the '[' hold. Only fires when the trailing
    # fragment is a genuine prefix of a reasoning opener, so ordinary "a < b" is untouched.
    _openers = ("<think", "<thinking", "<reasoning", "<scratchpad", "<reflection")
    _lt = raw.rfind("<", 0, safe_end)
    if _lt != -1 and ">" not in raw[_lt:safe_end]:
        _frag = raw[_lt:safe_end].lower()
        if any(op.startswith(_frag) for op in _openers):
            safe_end = min(safe_end, _lt)
    # lstrip leading whitespace so a model-emitted LEADING NEWLINE before the label ("\nMorrigan: …")
    # is removed BEFORE the name-gated strip — the strip's patterns anchor "^[ \t]*" (not "\s"), so a
    # leading "\n" defeated them and the doubled "Morrigan:" tag streamed live for the whole generation.
    # The done frame already strips first; measuring already_emitted against the same lstripped string
    # every call keeps the emit counter consistent (leading whitespace is at position 0 and constant).
    clean = _strip_reasoning_traces(_STREAM_ALLCAPS_MARKER_RE.sub("", stream_marker_re().sub("", raw[:safe_end]))).lstrip()
    # A leading speaker label ("Morrigan:", "⚔ Morrigan", "**Nyx:**", "## Morrigan\n") must never
    # flash live. Strip it on EVERY call so `clean` is the SAME (stripped) string across the whole
    # stream — `already_emitted` is measured against it, so stripping only at emitted==0 mangled the
    # counter (raw vs stripped length mismatch → "TheMorrigan…"). While the buffer is still a
    # completed-but-answerless label, or a partial label mid-generation, HOLD until the answer text
    # arrives (so the name-gated strip fires against non-empty rest) instead of painting half a tag.
    if clean:
        # (1) HOLD an in-progress (UN-terminated) label BEFORE any strip. The strip is non-monotonic:
        # pat_dash strips "Morrigan — " early, but once the ":" arrives "Morrigan — Title:" becomes a
        # WHOLESALE label — emitting the pat_dash-partial then flipping desyncs the counter
        # ("The Blade— The Blade:"). _maybe_partial recognizes the no-terminator decorated/name/
        # composite forms (mirrors _strip_leading_speaker_label's coverage), so hold until resolved.
        if already_emitted == 0 and _maybe_partial_leading_label(clean):
            return "", 0
        # (2) LOOP-strip COMPLETE (terminated) labels — incl. STACKED "Layla\nMorrigan\nAnswer" + a
        # leading "assistant:" — so `clean` is the fully de-labelled string, consistent across the
        # whole stream (parity with the done-frame's multi-pass loop).
        for _ in range(5):
            _stripped = _strip_leading_speaker_label(clean)
            _stripped = re.sub(r"^[ \t]*(?:assistant|bot|ai)[ \t]*(?::[ \t]*|\n+)", "", _stripped, flags=re.IGNORECASE)
            if _stripped == clean:
                break
            clean = _stripped
        # (3) If what REMAINS after stripping complete labels is STILL a bare/partial label (the next
        # stacked label hasn't terminated yet), HOLD until the answer prose arrives.
        if already_emitted == 0 and (_is_bare_leading_label(clean) or _maybe_partial_leading_label(clean)):
            return "", 0
    if len(clean) <= already_emitted:
        return "", already_emitted
    return clean[already_emitted:], len(clean)


# BL-297: chars of growth between best-effort re-scans. Bounds the O(n^2) cost of re-scanning a
# growing buffer on the CPU tier; leakage is capped at ~one stride of a payload's CONTINUATION
# (the compound patterns need both indicators present, so the trigger phrase — not the harmful
# body — is what may stream before the cut).
_STREAM_GUARD_SCAN_STRIDE = 24


class StreamOutputGuard:
    """Best-effort LIVE content-safety gate for the SSE token stream (BL-297).

    Streaming emits tokens BEFORE the done-frame content_guard runs, so a Tier-1/Tier-2 payload
    used to stream in full and was only replaced retroactively (the UI honours ``blocked``) or not
    at all (a raw /v1 SDK client is never sent a retraction). This gate re-scans the accumulated
    emitted text with ``content_guard.check_output`` before each delta reaches the wire; once a
    payload matches it SUPPRESSES that delta and every later one, so the harmful CONTINUATION never
    streams. Callers should stop the loop when ``blocked`` flips; the done-frame floor
    (``_apply_output_floor`` / the /v1 stored-copy check) remains authoritative for the persisted
    and returned copy.

    Honesty (this is NOT a boundary):
      * A match needs both compound indicators present, so the trigger phrase and up to ~stride
        chars can stream before the body is cut. It reduces harm; it does not guarantee zero leak.
      * It is only as good as ``check_output``'s deterministic patterns.
      * A mid-stream match is always a SUBSET of the final text, and the patterns are existence
        lookaheads, so a live block implies the authoritative done-frame check also blocks — this
        never introduces a false positive the final check wouldn't have raised. On benign content
        it is a pure pass-through (identical stream to before).
      * The live scan FAILS OPEN on an unexpected exception (availability of the default UI path);
        the done-frame check, which sees the full text, is the real guarantee.
    """

    def __init__(self, cfg: dict | None = None, *, stride: int = _STREAM_GUARD_SCAN_STRIDE) -> None:
        self._cfg = cfg
        self.stride = max(1, int(stride))
        self.shown = ""
        self.blocked = False
        self.result = None
        self._last_scan_len = 0

    def _cfg_resolved(self) -> dict:
        if self._cfg is None:
            try:
                import runtime_safety
                self._cfg = runtime_safety.load_config()
            except Exception:
                self._cfg = {}
        return self._cfg

    def feed(self, delta: str) -> str:
        """Return the portion of ``delta`` that is safe to emit ("" once blocked)."""
        if self.blocked:
            return ""
        if not delta:
            return delta
        candidate = self.shown + delta
        if self._last_scan_len == 0 or (len(candidate) - self._last_scan_len) >= self.stride:
            self._last_scan_len = len(candidate)
            try:
                from services.safety.content_guard import check_output
                res = check_output(candidate, self._cfg_resolved())
            except Exception:
                res = None  # fail-open on the live scan; done-frame check is authoritative
            if res is not None and getattr(res, "blocked", False):
                self.blocked = True
                self.result = res
                return ""  # cut this delta AND everything after it
        self.shown = candidate
        return delta

    def safe_message(self) -> str:
        """The user-facing replacement for blocked content (empty-safe)."""
        try:
            from services.safety.content_guard import blocked_response
            if self.result is not None:
                return blocked_response(self.result)
        except Exception:
            pass
        return "Content blocked by safety policy."


def _is_bare_leading_label(s: str) -> bool:
    """True if the WHOLE buffer is a leading speaker label with no answer prose yet (the label
    completed — colon/newline/decoration/dash — before the answer streamed in). Detected by
    appending a sentinel prose char and checking the name-gated strip then fires; used by
    stream_safe_prefix to HOLD such a buffer instead of flashing the bare label live."""
    if not s or not s.strip():
        return False
    if _strip_leading_speaker_label(s) != s:
        return False  # s already strips → real prose follows the label → NOT a bare/answerless label
    probe = s + "\x00x"
    return _strip_leading_speaker_label(probe) != probe


def _maybe_partial_leading_label(s: str) -> bool:
    """True if ``s`` (the not-yet-emitted stream head) could still be an in-progress speaker label
    that hasn't terminated. Conservative: only holds a SHORT head that either opens with markdown/
    sigil decoration or is a strict prefix of an aspect/Layla name, and only until a ':'/newline or
    clear non-label content arrives — so ordinary replies are never delayed more than a token."""
    if not s or "\n" in s or ":" in s:
        return False
    head = s.lstrip()
    if not head or len(head) > 64:
        return False
    sig = "[" + _aspect_sigils() + "]"
    # (a) opens with markdown/sigil/blockquote decoration — any decorated label could follow.
    if re.match(r"^(?:>|#{1,3}|[*_]{1,2}|" + sig + r")", head):
        return True
    names = _aspect_names_base() + ("assistant",) + _known_custom_aspect_names()
    low = head.lower()
    # (b) a strict PREFIX of a name still being typed ("Mor" -> Morrigan).
    for _n in names:
        nl = _n.lower()
        if nl.startswith(low) and low != nl:
            return True
    # (c) THE GENERIC HOLD: a complete name (optionally Layla-/sigil-wrapped) followed ONLY by an
    # in-progress deco_after decoration (a sigil, "(Title", ", Title", "— Title") and nothing else
    # yet — i.e. the head is a strict PREFIX of a label _strip_leading_speaker_label WILL remove once
    # ':' arrives. Holding exactly these (anchored $, so "Morrigan is fierce" prose is NOT held)
    # guarantees no emitted prefix is later stripped, which is what desynced the counter for every
    # decorated form. Mirrors _strip_leading_speaker_label.deco_after so hold == strip.
    name_alt = "|".join(re.escape(n) for n in names if n)
    if re.match(
        r"^(?:Layla\b[ \t]*)?(?:" + sig + r"[ \t]*)?(?:" + name_alt + r")\b[ \t]*(?:" + sig + r"[ \t]*)?"
        r"(?:\([^)\n]*\)?[ \t]*|[-–—,][ \t]*[^:\n]{0,40}[ \t]*)?$",
        head, re.IGNORECASE,
    ):
        return True
    # (d) composite chip with a PARTIAL second name ("Layla ⚔ Mor") — the sigil is always present in
    # the UI chip, so require it (so a plain "Layla foo" 2-word reply is not held).
    if re.match(r"^Layla\b[ \t]*" + sig + r"[ \t]*[A-Za-z]*$", head, re.IGNORECASE):
        return True
    return False


def _collapse_repetition(text: str) -> str:
    """Cut a reply where it degenerates into repeated / near-duplicate sentences.

    Small local models loop — e.g. "Hi! What do you need? Hi there, can you clarify? Hello
    again, could you be specific?" — one greeting restated a dozen ways. Keep the first coherent
    run: walk sentences and stop at the first one whose 5-word normalized prefix was already
    seen. Conservative: only engages on 4+ sentences so it never touches a normal short reply,
    and it does NOT run inside fenced code blocks (repeated lines there can be legitimate).
    """
    if not text or len(text) < 120 or "```" in text:
        return text
    # Split into sentences while KEEPING the original separators. The capturing group makes
    # re.split return [sent0, sep0, sent1, sep1, ..., sentN] so a de-dup cut can rejoin with the
    # EXACT original whitespace. Rejoining with a plain " " instead flattened every newline —
    # a numbered list / multi-paragraph reply collapsed onto one line and all its structure was
    # lost the moment the done-frame content replaced the streamed text (Bug: "formatting gone").
    _toks = re.split(r"((?<=[.!?])\s+)", text.strip())
    parts = _toks[0::2]          # sentences
    seps = _toks[1::2]           # the whitespace that followed each sentence (len == len(parts) - 1)
    if len(parts) < 4:
        return text

    def _rejoin(n: int) -> str:
        """Rebuild the first n sentences using their ORIGINAL separators (newlines preserved)."""
        buf: list[str] = []
        for i in range(n):
            buf.append(parts[i])
            if i < n - 1 and i < len(seps):
                buf.append(seps[i])
        return "".join(buf).strip()

    # Greeting loop: the model restates a greeting several *different* ways ("Greetings…
    # Hello! … Hi there … Hello again …"). Lexical prefixes differ, so detect repeated greeting
    # OPENERS and cut at the second one — keeping the first clean greeting + its follow-up.
    _greet = re.compile(r"^(hi|hey+|hello|greetings|hiya|howdy|yo|sup)\b", re.IGNORECASE)
    greet_idxs = [i for i, p in enumerate(parts) if _greet.match(p.strip())]
    if len(greet_idxs) >= 2:
        cut = greet_idxs[1]
        return (_rejoin(cut) or parts[0].strip())
    # General loop: cut at the first sentence whose 5-word normalized prefix already appeared.
    seen: set[str] = set()
    kept_n = 0
    for p in parts:
        norm = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", p.lower())).strip()
        key = " ".join(norm.split()[:5])
        if key and len(key) > 6 and key in seen:
            break
        if key:
            seen.add(key)
        kept_n += 1
    # No cut → rebuild the whole thing verbatim (separators intact); a cut → keep the clean prefix.
    out = _rejoin(kept_n)
    return out or text


_FENCE_BLOCK_RE = re.compile(r"```[^\n]*\n.*?\n```", re.DOTALL)


def _collapse_duplicate_blocks(text: str) -> str:
    """Remove a trailing fenced code block that is a byte-identical reprint of an earlier one.

    A looping/KV-retried generation re-emits its answer, so the reply ends with the SAME
    ```code``` block it already showed (the 'code block then mangled duplicate' bug). The
    generic prose de-duper skips anything containing a fence, so this is the fence-safe path:
    it only cuts when the LAST block exactly matches an earlier block (normalized whitespace),
    dropping the duplicate and any lead-in prose after the original — never touching a reply
    whose fenced blocks are all distinct, and never editing content inside a single block.
    """
    if not text or text.count("```") < 4:
        return text
    blocks = list(_FENCE_BLOCK_RE.finditer(text))
    if len(blocks) < 2:
        return text

    def _body(m):
        # Compare the code BODY, not the whole block: a small model reprinting its answer often emits
        # a stray '```' before the reprint, so the second block's OPENING fence line differs
        # ("``` ```python" vs "python") even though the code is identical. Comparing whole blocks
        # missed that (live Spanish factorial reprint, 2026-08-04); comparing bodies catches it.
        s = m.group(0)
        first_nl = s.find("\n")
        last_fence = s.rfind("\n```")
        body = s[first_nl + 1: last_fence] if (first_nl != -1 and last_fence > first_nl) else s
        return re.sub(r"\s+", " ", body).strip().lower()

    last_body = _body(blocks[-1])
    if len(last_body) > 10:
        for b in blocks[:-1]:
            if _body(b) == last_body:
                # everything from the last (duplicate) block to the end is a reprint — cut from the
                # start of that block (which, for a stray-fence reprint, sits AT the stray '```', so
                # no dangling fence is left behind).
                return text[: blocks[-1].start()].rstrip()
    return text


_REASONING_BLOCK_RE = re.compile(
    r"<(think|thinking|reasoning|scratchpad|reflection)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)


_DECISION_ACTIONS = ("tool", "reason", "think", "none")


def _strip_leading_decision_echo(t: str) -> str:
    """Drop leading lines that echo the DECISION format ({"action":"tool","tool":"list_dir",…}).

    Live on jinx-20b the final reply often opened with the decision it had just made, then the real
    answer: '{"action":"tool",…}\\n\\nThe workspace contains: a.md, b.md'. is_junk_reply saw a reply
    starting with "{" holding decision keys and discarded ALL of it — the answer included — so the
    operator got "Ready. What do you need?". Only a line that parses as a decision object is removed.
    """
    if not t or not t.lstrip().startswith("{"):
        return t
    out = t.lstrip()
    for _ in range(4):
        line, sep, rest = out.partition("\n")
        try:
            obj = json.loads(line.strip())
        except Exception:
            break
        if not (isinstance(obj, dict) and str(obj.get("action") or "").lower() in _DECISION_ACTIONS):
            break
        out = rest.lstrip() if sep else ""
        if not out.startswith("{"):
            break
    return out


# A tool call written INTO the reply. The reply is plain text and runs nothing, so the operator saw
# "```tool\nread_file: proj/calc.py\n```" or "<tool_use>{...}</tool_use>" as if it were an action (live, Qwen4).
_FAKE_TOOL_CALL_RE = re.compile(
    r"```[ \t]*(?:tool|tool_code|tool_call|tool_use)[ \t]*\n.*?```[ \t]*\n?"
    r"|<(tool_use|tool_call|function_call)\b[^>]*>.*?</\1\s*>[ \t]*\n?",
    re.IGNORECASE | re.DOTALL,
)


def _strip_fake_tool_calls(t: str) -> str:
    if not t or ("```" not in t and "<" not in t):
        return t
    out = _FAKE_TOOL_CALL_RE.sub("", t)
    return re.sub(r"\n{3,}", "\n\n", out).strip() if out != t else t


def _strip_reasoning_traces(t: str) -> str:
    """Remove reasoning/CoT-model thinking wrappers (Qwen-QwQ, DeepSeek-R1, gpt-oss-harmony) — the
    model's PRIVATE chain-of-thought, never meant for the user. Handles paired
    <think>/<thinking>/<reasoning>/<scratchpad>/<reflection> blocks, the OpenAI-harmony
    <|channel|>analysis…<|end|> segment + leftover control tokens, and a DANGLING unclosed leading
    <think>… (stream cut at max_tokens before the close tag). Also drops an echoed decision line."""
    t = _strip_leading_decision_echo(t)
    t = _strip_fake_tool_calls(t)
    if not t or "<" not in t:
        return t
    t = _REASONING_BLOCK_RE.sub("", t)
    # OpenAI-harmony: drop the analysis channel entirely; unwrap the final message content.
    t = re.sub(r"<\|channel\|>\s*analysis.*?<\|(?:end|return)\|>", "", t, flags=re.IGNORECASE | re.DOTALL)
    t = re.sub(r"<\|start\|>\s*assistant\s*<\|channel\|>\s*final\s*<\|message\|>", "", t, flags=re.IGNORECASE)
    t = re.sub(r"<\|(?:im_start|im_end|start|end|return|message|channel|assistant|user|system|eot_id|eom_id|end_of_text|endoftext)\|>", "", t, flags=re.IGNORECASE)
    # SentencePiece EOS/BOS rendered as LITERAL text ("</s>"/"<s>", Mistral/Llama-2 family) when the
    # native tokenizer fails to consume the stop token — trailing "42.</s>" / "42.<|eot_id|>" residue.
    t = re.sub(r"</?s>", "", t)
    # A dangling unclosed <think …> (max_tokens cut before the close) — everything after is trace.
    t = re.sub(r"<(?:think|thinking|reasoning|scratchpad|reflection)\b[^>]*>.*\Z", "", t, flags=re.IGNORECASE | re.DOTALL)
    return t.strip()


# System-prompt / stage-direction BLEED. A weak local model regurgitates the tail of its own system
# head — the "## Output discipline" block ("Reply with ONLY your message…", "This is a written TEXT
# chat…", "private stage direction…", "Match length to the message…"), the per-aspect anchor ("Reply
# as her only", "Do not output labels or repeat instructions"), or the injected "### REFERENCE"
# capability list — AFTER its real answer (measured ~33% of /v1 and ~66% of /agent trivial turns).
# These phrases are verbatim system-prompt text that never occurs in a genuine reply, and the answer
# ALWAYS precedes the bleed, so the fix is a truncate-from-earliest-anchor-to-end (the same shape the
# REFUSED / 'Current goal:' cuts already use). Run BEFORE fence-masking so a bleed the model wrapped in
# a ```plaintext fence is still removed. REFERENCE is matched case-SENSITIVE via (?-i:) — an all-caps
# '### REFERENCE' is unambiguous scaffold, while a legit title-case '## References' section survives.
# Keep these anchors in sync with services/prompts/system_head_builder.py (Output-discipline block +
# per-aspect 'Reply as … only' anchor).
# Anchors are DISTINCTIVE verbatim system-prompt phrases (full block openers, not short fragments).
# Redesign rationale (red-team 2026-08-05): the two failure modes of this stripper — MISSING blocks
# (a leak slips through) and OVER-TRUNCATION (a legit reply matching a short anchor is cut to nothing)
# — are the SAME root cause: anchors that were too short. The fix is longer, more specific anchors:
# distinctive enough that they never occur in genuine prose, complete enough to cover every core
# block. Each anchor below is chosen so a legit reply cannot plausibly contain it:
#   • "Match length to the message:" keeps the COLON (system text) so "…match length to the message,
#     mirror…" (legit) survives; the recital "Match length to the message: a short…" is cut.
#   • the length directive requires the "concise. <verb>" shape so "Response length: concise is the
#     terse mode" (legit explainer) survives; "Response length: concise. terse." (leak) is cut.
#   • the aspect recital requires the "You are Echo —" DASH form (system template) so creative writing
#     "You are Nyx, daughter of Chaos" (comma) survives; the persona recital is cut.
# Sources: system_head_builder.py (output-discipline), prompt_builder.py (core blocks), aspect_behavior.py
# (length), familiarity.py (familiarity line). Keep in sync with those.
_SYSTEM_PROMPT_BLEED_RE = re.compile(
    # ── output-discipline block (system_head_builder) ──
    r"Reply with ONLY your message to the user"
    r"|This is a written TEXT chat"
    r"|never mention audio, voice"
    r"|No theatrical or roleplay opening"
    r"|(?:persona and style notes are )?private stage direction"
    r"|Match length to the message:"                        # colon = system text (not legit prose)
    r"|Do not output labels or repeat instructions"
    # ── core instruction blocks (prompt_builder.build_core_sys_parts) — the red-team-found gap ──
    r"|You are Layla\. Use the identity and rules below"
    r"|Content policy: Do not censor"                        # the sensitive NSFW/anti-refusal block
    r"|Operator protection policy: You exist to serve"
    r"|Integrity and stance: Be kind and clear"
    r"|Operational discipline \(anti[–—-]AI drift\)"
    r"|Multi-agent discipline \(single pass\)"
    r"|Reasoning style: Think through problems step by step"
    # ── aspect-behavior length directive (tightened: needs the "concise. <verb>" directive shape) ──
    r"|Response length:\s*(?:concise|balanced|thorough)\.\s*(?:Lead with|Cover|Explain|Be terse|terse\b)"
    r"|Be terse: no preamble"
    # ── familiarity context line (familiarity.py) — private 2nd-person note to Layla ──
    r"|You have \d+ of \d+ of this operator"
    r"|stated preferences on file"
    r"|how well you know them, not what you can do"
    # ── per-aspect "Reply as … only" anchor ──
    r"|Reply as (?:her|him|them|only|ASPECT_NAMES|Layla)\b[^.\n]*\bonly\b"
    # ── aspect persona recital: tightened to the "You are Echo —" DASH template so creative writing
    #    that says "You are Nyx, daughter of Chaos" (comma) is NOT truncated ──
    r"|You are (?:ASPECT_NAMES)\s*[–—-]"
    r"|#{1,4}[ \t]*(?-i:REFERENCE)\b"
    # ── situational hardware directive (hardware_detect.hardware_hint) — a weak model parrots the
    #    injected "[Hardware: … | tier: potato] Running on constrained hardware…" tail verbatim.
    #    Anchored on the bracket + the tier: signature so ordinary prose that says "[Hardware:" alone
    #    is never cut; the stripper then removes it and the trailing note through end of reply. ──
    r"|\[Hardware:[^\]\n]{0,160}\btier:\s*\w+\]"
    r"|(?:^|\n)?[ \t]*\[(?:END|End of message|Question)\]",
    re.IGNORECASE,
)


def _strip_system_prompt_bleed(t: str) -> str:
    """Cut a regurgitated system-prompt tail (see ``_SYSTEM_PROMPT_BLEED_RE``) from the earliest
    anchor to the end, preserving the real answer that precedes it."""
    if not t:
        return t
    m = _with_aspect_names(_SYSTEM_PROMPT_BLEED_RE, _aspect_names_alt()).search(t)
    if m:
        return t[: m.start()].rstrip(" \t\n-–—*`#>").rstrip()
    return t


def strip_junk_from_reply(text: str, aspect_names: tuple[str, ...] = (), active_names: set[str] | None = None) -> str:
    """Remove repeated 'assistant: I replied.' and other junk from a reply before saving/displaying.

    ``aspect_names`` = extra (e.g. custom-aspect) display names to also strip as a leading speaker
    label, beyond the built-in aspects. ``active_names`` (lower-cased) gates the BARE 'Name:' strip to
    the active aspect (+ Layla + customs) so a definitional 'Echo: …' for a NON-active aspect survives —
    see _strip_leading_speaker_label. None (default) = strip bare defensively for all names."""
    if not text or not text.strip():
        return (text or "").strip()
    t = _strip_reasoning_traces(text.strip())
    if not t:
        return ""
    # Cut a regurgitated system-prompt / stage-direction tail (Output-discipline block, per-aspect
    # 'Reply as … only', '### REFERENCE' capability list) BEFORE fence-masking, so a bleed the model
    # wrapped in a ```fence is still removed. The answer always precedes the bleed.
    t = _strip_system_prompt_bleed(t)
    if not t:
        return ""
    # Protect fenced code blocks from the prose scrubbers below: unguarded, the ALLCAPS-bracket
    # replace mangles legit code like `fmt = "[ERROR: %(msg)s]"`, and the `## SECTION` / `[TOOL:`
    # truncations blank the whole reply (and the artifact panel) when those tokens sit inside a
    # ```md / ```bash block. Mask each COMPLETE ```…``` block with a null-delimited sentinel, scrub
    # the prose, then restore before the fence-aware collapse functions run.
    _masked_fences: list[str] = []

    def _mask_fence(_m: "re.Match") -> str:
        _blk = _m.group(0)
        # Only protect fences with SUBSTANTIVE content. A degenerate/empty fence ("```\n\n\ns\n```"
        # a looping model emits) must stay UNmasked so the degenerate-tail scrubbers can remove it.
        _interior = _blk[_blk.find("\n") + 1 : _blk.rfind("```")]
        if len(re.sub(r"\s", "", _interior)) < 3:
            return _blk
        _masked_fences.append(_blk)
        return "\x00F" + str(len(_masked_fences) - 1) + "F\x00"

    t = _FENCE_BLOCK_RE.sub(_mask_fence, t)
    for _ in range(50):
        prev = t
        t = re.sub(r"^\s*assistant\s*:\s*I\s+replied\.\s*", "", t, count=1, flags=re.IGNORECASE).strip()
        if t == prev:
            break
    # Echo memory-artifact marker is a TRUNCATION point, not an inline tag: cut from a bracketed /
    # line-start "[ECHO: …]" / "[Echo (patterns/preferences): …]" / "\nECHO:" onward. This MUST run
    # before the bracket strips below — the per-aspect strip (…ECHO…) and ALLCAPS catch-all would
    # otherwise remove just the bracket and strand the trailing leak fragment ("[ECHO: note] leaked"
    # must become "" not "leaked"). Mid-line lowercase "echo:" (shell) is untouched (not line-anchored).
    _echo_cut = None
    # NOTE the bare (unbracketed) marker is matched case-SENSITIVE via (?-i:ECHO): the internal marker
    # is always ALL-CAPS "ECHO:", whereas the *Echo aspect* speaks as "Echo: …" — matching that
    # case-insensitively wiped every Echo-aspect reply that opened with its own name to "". The bracketed
    # form stays case-insensitive (the bracket is the unambiguous internal-marker signal).
    for _ep in (
        r"(?:^|\s|\[)Echo\s*\(patterns/preferences\)\s*:",
        r"(?:^|\n)\s*\[ECHO\s*:",
        r"(?:^|\n)\s*(?-i:ECHO)\s*:",
    ):
        _m = re.search(_ep, t, re.IGNORECASE)
        if _m and (_echo_cut is None or _m.start() < _echo_cut):
            _echo_cut = _m.start()
    if _echo_cut is not None:
        t = t[:_echo_cut].strip()
    # Strip control markers that leak anywhere in the reply.
    t = re.sub(r"\s*\[EARNED_TITLE[^\]]*\]\s*", " ", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"\s*\[REFUSED[^\]]*\]\s*", " ", t, flags=re.IGNORECASE).strip()
    # Unbracketed 'REFUSED: reason' — a small model appends a fake refusal tail AFTER an actual
    # answer ("int x = 0;\nREFUSED: too broad"). It's leaked control scaffolding, not prose, so cut
    # from a line-anchored REFUSED: to the end. Case-SENSITIVE (the marker is always upper-case) so
    # legit prose like "the request was refused: here's why" is untouched. The leading char class
    # tolerates MARKDOWN DECORATION the model wraps it in — "## REFUSED:" (heading), "**REFUSED:**"
    # (bold), "> REFUSED:" (quote) — which a bare line-start anchor missed, letting the block render
    # as a big header (the "please? :D" -> spurious 'REFUSED: Manipulation and Coercion' report).
    t = re.sub(
        r"(?:^|\n)[ \t>]*[#*_`~\-]{0,6}[ \t]*REFUSED[ \t*_`]*:.*\Z",
        "", t, flags=re.DOTALL,
    ).strip()
    # Catch-all for the rest of the internal scaffolding vocabulary a small model echoes
    # (INQUIRY, MERGE, THINK, PLAN, STEP, ANSWER, CONCLUSION, ASPECT, …) so no bracketed
    # control tag survives into the visible reply.
    t = re.sub(
        r"\s*\[(?:INQUIRY|MERGE|THINK|PLAN|STEP|ANSWER|CONCLUSION|ASPECT|NOTE|SYSTEM|CONTEXT)\b[^\]]*\]\s*",
        " ", t, flags=re.IGNORECASE,
    ).strip()
    # '[Active aspect: NAME]' is a self-contained control marker: remove just the bracket
    # (like EARNED_TITLE) so a *leading* leak keeps the real answer that follows it, rather
    # than truncating-to-end and dropping the whole reply.
    t = re.sub(r"\s*\[Active aspect[^\]]*\]\s*", " ", t, flags=re.IGNORECASE).strip()
    # Per-aspect deliberation scaffold like '[⚔ MORRIGAN]' / '[✦ NYX]' — strip the bracket so a
    # stray debate line can never render as part of a reply (defense-in-depth; deliberation is
    # Deliberation scaffold '[⚔ MORRIGAN]' / '[✦ NYX]' — a bracket CONTAINING A SIGIL. Unambiguous
    # (a sigil never appears in prose), so strip it anywhere. The trailing ':?' consumes a colon that
    # sits OUTSIDE the bracket. NOT followed by '(' so a markdown link is never touched.
    _sigcls = "[" + _aspect_sigils() + "]"
    t = re.sub(r"\s*\[[^\]]*" + _sigcls + r"[^\]]*\](?!\()\s*:?\s*", " ", t).strip()
    # A LEADING bracketed self-label '[Morrigan]:' / '[Layla]:' / '[Assistant]:' — ANCHORED at the reply
    # start, the bracket content is JUST a persona/role name (optionally sigil-wrapped), terminated by a
    # colon or whitespace. Anchoring + name-ONLY content + the '](?!\(' guard mean a markdown link
    # "[echo cancellation](url)" and a mid-prose "[echo] technique" are NEVER matched — the old
    # unanchored, name-as-substring regex destroyed those (link text stripped, raw URL stranded).
    t = re.sub(
        r"^\[[ \t]*(?:" + _sigcls + r"[ \t]*)?(?:LAYLA|ASSISTANT|" + _aspect_names_alt() + r")[ \t]*(?:" + _sigcls + r")?[ \t]*\](?!\()\s*:?\s*",
        " ", t, flags=re.IGNORECASE,
    ).strip()
    # MID-PROSE sigil-less aspect label with the colon OUTSIDE the bracket: "[Nyx]: …" / "[Nyx's
    # critique]: …". The debate (council/tribunal) synthesis prompt seeds this exact transcript format,
    # and a weak synthesis model can echo it inside its unified answer. The leading rule above is
    # ^-anchored and the sigil-bracket rule needs a sigil, so a mid-answer "[Nyx]:" slipped through.
    # The REQUIRED "]:" (colon immediately after the bracket) is what keeps a markdown link
    # "[echo cancellation](url)" and a bare "[echo] technique" (no colon) safe.
    t = re.sub(
        r"\[[ \t]*(?:" + _aspect_names_alt() + r")(?:['’]s[ \t]+critique)?[ \t]*\][ \t]*:[ \t]*",
        " ", t, flags=re.IGNORECASE,
    ).strip()
    # Generic control-marker catch-all: small models INVENT bracketed ALL-CAPS scaffold tags
    # ([AFFIRMATIVE: …], [OBSERVATION: …]) we can't enumerate. Strip any "[ALLCAPS: …]" token
    # — the colon form is the scaffold shape. Case-SENSITIVE and colon-REQUIRED so code stays
    # intact (dict[KEY], arr[IDX], a bare "[ERROR]" log line, and "[1]" citations are all safe).
    # EXCLUDE "[TOOL:" — like ECHO, it is a TRUNCATION point (the tool body after it is leaked
    # scaffolding), handled by the dedicated "[TOOL" cut below; stripping just the bracket here left
    # the whole tool body ("[TOOL: web_search]\nquery…RAW RESULTS…") in the reply.
    t = re.sub(r"\s*\[(?!TOOL\b)[A-Z][A-Z0-9_]{2,}\s*:[^\]]*\]\s*", " ", t).strip()
    # A LEADING invented bracketed scaffold tag with NO colon that the colon-gated catch-all above
    # misses — "[FINAL ANSWER] …", "[Thinking] …", "[Reasoning] …". Strip ONLY at the very START of the
    # reply, only a Title/ALL-CAPS bracket (first char upper, no leading digit) whose WHOLE content is
    # the tag, and only when real prose follows — so a mid-prose "[1]" citation, a lowercase "[note]",
    # and code "arr[IDX]" are all untouched.
    t = re.sub(r"^\[(?!\d)[A-Z][A-Za-z0-9 ]{2,20}\]\s+(?=\S)", "", t).strip()
    # Trailing self-name restart: after a finished sentence the model sometimes appends its own
    # name (and echoes the user) as a fake new turn — "…journey begin. Layla. Hello." Strip a
    # dangling "<Name>." (+ optional echoed greeting) that follows sentence-ending punctuation.
    t = re.sub(
        r"(?<=[.!?])\s+(?:Layla|" + _aspect_names_alt() + r")\s*[.:]?\s*"
        r"(?:hi|hey|hello|sup|yo)?\s*[.!?]?\s*$",
        "", t, flags=re.IGNORECASE,
    ).strip()
    t = re.sub(r"\s*\[merg[^\]]*\]?\s*$", "", t, flags=re.IGNORECASE).strip()
    # A lone, dangling '[' at the very end (the stream ended mid-marker, or the model emitted a
    # stray open bracket). stream_safe_prefix holds it mid-stream but it survives into the final
    # text. Strip a trailing '[' with nothing but whitespace after it (keeps real "arr[0]" etc.).
    t = re.sub(r"\s*\[\s*$", "", t).strip()
    # Truncated trailing control marker: an open bracket + marker-ish text with NO closing ']'
    # because the stream hit max_tokens mid-marker, e.g. "…\n[Active aspect" or "…[EARNED_TITLE".
    t = re.sub(
        r"\[\s*(?:Active aspect|EARNED_TITLE|TOOL|REFUSED|INQUIRY|MERGE|SYSTEM|CONTEXT|ASPECT|NOTE|STEP|PLAN|THINK)[^\]]*$",
        "", t, flags=re.IGNORECASE,
    ).strip()
    # Empty / label-only code fence the model left dangling (```plaintext\n\n``` or a lone ```lang).
    t = re.sub(r"```[a-zA-Z]*\s*```", "", t).strip()
    # A dangling OPENING fence at the very end: require a language tag (```python) so a legitimate
    # BARE closing ``` of a real code block is preserved — matching ```\s*$ would eat it.
    t = re.sub(r"```[a-zA-Z]+\s*$", "", t).strip()
    # Immediate duplicated 2-4 word phrase ("To Layla To Layla" → "To Layla") — a small-model echo.
    for _ in range(3):
        _prev = t
        t = re.sub(r"\b(\w[\w']*(?:\s+\w[\w']*){1,3})\s+\1\b", r"\1", t).strip()
        if t == _prev:
            break
    # Cut from a leaked internal '[TOOL: …]' framing marker onward (and a trailing rule
    # left before it), e.g. "…the country.\n---\n[TOOL: markdown]\n# Research …".
    _tool = re.search(r"\[TOOL\b", t, re.IGNORECASE)
    if _tool:
        t = t[:_tool.start()].strip()
    t = re.sub(r"(?:\s*-{3,}\s*)+$", "", t).strip()
    # Cut everything from a leaked internal scaffold 'Objective:' echo onward. Case-SENSITIVE + LINE-
    # ANCHORED (the internal marker is always a line-start capital "Objective: {goal}", like the sibling
    # "Current goal:"/"Last user message:" markers below): an IGNORECASE + whitespace-anchored version
    # matched the ordinary word "objective:" mid-prose and silently truncated legitimate replies (an OKR,
    # a project charter, "My objective: to help.") at that word.
    _obj = re.search(r"(?:^|\n)[ \t]*Objective\s*:", t)
    if _obj and _obj.start() > 0 and re.search(
        # A LONE "Objective:" is a legit OKR / project charter — only treat it as a leaked scaffold echo
        # when an UNAMBIGUOUS sibling scaffold marker ALSO appears (the model is echoing the prompt
        # scaffold, not writing an objective). This runs before the sibling cuts below, so the whole
        # scaffold block is removed at the earliest "Objective:" rather than leaving "Objective: <goal>".
        r"(?:^|\n)[ \t]*(?:Current goal|Last user message|Repo snapshot|Repo structure)\s*:"
        r"|#{1,3}[ \t]*(?:SYSTEM|TASK|CONTEXT|SCRATCHPAD|REPO|INSTRUCTIONS)\b", t,
    ):
        t = t[:_obj.start()].strip()
    # Drop a *degenerate* tail: trailing lines that are only code-fences, lone single
    # characters, or blank — the shape a looping model emits after its real answer.
    # Conservative: only remove the run when it clearly loops (>=2 bare fences, or a lone
    # single char) so a legitimate single closing ``` of a real code block is preserved.
    _lines = t.split("\n")
    _tail_len = 0
    _fences = _lonechars = 0
    for _ln in reversed(_lines):
        if re.fullmatch(r"\s*(?:`{2,}|[A-Za-z]?)\s*", _ln or ""):
            _tail_len += 1
            if re.fullmatch(r"\s*`{2,}\s*", _ln or ""):
                _fences += 1
            elif re.fullmatch(r"\s*[A-Za-z]\s*", _ln or ""):
                _lonechars += 1
        else:
            break
    if _tail_len and (_fences >= 2 or _lonechars >= 1):
        t = "\n".join(_lines[: len(_lines) - _tail_len]).strip()
    # A dangling fence left INLINE at the end of a content line ("…olleh\". ```") is junk;
    # a fence on its own line (a real code block's close) is preceded by a newline, so the
    # `\S` lookbehind spares it.
    t = re.sub(r"(?<=\S)[ \t]*`{3,}[ \t]*$", "", t).strip()
    # Leading speaker/persona label — "Morrigan:", "⚔ Morrigan:", "**Morrigan:**", "## Morrigan",
    # "Layla ⚔ Morrigan:", a bare sigil — the "two tags, one broken" leak. Name-gated so a real
    # heading ("## Overview") is untouched. Runs BEFORE the section-header truncation below, so a
    # leading "## Morrigan" is DE-LABELED (the answer after it is kept) rather than truncated away.
    # LOOP: the model can STACK labels ("Layla\nMorrigan\nAnswer" / "assistant: Morrigan: Answer") —
    # a single pass strips only the first, leaking the second. Also strip a leading "assistant:"/
    # "Assistant" role label. Iterate until stable (bounded).
    _names = tuple(aspect_names)
    for _ in range(5):
        _prev = t
        t = _strip_leading_speaker_label(t, _names, active_names).strip()
        # A leading "assistant:" / "Assistant\n" role label (colon- or newline-terminated so prose
        # like "Assistant chefs prepare…" is untouched).
        t = re.sub(r"^\s*(?:assistant|bot|ai)[ \t]*(?::[ \t]*|\n+)", "", t, flags=re.IGNORECASE).strip()
        if t == _prev:
            break
    t = re.sub(r"\[System:\s*Your last response[^\]]*\]\s*", "", t, flags=re.IGNORECASE | re.DOTALL).strip()
    # Recited persona STYLE CARD: on an identity turn a small model sometimes opens by reciting the
    # card scaffold ("Traits: blunt, fast. Archetype: the blade. Tropes: … <real answer>") before its
    # answer. These plain "Label:" lines are in no other strip vocabulary. Gate on 2+ card labels (a
    # clear recitation signal, so a single legit "Traits: …" answer is untouched), then remove the
    # LEADING run — both newline-separated card lines and an inline "Label: clause." sequence.
    _card = r"(?:Traits|Speech patterns?|Tropes?|Archetype|Do not)"
    if len(re.findall(r"(?:^|\n|\.[ \t])[ \t]*" + _card + r"[ \t]*:", t[:400], re.IGNORECASE)) >= 2:
        t = re.sub(r"^(?:[ \t]*" + _card + r"[ \t]*:[^\n]*\n+)+", "", t, flags=re.IGNORECASE).strip()
        for _ in range(6):
            _cm = re.match(r"^[ \t]*" + _card + r"[ \t]*:[^.\n]*[.;][ \t]*", t, re.IGNORECASE)
            if not _cm:
                break
            t = t[_cm.end():].strip()
    # A SINGLE leading recitation of the most card-SPECIFIC labels ("Archetype:", "Speech patterns:")
    # slips below the 2+ gate. These are almost never a natural reply opener (unlike generic "Traits:"),
    # so strip one leading occurrence + its clause — but never nuke the whole reply.
    for _ in range(2):
        _sm = re.match(r"^[ \t]*(?:Speech patterns?|Archetype|Tropes?)[ \t]*:[^.\n]*(?:[.;]|\n|$)[ \t]*", t, re.IGNORECASE)
        if not _sm:
            break
        _srest = t[_sm.end():].strip()
        if not _srest:
            break
        t = _srest
    # A prompt-section header (## SYSTEM / ## TASK / …) can leak MID-LINE when the small model
    # echoes the scaffold after its answer ("… here?  ## SYSTEM\n\n<repeats the prompt>"). The
    # line-anchored markers below only catch it at a line start, so truncate at the uppercase
    # section name anywhere. Case-SENSITIVE on purpose: a natural '## Context' heading in prose
    # is title-case, so an ALL-CAPS '## CONTEXT' is unambiguously leaked scaffolding.
    _mecho = re.search(r"#{1,3}[ \t]*(?:SYSTEM|TASK|CONTEXT|SCRATCHPAD|REPO|OBJECTIVE|INSTRUCTIONS)\b", t)
    if _mecho:
        t = t[: _mecho.start()].strip()
    # Echoed TITLE-CASE scaffold section headers the prompt builder injects into the reply model's system
    # head — memory blocks ('## Durable facts about the user …', which carries stored PII, and '##
    # Relationship codex (operator notes)') and '## Output discipline'. A weak model restates the block
    # before its answer; the case-SENSITIVE _mecho cut above only catches ALL-CAPS scaffold, so these
    # slipped through and leaked PII/operator notes into the bubble (and the persisted + re-fed history).
    # PHRASE-SPECIFIC (never a generic '## Heading' cut, which nuked a legit '## Overview' answer): remove
    # the header line + its scaffold body up to the blank line that separates it from the real answer.
    t = re.sub(
        r"(?:^|\n)[ \t]*#{0,3}[ \t]*"
        r"(?:Durable facts about the user|Relationship codex(?:[ \t]*\(operator notes\))?|Output discipline)"
        r"\b[^\n]*(?:\n[^\n]+)*\n*",
        "\n", t, flags=re.IGNORECASE,
    ).strip()
    # NOTE: a bare "(?:^|\n)\s*##" used to live in this tuple and truncated the reply at the FIRST
    # markdown heading — so ANY legitimate answer opening with "## Overview" / "## Steps" was cut to
    # EMPTY and replaced by the "Sorry — I couldn't generate a response" fallback. Removed. A second
    # regression followed: an IGNORECASE "#{1,3}\s*(SYSTEM|TASK|CONTEXT|OBJECTIVE|INSTRUCTIONS)\b" here
    # matched TITLE-CASE headings ("## Instructions", "## Context") and silently deleted the body of any
    # structured how-to reply. Removed too — the case-SENSITIVE _mecho cut above already truncates the
    # real ALL-CAPS scaffold leak ("## SYSTEM"/"## TASK"/…) anywhere in the text, so nothing is lost.
    # The remaining markers are unambiguous scaffold phrases; ECHO is matched case-sensitively via (?-i:).
    for _marker in (r"(?:^|\n)\s*Current goal\s*:", r"(?:^|\n)\s*Last user message\s*:", r"(?:^|\n)\s*Repo snapshot\s*:", r"(?:^|\n)\s*Repo structure\s*:", r"(?:^|\s|\[)Echo\s*\(patterns/preferences\)\s*:", r"(?:^|\n)\s*\[ECHO\s*:", r"(?:^|\n)\s*(?-i:ECHO)\s*:"):
        m = re.search(_marker, t, re.IGNORECASE)
        if m:
            t = t[:m.start()].strip()
    # Restore the protected fenced code blocks (verbatim) before the fence-aware collapse functions.
    if _masked_fences:
        for _i, _blk in enumerate(_masked_fences):
            t = t.replace("\x00F" + str(_i) + "F\x00", _blk)
    t = _collapse_repetition(t)
    t = _collapse_duplicate_blocks(t)  # fence-safe: cut a reprinted trailing code block
    # Balance an UNCLOSED code fence left by a max_tokens truncation: the model started a
    # ```lang block with code after it but the budget cut off before the closing ```. The
    # dangling-opener strips above only handle a fence with NOTHING after it (```python\n$);
    # a fence WITH truncated content leaves an odd ``` count, which renders every following
    # surface (raw store, voice plain-text, any non-marked reader) as an open block. Close it.
    if t.count("```") % 2 == 1:
        t = t.rstrip() + "\n```"
    if is_junk_reply(t):
        return ""
    return t


def clean_response_text(text: str, aspect_names: tuple[str, ...] = ()) -> str:
    """Strip echoed system head, instruction-like lines, and junk from model output."""
    if not text:
        return ""
    text = _strip_reasoning_traces(text)
    if not text:
        return ""
    if text[0].lower() == "n" and len(text) > 4 and text[1:].strip().lower().startswith("you are layla"):
        text = text[1:].strip()
    paragraphs = text.split("\n\n")
    while paragraphs and paragraphs[0].strip():
        first = paragraphs[0].strip().lower()
        if first.startswith("you are layla") and ("use the identity" in first or "rules below" in first):
            paragraphs.pop(0)
        else:
            break
    text = "\n\n".join(paragraphs).strip()
    _echo_pat = re.compile(
        r"\s*\[[\w\s]+\]\s*\(You are[\s\S]*?(?=\)\.\s|\s*\[[\w\s]+\]\s*\(You are|\s*assistant\s*:|\n\n|\Z)",
        re.IGNORECASE | re.DOTALL,
    )
    for _ in range(20):
        prev = text
        text = _echo_pat.sub("", text, count=1).strip()
        if text == prev:
            break
    if re.match(r"^\s*(?:assistant|bot|ai)\s*:\s*", text, re.IGNORECASE):
        text = re.sub(r"^\s*(?:assistant|bot|ai)\s*:\s*", "", text, count=1, flags=re.IGNORECASE).strip()
    for _ in range(50):
        prev = text
        text = re.sub(r"^\s*assistant\s*:\s*I\s+replied\.\s*", "", text, count=1, flags=re.IGNORECASE).strip()
        if text == prev:
            break
    if is_junk_reply(text):
        text = ""
    lines = text.split("\n")
    while lines:
        first = lines[0].strip()
        if re.match(r"^\[[\w\s]+\]\s*\(?", first) or first.startswith("[ACTIVE ASPECT:"):
            lines.pop(0)
            continue
        if first.startswith("You are ") and ("aspect" in first.lower() or " the " in first[:80]):
            lines.pop(0)
            continue
        if first.lower() in ("assistant:", "assistant", "i replied."):
            lines.pop(0)
            continue
        if is_junk_reply(first):
            lines.pop(0)
            continue
        break
    text = "\n".join(lines).strip()
    # De-label a leading persona/speaker tag on the reasoning_handler path too (parity with
    # strip_junk_from_reply) — this path had NO leading-name strip at all, so "Layla:"/"⚔ Morrigan:"
    # leaked straight through the deliberation/reasoning replies.
    text = _strip_leading_speaker_label(text, tuple(aspect_names)).strip()
    if not text or text.lower().strip() == "assistant:" or is_junk_reply(text):
        text = ""
    return text


def active_name_set(aspect) -> set:
    """Lower-cased names whose BARE 'Name:' leading label is a SELF-label (not a definition subject):
    always 'layla', plus the active aspect (id/display-name string OR a result dict), plus every custom
    aspect name. An EMPTY/absent aspect falls back to STRIP-ALL (every built-in name) — matching the
    live-stream (active_names=None) behavior. Shared source of truth for the self-label gate so a bare
    'Echo: <definition>' for a NON-active aspect is preserved on every finalization path."""
    s = {"layla"}
    try:
        if isinstance(aspect, dict):
            n = str(aspect.get("aspect_name") or aspect.get("aspect") or "").strip()
        else:
            n = str(aspect or "").strip()
        if n:
            s.add(n.lower())
        else:
            s.update(x.lower() for x in _aspect_names_base())
        s.update(c.lower() for c in _known_custom_aspect_names())
    except Exception:
        pass
    return s


def clean_reply_text(raw: str, aspect_names: tuple[str, ...] = (), status: str = "finished",
                     apply_safety: bool = True, active_aspect=None) -> str:
    """The full reply-FINALIZATION floor, for reply paths OUTSIDE the interactive /agent router — async
    background/subprocess tasks, resume, execute_plan — which extract steps[-1]['result'] themselves and
    previously persisted/served it RAW. Mirrors the router: strip_junk_from_reply → truncate_at_next_user_turn
    → polish_output (on finished) → content_guard.check_output. Never raises.

    active_aspect (the run's aspect id/name, or its result dict) threads the active-aspect gate so a bare
    NON-active 'Echo: <definition>' is preserved here too; None keeps the legacy strip-all behavior."""
    try:
        _an = active_name_set(active_aspect) if active_aspect is not None else None
        t = truncate_at_next_user_turn(strip_junk_from_reply(raw or "", tuple(aspect_names), active_names=_an))
    except Exception:
        t = (raw or "").strip()
    # A RAW tool-result dict is not an answer — suppress it so the caller's standby fires. is_junk_reply
    # (inside strip_junk) only catches a bare all-tool-key "{…}"; looks_like_raw_tool_dict also unwraps a
    # ```json fence, a [ {…} ] list, and a mixed prose+tool-key dict ({"ok":true,"summary":…}).
    if t and looks_like_raw_tool_dict(t):
        t = ""
    try:
        import runtime_safety
        cfg = runtime_safety.load_config()
        if status == "finished" and t:
            from services.infrastructure.output_polish import polish_output
            t = polish_output(t, cfg)
        if apply_safety and t:
            from services.safety.content_guard import blocked_response, check_output
            try:
                _o = check_output(t, cfg)
                if _o.blocked:
                    t = blocked_response(_o)
            except Exception:
                # FAIL CLOSED — this finalizer feeds background / subprocess / resume / execute_plan
                # replies; if the safety floor errors, withhold rather than return unchecked text
                # (parity with the /agent router). Narrow to the safety check so a polish error alone
                # does not withhold a fine reply.
                logging.getLogger("layla").warning(
                    "content_guard: clean_reply_text safety floor errored — withholding (fail closed)")
                t = "I can't share that response — a safety check could not complete. Please try again."
    except Exception:
        pass
    return t


def iter_with_response_pacing(tokens, pacing_ms: int):
    """Minimum delay between successive streamed chunks (final reply path only). Caps at 10s per gap."""
    try:
        ms = int(pacing_ms or 0)
    except (TypeError, ValueError):
        ms = 0
    if ms <= 0:
        yield from tokens
        return
    delay = max(0.0, min(10.0, ms / 1000.0))
    first = True
    for t in tokens:
        if not first:
            time.sleep(delay)
        first = False
        yield t
