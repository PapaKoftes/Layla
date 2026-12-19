"""Shared formatting helpers for the agent loop (extracted from agent_loop for testability)."""

from __future__ import annotations

from typing import Any


def format_tool_steps_for_prompt(steps: list, cfg: dict[str, Any] | None = None) -> str:
    """Format tool steps for feeding back into the next iteration or reason prompt."""
    if not steps:
        return ""
    if cfg is None:
        try:
            import runtime_safety

            cfg = runtime_safety.load_config()
        except Exception:
            cfg = {}
    from services.context.context_manager import truncate_tool_output_for_prompt

    max_tok = int(cfg.get("tool_step_context_max_tokens", 500) or 500)
    if cfg.get("context_aggressive_compress_enabled"):
        max_tok = min(max_tok, 320)

    # A4: content fetched from the network can carry injected instructions. Redact known injection
    # phrases and frame these results as reference data (parity with the document-ingest path)
    # before they flow into the next reasoning prompt — the ingest path did this, the live
    # fetch/crawl path did not.
    _NET_ACTIONS = {
        "fetch_url", "fetch_article", "crawl_site", "web_crawl", "crawl_url", "read_url",
        "browser_navigate", "browser_get_text", "web_search", "search_web",
    }
    _guard = bool(cfg.get("doc_injection_guard_enabled", True))

    lines = []
    for s in steps:
        action = s.get("action", "")
        result = s.get("result", {})
        if isinstance(result, dict):
            # "or" chain, not .get(): an empty "" / [] counts as missing. Live (Qwen4), a failed git_log returned
            # {"ok": false, "output": "", "error": ..., "hint": "...repositories inside it: repo"}; the "" won and
            # the model saw "git_log: " with no error and no hint, so it gave up with "let me check repo/".
            summary = result.get("content") or result.get("output") or result.get("matches") or None
            if result.get("ok") is False:
                summary = None
            if summary is None and result.get("entries"):
                # Names (folders end in "/"), within the normal token budget. It was str(entries)[:300] - about six
                # entries - so in a real folder the model never saw most of it (live: it missed repo/.git and said
                # the repository was not one).
                _ents = result["entries"]
                if isinstance(_ents, list):
                    summary = ", ".join(
                        (str(e.get("name")) + ("/" if e.get("type") == "dir" else "")) if isinstance(e, dict) else str(e)
                        for e in _ents)
                else:
                    summary = str(_ents)
            if summary is None and result.get("ok"):
                # Any other successful result shows its data. Before, everything without content/output/matches/
                # entries became the word "ok": live (Qwen4), read_docx's text, read_excel's rows, hash_file's hash
                # never reached the model, which said "I don't see its content", retried into the loop guard, or
                # wrote a fake tool call in its reply.
                import json as _json

                _data = {k: v for k, v in result.items() if k != "ok" and not str(k).startswith("_")}
                summary = _json.dumps(_data, ensure_ascii=False, default=str) if _data else "ok"
            if summary is None:
                # A failure shows its message too: live, "replace_in_file: tool_args_validation_failed" never told
                # the model WHICH arg was missing ("missing required arg 'old_text'"), so it could not correct it.
                _err, _msg = result.get("error"), result.get("message")
                summary = (f"{_err}: {_msg}" if _err and _msg else (_err or _msg or str(result)[:200]))
                if result.get("hint"):
                    # Hint FIRST: an error can be long (git diff outside a repository prints its whole usage text),
                    # and the token budget below cut a trailing hint off - live, the model never saw it.
                    summary = f"hint: {result['hint']} | {summary}"
                _partial = result.get("content") or result.get("output")
                if _partial:
                    summary = f"{summary} | output: {_partial}"
            if isinstance(summary, (list, dict)):
                summary = str(summary)[:400]
            blob = str(summary)
        else:
            blob = str(result)
        blob = truncate_tool_output_for_prompt(blob, max_tokens=max_tok)
        if _guard and blob and action in _NET_ACTIONS:
            try:
                from services.workspace.doc_ingestion import _apply_injection_guard, _data_framing_prefix
                blob = _data_framing_prefix() + _apply_injection_guard(blob, True)
            except Exception:
                pass
        lines.append(f"{action}: {blob}")
    return "\n".join(lines)
