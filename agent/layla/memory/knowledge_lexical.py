"""Keyword (BM25) search over knowledge/, for when the embedding path is off, cold, or finds nothing.

With ``use_chroma`` off the reference block used to be the first few KB of whichever core doc sorted first, so
every question on any subject was grounded in "API design patterns" and the rest of the library was never read.
This needs no embedder, no vector store and no model download: docs are split at headings, scored with BM25,
and the docs of the aspect who is speaking (front matter / pack.json "aspect") are preferred. Nothing relevant
means nothing returned - an off-topic reference is worse than none.
"""
from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections import Counter
from pathlib import Path

logger = logging.getLogger("layla")

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9+#]*(?:[-'][a-z0-9]+)*")
_STOP = frozenset(
    "a about above after again all also am an and any are as ask at be because been before being below best better "
    "between both but by can cannot could did do does doing don't down each few for from further get give go good "
    "had has have having he help her here hers him his how i i'm if in into is isn't it it's its just know let like "
    "make me might more most my need no nor not now of off on once one only or other our out over own please put "
    "really same she should show so some such tell than thank thanks that the their them then there these they "
    "thing things this those through to too under until up us use used using very want was way we well were what "
    "what's when where which while who why will with work would write yes you your".split()
)
_PRIORITY_FACTOR = {"core": 1.1, "support": 1.0, "flavor": 0.8}
_ASPECT_BOOST = 1.4
_CHUNK_CHARS = 1100
_RECHECK_SECONDS = 15.0
_K1, _B = 1.4, 0.7

_lock = threading.Lock()
_index: dict | None = None
_checked_at = 0.0


# British spelling -> the American one the docs mostly use; applied to both sides.
_SPELLING = {"aluminium": "aluminum", "colour": "color", "behaviour": "behavior", "centre": "center",
             "licence": "license", "organisation": "organization", "optimise": "optimize", "grey": "gray",
             "fibre": "fiber", "mould": "mold", "programme": "program", "analyse": "analyze"}


def _stem(w: str) -> str:
    """Enough to match "bearings"/"bearing" and "tapping"/"tap"; applied to query and docs alike."""
    w = _SPELLING.get(w, w)
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
        return w[:-1] if len(w) > 3 and w[-1] == w[-2] else w
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def _terms(text: str) -> list[str]:
    out = []
    for w in _WORD_RE.findall((text or "").lower()):
        if w in _STOP or (len(w) < 2 and not w.isdigit()):
            continue
        out.append(_stem(w))
        if "-" in w:
            out.extend(_stem(p) for p in w.split("-") if len(p) > 1 and p not in _STOP)
    return out


def _sections(body: str) -> list[tuple[str, str]]:
    """(heading, text) pieces of at most ~_CHUNK_CHARS, split at headings, then at paragraphs."""
    out: list[tuple[str, str]] = []
    heading, buf, fenced = "", [], False

    def flush() -> None:
        cur = ""
        for para in re.split(r"\n\s*\n", "\n".join(buf)):
            if cur and len(cur) + len(para) > _CHUNK_CHARS:
                out.append((heading, cur.strip()))
                cur = ""
            cur += para + "\n\n"
        if cur.strip():
            out.append((heading, cur.strip()))
        buf.clear()

    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else re.match(r"#{1,4}\s+(.+)", line)
        if m:
            flush()
            heading = m.group(1).strip()
        else:
            buf.append(line)
    flush()
    return out


def _docs() -> list[Path]:
    import runtime_safety

    from .knowledge_packs import is_doc_enabled, resolve_enabled_packs

    root = runtime_safety.knowledge_dir()
    enabled = resolve_enabled_packs(runtime_safety.load_config())
    return [
        f for ext in ("*.md", "*.txt") for f in sorted(root.rglob(ext))
        if ".identity" not in f.parts and f.name.lower() != "readme.md" and is_doc_enabled(f, enabled)
    ]


def _build(files: list[Path], fingerprint: tuple) -> dict:
    import runtime_safety

    from .vector_store import _parse_knowledge_front_matter

    root = runtime_safety.knowledge_dir()
    chunks: list[dict] = []
    df: Counter = Counter()
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        except OSError as exc:
            logger.debug("knowledge_lexical: %s unreadable: %s", f, exc)
            continue
        fm = _parse_knowledge_front_matter(text)
        if text.lstrip().startswith("---"):
            end = text.find("\n---", 3)
            text = text[end + 4:] if end >= 0 else text
        name = f.stem.replace("-", " ").replace("_", " ")
        for heading, piece in _sections(text):
            # Title and heading words count double: they say what the passage is about.
            tf = Counter(_terms(piece) + 2 * _terms(f"{name} {heading}"))
            if not tf:
                continue
            df.update(tf.keys())
            chunks.append({
                "source": f.relative_to(root).as_posix(), "heading": heading, "text": piece, "tf": tf,
                "len": sum(tf.values()), "aspects": set(fm["aspects"]), "priority": fm["priority"],
            })
    avg = (sum(c["len"] for c in chunks) / len(chunks)) if chunks else 1.0
    return {"fp": fingerprint, "chunks": chunks, "df": df, "avg": avg}


def _get_index() -> dict:
    global _index, _checked_at
    with _lock:
        now = time.monotonic()
        if _index is not None and now - _checked_at < _RECHECK_SECONDS:
            return _index
        files = _docs()
        fp = tuple((str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files)
        if _index is None or _index["fp"] != fp:
            _index = _build(files, fp)
        _checked_at = now
        return _index


def reset() -> None:
    """Forget the index (a pack was toggled, or a test moved knowledge/)."""
    global _index
    with _lock:
        _index = None


def search(query: str, k: int = 4, *, aspect_ids: list[str] | tuple[str, ...] = ()) -> list[dict]:
    """Up to ``k`` relevant passages as ``{"text", "source"}``, best first; [] when nothing is on topic."""
    q = [t for t in dict.fromkeys(_terms(query)) if not t.isdigit()]  # "6 mm": the number matches anything
    if not q:
        return []
    idx = _get_index()
    n = len(idx["chunks"])
    if not n:
        return []
    idf = {t: math.log(1 + (n - idx["df"][t] + 0.5) / (idx["df"][t] + 0.5)) for t in q}
    total = sum(idf.values())
    want = {a.strip().lower() for a in aspect_ids if a}
    scored = []
    for c in idx["chunks"]:
        hit = [t for t in q if t in c["tf"]]
        # On topic = covers a fair share of what makes the question specific, on two terms unless it has only one.
        if len(hit) < min(2, len(q)) or sum(idf[t] for t in hit) < 0.42 * total:
            continue
        norm = _K1 * (1 - _B + _B * c["len"] / idx["avg"])
        s = sum(idf[t] * c["tf"][t] * (_K1 + 1) / (c["tf"][t] + norm) for t in hit)
        s *= _PRIORITY_FACTOR.get(c["priority"], 1.0)
        if want & c["aspects"]:
            s *= _ASPECT_BOOST
        scored.append((s, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[dict] = []
    per_doc: Counter = Counter()
    for s, c in scored:
        if s < 0.4 * scored[0][0] or len(out) >= k:
            break
        if per_doc[c["source"]] >= 2:
            continue
        per_doc[c["source"]] += 1
        out.append({"text": (f"{c['heading']}:\n" if c["heading"] else "") + c["text"], "source": c["source"]})
    return out
