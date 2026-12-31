"""wiki_search: a User-Agent Wikimedia accepts, and the exact title before the library's auto-suggest.

Live, both broke the tool: Wikimedia answers the library's default agent with HTTP 429 (surfaced as "Expecting
value: line 1 column 1"), and auto-suggest turned "Lathe" into the disambiguation page for "Late".
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _fake_wikipedia(calls):
    m = types.ModuleType("wikipedia")

    class PageError(Exception):
        pass

    class DisambiguationError(Exception):
        options: list = []

    class Page:
        def __init__(self, title):
            self.title, self.url, self.links = title, "https://en.wikipedia.org/wiki/" + title, []

    def page(q, auto_suggest=True):
        calls.append(("page", q, auto_suggest))
        if auto_suggest and q == "Lathe":
            return Page("Late")  # what the real library's suggestion does
        if q in ("Lathe", "Late"):
            return Page(q)
        raise PageError(q)

    m.PageError, m.DisambiguationError = PageError, DisambiguationError
    m.page = page
    m.summary = lambda q, sentences=3, auto_suggest=True: calls.append(("summary", q, auto_suggest)) or f"About {q}."
    m.search = lambda q, results=5: []
    m.set_lang = lambda lang: None
    m.set_user_agent = lambda ua: calls.append(("ua", ua, None))
    return m


def test_exact_title_wins_and_a_real_user_agent_is_set(monkeypatch):
    calls: list = []
    monkeypatch.setitem(sys.modules, "wikipedia", _fake_wikipedia(calls))
    from layla.tools.impl.web import wiki_search

    r = wiki_search("Lathe", sentences=1)
    assert r.get("title") == "Lathe", f"auto-suggest replaced the exact title: {r}"
    ua = [c[1] for c in calls if c[0] == "ua"]
    assert ua and "Layla" in ua[0], f"no descriptive User-Agent set (Wikimedia refuses the default): {calls}"
