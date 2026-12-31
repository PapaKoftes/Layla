"""sql_query runs without approval, so a query may only read, and only inside the sandbox. DuckDB's read-only mode
protects the database file, not the disk: a SELECT could read any file and "SELECT 1; COPY ... TO" could write one."""
import sqlite3

import pytest

import runtime_safety
from layla.tools import sandbox_core
from services.tools import tool_dispatch as td
from services.tools.path_anchor import anchor_relative_paths
from tests.test_tool_dispatch import _make_ctx

duckdb = pytest.importorskip("duckdb")


@pytest.fixture
def box(tmp_path, monkeypatch):
    root = tmp_path / "box"
    root.mkdir()
    (tmp_path / "box_sibling").mkdir()
    for f, text in ((tmp_path / "out.csv", "a\nSECRET\n"), (tmp_path / "box_sibling" / "o.csv", "a\nSECRET\n"),
                    (root / "in.csv", "a\nmine\n")):
        f.write_text(text, encoding="utf-8")
    con = duckdb.connect(str(root / "x.duckdb"))
    con.execute("CREATE TABLE t AS SELECT 7 AS a")
    con.close()
    con = sqlite3.connect(root / "s#1.db")
    con.executescript("CREATE TABLE t(a); INSERT INTO t VALUES (7);")
    con.close()
    cfg = {**runtime_safety.load_config(), "sandbox_root": str(root)}
    monkeypatch.setattr(runtime_safety, "load_config", lambda: dict(cfg))
    monkeypatch.setattr(sandbox_core, "_sandbox_cache", {})
    assert sandbox_core._get_sandbox() == root.resolve(), "PROBE BROKEN: the tools use another sandbox"
    return root


def _query(box, db, query):
    ctx = _make_ctx(allow_run=False, allow_write=False, workspace=str(box))
    ctx.decision = anchor_relative_paths({"tool": "sql_query", "args": {"db_path": db, "query": query}}, str(box))
    td.dispatch_tool_intent("sql_query", "x", ctx)
    return ctx.state["steps"][-1]["result"]


DBS = ["x.duckdb", ":memory:"]


@pytest.mark.parametrize("db", DBS)
@pytest.mark.parametrize("path", ["out.csv", "box/../out.csv", "box_sibling/o.csv"])
@pytest.mark.parametrize("read", ["SELECT * FROM read_csv('{}')", "SELECT content FROM read_text('{}')", "SELECT * FROM '{}'"])
def test_a_file_outside_the_sandbox_cannot_be_read(db, path, read, box):
    r = _query(box, db, read.format(f"{box.parent.as_posix()}/{path}"))
    assert r["ok"] is False and "SECRET" not in str(r) and "File not found" not in r["error"]


@pytest.mark.parametrize("db", DBS)
@pytest.mark.parametrize("query", [
    "SELECT 1; COPY (SELECT 'x' AS a) TO '{}'; SELECT 2",
    "WITH q AS (SELECT 1) SELECT * FROM q LIMIT 5; COPY (SELECT 'x' AS a) TO '{}'",
    "SELECT 1; ATTACH '{}' AS z; SELECT 2",
    "SELECT 1; SET enable_external_access=true; SELECT 2",
])
def test_only_one_read_statement_runs(db, query, box):
    for target in (box.parent / "new.csv", box / "new.csv"):
        r = _query(box, db, query.format(target.as_posix()))
        assert r["ok"] is False and "one SELECT" in r["error"] and not target.exists()


@pytest.mark.parametrize("db", DBS)
def test_reading_inside_the_sandbox_still_works(db, box):
    r = _query(box, db, f"SELECT * FROM read_csv('{(box / 'in.csv').as_posix()}')")
    assert r["ok"] and r["rows"] == [{"a": "mine"}]


@pytest.mark.parametrize("db", ["x.duckdb", "s#1.db"])
@pytest.mark.parametrize("query", ["SELECT a FROM t", "SELECT a FROM t;", "WITH q AS (SELECT a FROM t) SELECT a FROM q"])
def test_ordinary_queries_still_work(db, query, box):
    r = _query(box, db, query)
    assert r["ok"] and r["rows"] == [{"a": 7}], r


def test_a_write_hidden_behind_with_never_changes_sqlite(box):
    # LIMIT inside a string stops the tool adding one, which would otherwise make this a syntax error
    r = _query(box, "s#1.db", "WITH q AS (SELECT 'LIMIT') DELETE FROM t")
    assert r["ok"] is False and _query(box, "s#1.db", "SELECT a FROM t")["rows"] == [{"a": 7}]
    assert sorted(p.name for p in box.iterdir()) == ["in.csv", "s#1.db", "x.duckdb"]


def test_a_view_in_a_database_file_cannot_reach_outside_either(box):
    from layla.tools.registry import TOOLS

    con = duckdb.connect(str(box / "x.duckdb"))
    con.execute(f"CREATE VIEW v AS SELECT * FROM read_csv('{(box.parent / 'out.csv').as_posix()}')")
    con.execute('CREATE TABLE "odd name" AS SELECT 1 AS b')
    con.close()
    r = TOOLS["schema_introspect"]["fn"](db_path=str(box / "x.duckdb"))
    assert r["ok"] and "SECRET" not in str(r) and "error" in r["tables"]["v"]
    assert r["tables"]["t"]["sample"] == [{"a": 7}] and r["tables"]["odd name"]["row_count"] == 1
    r = _query(box, "x.duckdb", "SELECT * FROM v")
    assert r["ok"] is False and "SECRET" not in str(r)
