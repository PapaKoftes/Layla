"""The web search tool must not hand ddgs a region it misreads, nor give up on one bad engine pick."""
import sys
import types

import pytest

import layla.tools.impl.web as web
import services.retrieval.http_response_cache as cache


@pytest.fixture()
def ddgs(monkeypatch):
    seen: dict = {"regions": [], "fail": 0}

    class DDGS:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def text(self, q, region, max_results):
            seen["regions"].append(region)
            if seen["fail"] > 0:
                seen["fail"] -= 1
                raise RuntimeError("DNSError: wt.wikipedia.org")
            return [{"title": "t", "href": "https://a.example", "body": "b"}]

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=DDGS))
    monkeypatch.setattr(cache, "get_cached", lambda *a, **k: None)
    monkeypatch.setattr(cache, "set_cached", lambda *a, **k: None)
    return seen


@pytest.mark.parametrize("args", [{}, {"region": "wt-wt"}, {"region": ""}])
def test_no_region_means_a_region_the_library_understands(ddgs, args):
    assert web.ddg_search("lathe", **args)["count"] == 1
    assert ddgs["regions"] == ["us-en"]


def test_a_chosen_region_is_kept(ddgs):
    web.ddg_search("Drehbank", region="de-de")
    assert ddgs["regions"] == ["de-de"]


def test_one_failed_try_is_repeated_and_two_are_reported(ddgs):
    ddgs["fail"] = 1
    assert web.ddg_search("lathe")["ok"] is True
    ddgs["fail"] = 2
    r = web.ddg_search("lathe")
    assert r["ok"] is False and "DNSError" in r["error"]
