"""translate_text: a throttled Google must fall through to the next service, not end the attempt.

Live, Google's free endpoint answered 429 to every request and the tool returned that error on the first try - its
LibreTranslate fallback was unreachable code (and that public instance now needs a key anyway).
"""
import io
import json
import sys
import types
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _throttled_google(monkeypatch):
    dt = types.ModuleType("deep_translator")

    class GoogleTranslator:
        def __init__(self, source="auto", target="en"):
            pass

        def translate(self, text):
            raise RuntimeError("Server Error: You made too many requests to the server.")

    dt.GoogleTranslator = GoogleTranslator
    monkeypatch.setitem(sys.modules, "deep_translator", dt)


def test_google_throttled_then_mymemory_answers(monkeypatch):
    _throttled_google(monkeypatch)
    urls = []

    def fake(req, timeout=15):
        urls.append(req.full_url)
        return _Resp(json.dumps({"responseStatus": 200, "responseData": {"translatedText": "Hello world"}}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    from layla.tools.impl.analysis import translate_text

    r = translate_text("Hallo Welt", "en", "auto")
    assert r["ok"] is True and r["translated"] == "Hello world" and r["method"] == "mymemory", r
    assert "langpair=autodetect%7Cen" in urls[0], urls


def test_all_services_down_reports_each(monkeypatch):
    _throttled_google(monkeypatch)

    def down(req, timeout=15):
        raise OSError("network unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    from layla.tools.impl.analysis import translate_text

    r = translate_text("Hallo", "en", "de")
    assert r["ok"] is False and "google:" in r["error"] and "mymemory:" in r["error"], r
