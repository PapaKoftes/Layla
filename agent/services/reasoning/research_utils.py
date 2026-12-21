"""Shared utilities for research_stages.py and research_intelligence.py."""
import json
import re

__all__ = ["normalize_stage_text", "_extract_json_block"]


def normalize_stage_text(text: str) -> str:
    """Replace Unicode em-dash with ASCII hyphen so stage goals are never invalid if mistaken for code."""
    if not text or not isinstance(text, str):
        return text or ""
    return text.replace("—", "-").replace("–", "-").replace("—", "-")


def _extract_json_block(text: str) -> dict | None:
    """Try to extract a JSON object from markdown or raw text."""
    if not text:
        return None
    from services.llm.json_extract import first_json

    found = first_json(text, "object")
    if isinstance(found, dict):
        return found
    # Raw JSON
    start = text.find("{")
    if start >= 0:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start: i + 1])
                    except json.JSONDecodeError:
                        break
    return None
