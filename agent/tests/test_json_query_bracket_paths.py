"""json_query accepts bracket/JSONPath spellings (users[0].name, $.users[0].name), not only users.0.name."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_bracket_and_dollar_paths(tmp_path, monkeypatch):
    from layla.tools.impl import file_ops

    monkeypatch.setattr(file_ops, "inside_sandbox", lambda p: True)
    f = tmp_path / "d.json"
    f.write_text(json.dumps({"users": [{"name": "ann", "tags": {"a-b": 1}}]}), encoding="utf-8")
    for q in ("users.0.name", "users[0].name", "$.users[0].name", ".users[0].name", "users[0]['name']"):
        r = file_ops.json_query(str(f), q)
        assert r.get("result") == "ann", (q, r)
    assert file_ops.json_query(str(f), "users[0].tags['a-b']")["result"] == 1
    assert file_ops.json_query(str(f), "users[3]")["ok"] is False
