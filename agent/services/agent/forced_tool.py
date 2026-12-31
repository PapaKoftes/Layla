"""Forced first tool for an explicit file-creation request (like an API's ``tool_choice``).

MEASURED on jinx-20b (GPU, real production decision prompts, real GBNF grammar, 3 samples per cell): for
"Create a file named notes_a.txt containing banana" the model chose ``think``/``reason`` in every sample
under every prompt variant tried — reworded aspect biases, a write_file few-shot, both. Yet when it DID pick
write_file (unconstrained fallback) it filled ``{"path": "probe_write.txt", "content": "banana"}`` exactly.
Selection is the failure, argument-filling is fine, so the operator's explicit instruction selects the tool
and the model fills the arguments. Nothing is bypassed: write_file still goes through allow_write + the
approval gate.

Deliberately narrow — it fires only when ALL hold:
  * writes are allowed for this request and write_file is offered;
  * this is the first decision (nothing but the pre-read probe has run) and nothing was written yet;
  * the message is an instruction, not a question ("how do I create a file in Python?" never fires);
  * it uses a create/write/save-style verb and names exactly one concrete filename;
  * it does not also ask to read / summarize / convert something first (that must run before the write).
"""
from __future__ import annotations

import re

_WRITE_VERBS = re.compile(r"\b(create|write|make|save|put|store|generate)\b", re.IGNORECASE)
_READ_FIRST = re.compile(
    r"\b(read|summari[sz]e|summary of|based on|from the|copy|convert|translate|analy[sz]e|look at|open|"
    r"extract|rewrite|refactor|fix|edit|update|modify|append)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(r"^\s*(how|what|why|when|where|which|who|explain|should|is|are|does|do|did|can i)\b", re.IGNORECASE)
_POLITE_REQUEST = re.compile(r"^\s*(can|could|would|will) you\b", re.IGNORECASE)
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_FILENAME = re.compile(r"(?<![\w.])[\w\-]+(?:[/\\][\w\-]+)*\.[A-Za-z][A-Za-z0-9]{0,5}\b")


def _wants_new_file(m: str) -> bool:
    m = _operator_words(m)
    if _QUESTION.match(m) or (m.endswith("?") and not _POLITE_REQUEST.match(m)):
        return False
    if not _WRITE_VERBS.search(m) or _READ_FIRST.search(m):
        return False
    return len(set(_FILENAME.findall(_URL.sub(" ", m)))) == 1


def _operator_words(m: str) -> str:
    """Strip prompt_optimizer's "[Active workspace: ...]" line: ^-anchored checks never matched past it (live:
    "Run the shell command: git --version" was never recognised, so the shell call was never forced)."""
    try:
        from services.prompts.prompt_optimizer import strip_enrichment_prefix

        return strip_enrichment_prefix(m or "").strip()
    except Exception:
        return (m or "").strip()


def _named_existing_file(m: str, workspace_root: str) -> str | None:
    """The single filename the message names, if it exists under the workspace.

    No workspace on the request means the default sandbox — the same folder the file tools resolve paths
    against. The web UI sends none ("WS: (default sandbox)"), and returning None there meant the forced
    read never fired in the UI: live, "What is the secret token in probe_token.txt?" got no read_file and
    an invented token.
    """
    if not workspace_root:
        try:
            from layla.tools.sandbox_core import _get_sandbox

            workspace_root = str(_get_sandbox())
        except Exception:
            return None
    names = set(_FILENAME.findall(_URL.sub(" ", m)))
    if len(names) != 1:
        return None
    from pathlib import Path

    name = next(iter(names)).replace("\\", "/")
    try:
        root = Path(workspace_root).expanduser().resolve()
        p = (root / name).resolve()
        return name if p.is_file() and p.is_relative_to(root) else None
    except (OSError, ValueError):
        return None


# "Run the shell command: git --version", "execute `ls -la`". An explicit command to run, not "run the tests".
_RUN_COMMAND = re.compile(
    r"^\s*(?:please\s+)?(?:run|execute)\b(?=.*(?:`[^`]+`|\bcommand\b\s*:?\s*\S))", re.IGNORECASE | re.DOTALL,
)


_EDIT_VERBS = re.compile(
    r"\b(change|edit|update|modify|replace|fix|set|rename|append|add|remove|delete|insert|correct)\b", re.IGNORECASE,
)


def wants_file_edit(m: str, workspace_root: str = "") -> bool:
    """An instruction to change one named file that exists ("In cfg.txt change the color from blue to green")."""
    w = _operator_words(m)
    if not w or _QUESTION.match(w) or (w.endswith("?") and not _POLITE_REQUEST.match(w)):
        return False
    return bool(_EDIT_VERBS.search(w)) and _named_existing_file(w, workspace_root) is not None


def wants_command_run(m: str) -> bool:
    """An imperative to run one explicit shell command (backticked, or introduced by "command")."""
    return bool(_RUN_COMMAND.match(_operator_words(m)))


def wants_workspace_search(m: str) -> bool:
    """An ask to find something in the workspace (intent_router owns the pattern)."""
    from services.tools.intent_router import _is_workspace_search

    return _is_workspace_search(_operator_words(m))


def forced_first_tool(message: str, *, allow_write: bool, valid_tools, steps, workspace_root: str = "",
                      allow_run: bool = False) -> str | None:
    """``write_file`` for an explicit create-one-named-file request; ``read_file`` when the message names one
    file that EXISTS in the workspace (live: asked "What is the secret token in probe_token.txt?" the model
    listed the folder and invented the token — answering about a named file without reading it); else None."""
    for s in steps or []:
        if (s or {}).get("action") != "pre_read_probe":
            return None  # first decision only
    m = (message or "").strip()
    if not m:
        return None
    tools = valid_tools or ()
    if allow_write and "write_file" in tools and _wants_new_file(m):
        return "write_file"
    # Live: "Run the shell command: git --version" with allow_run -> no tool ran and the reply INVENTED the
    # output ("git version 2.42.0 (Apple Git-142)"). The command still goes through the approval gate.
    if allow_run and "shell" in tools and wants_command_run(m):
        return "shell"
    if "read_file" in tools and _named_existing_file(m, workspace_root):
        return "read_file"
    # Live (Qwen2.5-Coder-7B in-process, 2026-12-31): "Search your saved memory for ..." with the memory_lookup
    # routing hint in the prompt still chose reason in 3 of 3 runs, copying the few-shot "I have enough context
    # to answer", and then told the operator to run search_memories. Read-only: nothing is bypassed.
    from services.tools.intent_router import _is_memory_lookup

    if _is_memory_lookup(_operator_words(m)):
        for t in ("search_memories", "memory_search"):
            if t in tools:
                return t
    # Live (jinx-20b in-process, 2026-12-31): "Which file in the workspace sets max_spindle_rpm? Search the files,
    # don't guess." -> think, think, then "The configuration file is config.json" (it is not; nothing was searched).
    # Read-only; the model still writes the pattern.
    if "grep_code" in tools and wants_workspace_search(m):
        return "grep_code"
    return None
