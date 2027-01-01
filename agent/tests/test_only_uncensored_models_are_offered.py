"""Layla recommends and downloads only uncensored models (jinx, abliterated, Dolphin, Hermes, Heretic ...).

The catalog's own header said "uncensored only" while 12 of its 36 entries were stock refusal-trained models,
including every default coder and the CI model. These tests keep the catalog and the hard-coded tier tables
from drifting back.
"""
import ast
import json
import re
from pathlib import Path

AGENT = Path(__file__).resolve().parent.parent
CATALOG = AGENT / "models" / "model_catalog.json"
# Files that still name models in code (the hardware pick itself comes from the catalog via model_selector).
TIER_TABLES = ["services/infrastructure/setup_engine.py", "install/setup_wizard.py", "services/llm/model_manager.py"]
UNCENSORED_SOURCE = re.compile(r"abliterat|jinx|dolphin|hermes|heretic|uncensored|lumimaid|midnight", re.I)
UNCENSORED = re.compile(r"abliterat|jinx|dolphin|hermes|heretic|uncensored|lumimaid", re.I)


def test_every_catalog_model_is_uncensored():
    models = json.loads(CATALOG.read_text(encoding="utf-8"))["models"]
    assert len(models) >= 20, f"PROBE BROKEN: only {len(models)} catalog models"
    stock = [m["name"] for m in models if not m.get("uncensored")]
    assert not stock, f"stock models in the catalog: {stock}"
    # the flag alone is not enough: it once marked stock Mistral Small and DeepSeek builds "uncensored"
    unproven = [m["name"] for m in models if not UNCENSORED_SOURCE.search(m["repo_id"] + " " + m["filename"])]
    assert not unproven, f"catalog entries whose download is not an uncensored build: {unproven}"


def test_abliterated_entries_download_abliterated_files():
    models = json.loads(CATALOG.read_text(encoding="utf-8"))["models"]
    ab = [m for m in models if "abliterated" in m["name"]]
    assert len(ab) >= 10, f"PROBE BROKEN: {len(ab)} abliterated entries"
    for m in ab:
        assert "abliterated" in m["repo_id"].lower() and "abliterated" in m["filename"].lower(), m
        assert m["download_url"].endswith("/resolve/main/" + m["filename"]) and m["repo_id"] in m["download_url"], m


def test_tier_tables_suggest_only_uncensored_models():
    seen, bad = 0, []
    for rel in TIER_TABLES:
        tree = ast.parse((AGENT / rel).read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if not (isinstance(k, ast.Constant) and isinstance(v, ast.Constant) and isinstance(v.value, str)):
                        continue
                    # A label names a size ("7B"); a download is any .gguf, whatever it is called ("Phi-3-mini-4k"
                    # has no size, and a stock file behind an abliterated label is still a stock model).
                    if (k.value in ("suggestion", "model_name", "name") and re.search(r"\d+B|\bB\b|70B", v.value)) \
                            or (k.value in ("filename", "url") and v.value.lower().endswith(".gguf")):
                        seen += 1
                        # a url is judged by its file, not its repo path (an abliterated repo can hold any file name)
                        text = v.value.rsplit("/", 1)[-1] if k.value == "url" else v.value
                        for part in text.split(" or "):
                            if not UNCENSORED.search(part):
                                bad.append(f"{rel}: {part}")
    # setup_engine.MODELS_CATALOG holds the 5 that remain; the other tables now read the catalog.
    assert seen >= 5, f"PROBE BROKEN: only {seen} model strings found in the tier tables"
    assert not bad, bad
