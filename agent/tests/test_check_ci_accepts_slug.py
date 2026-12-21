"""check_ci takes "owner/repo" as its docstring always promised (it only worked on a local clone before)."""
import io
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_slug_is_queried_and_bad_input_is_explained(monkeypatch):
    from layla.tools.impl.system import check_ci

    seen = []

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=10):
        seen.append(req.full_url)
        return R(json.dumps({"workflow_runs": [{"name": "CI", "status": "completed", "conclusion": "success"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    r = check_ci("octo/widgets")
    assert r["ok"] is True and r["runs"][0]["conclusion"] == "success", r
    assert seen == ["https://api.github.com/repos/octo/widgets/actions/runs?per_page=5"], seen
    bad = check_ci("not a repo at all")
    assert bad["ok"] is False and "owner/repo" in bad["error"]
    assert check_ci("octo/widgets", provider="gitlab")["ok"] is False
