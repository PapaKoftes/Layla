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
TIER_TABLES = ["install/checks.py", "services/llm/model_recommender.py",
               "services/infrastructure/setup_engine.py", "install/setup_wizard.py"]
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
                    if isinstance(k, ast.Constant) and k.value in ("suggestion", "model_name", "name") \
                            and isinstance(v, ast.Constant) and isinstance(v.value, str) and re.search(r"\d+B|\bB\b|70B", v.value):
                        seen += 1
                        for part in v.value.split(" or "):
                            if not UNCENSORED.search(part):
                                bad.append(f"{rel}: {part}")
    assert seen >= 15, f"PROBE BROKEN: only {seen} model strings found in the tier tables"
    assert not bad, bad
