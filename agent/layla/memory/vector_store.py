"""
Vector store for semantic search over learnings.
Uses ChromaDB as the sole persistent store (FAISS removed).
Embedding model: nomic-embed-text (768 dim) via sentence-transformers,
with fallback to all-MiniLM-L6-v2 (384 dim) if nomic is unavailable.

THREAD SAFETY:
  - _embedder_lock (RLock): guards embedder initialization and use
  - _chroma_lock (RLock): guards ChromaDB client and collection access
  - _embed_cached (LRU): thread-safe (functools.lru_cache), increases from 256 to 1024
  - embed_batch(): NOT locked; call only from context builder (single-threaded per goal)
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
import uuid
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np


class _LazyNumpy:
    """Lazy proxy for numpy — avoids top-level import that can SIGILL on CI runners."""

    _mod = None

    def __getattr__(self, name: str) -> Any:
        if _LazyNumpy._mod is None:
            import numpy
            _LazyNumpy._mod = numpy
        return getattr(_LazyNumpy._mod, name)


np = _LazyNumpy()  # type: ignore[assignment]

logger = logging.getLogger("layla")

# TorchAO currently emits noisy deprecation warnings from internal re-exports.
# They are upstream warnings (no behavior impact here), so suppress them locally.
warnings.filterwarnings(
    "ignore",
    message=r"Importing from torchao\.dtypes\..*deprecated.*",
    category=DeprecationWarning,
)
warnings.filterwarnings(
    "ignore",
    message=r"Importing .* from torchao\.dtypes is deprecated.*",
    category=DeprecationWarning,
)

MEMORY_DIR = Path(__file__).resolve().parent

# `None` means "resolve per call" (see `_chroma_path`). Tests monkeypatch this to a tmp dir to pin
# it; production leaves it None so LAYLA_DATA_DIR is honoured.
CHROMA_PATH: Path | None = None


def _chroma_path() -> Path:
    """`<LAYLA_DATA_DIR>/chroma_db`, else `agent/layla/memory/chroma_db`.

    Was `MEMORY_DIR / "chroma_db"` evaluated at import — the vector store lived INSIDE the source
    tree and ignored LAYLA_DATA_DIR entirely. Two consequences: an installed or multi-profile
    deployment wrote its embeddings into the package directory (read-only in many installs), and
    the test suite created `agent/layla/memory/chroma_db/fallback_*.sqlite` in the checkout on
    every run. Caught by the write tracer in `tests/test_operator_state_isolation.py`.

    The fallback keeps the historical location when LAYLA_DATA_DIR is unset, so an existing repo
    deployment does not silently lose sight of its vector store.
    """
    if CHROMA_PATH is not None:
        return Path(CHROMA_PATH)
    raw = (os.environ.get("LAYLA_DATA_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve() / "chroma_db"
    return MEMORY_DIR / "chroma_db"


_embedder = None
_embedder_dim: int = 768  # set when embedder loads
_current_model_name: str = ""  # P1-4: embedding model provenance

# The three models `_get_embedder()` can load, in the order it tries them. Named here (rather than
# inline) because the INSTALLER now pre-fetches them via `prefetch_embedder()`: a prefetch that warms a
# different repo id than the runtime later asks for is worse than no prefetch at all — it would look
# like it worked and still leave the first offline run with a cold cache.
EMBED_MODEL_STATIC = "minishlab/potion-base-8M"          # model2vec, ~30 MB, no torch — the default
EMBED_MODEL_QUALITY = "nomic-ai/nomic-embed-text-v1.5"   # sentence-transformers, 768d
EMBED_MODEL_FALLBACK = "all-MiniLM-L6-v2"                # sentence-transformers, 384d

# What to tell a human whose embedder is missing. One string, used by the loud ERROR, by
# embedder_status()['remedy'] (so /health/deps carries the fix, not just the symptom) and by the
# installer's warning — three surfaces that must not drift apart.
EMBEDDER_REMEDY = (
    "connect to the internet and run: python agent/install/provision_model.py --embedder-only "
    "(downloads ~30 MB once; after that semantic search works offline forever)"
)

# BL-374 — the local-first breach. Every embedder this module can load (model2vec potion-base-8M,
# nomic-embed-text-v1.5, all-MiniLM-L6-v2) is fetched FROM HUGGINGFACE, and used to be fetched lazily on
# first use with no pre-fetch in the installer — it provisioned the GGUF and nothing else — so on a
# genuinely offline first run _get_embedder() raised OSError("We couldn't connect to huggingface.co...")
# and every caller swallowed it: services/retrieval.retrieve_relevant_memory returned [] at DEBUG
# (invisible), and
# system_head_builder.semantic_recall returned '' logged as "ChromaDB failed" (ChromaDB was fine).
# Semantic memory silently became keyword-only, on the one product whose entire reason to exist is working
# offline. Recording the failure here — once, at ERROR, with the fix — makes it loud; embedder_status()
# makes it knowable at /health/deps.
_embedder_error: str | None = None  # human-readable reason the last load attempt failed
_embedder_error_logged = False  # log the ERROR once, not on every turn
_chroma_collection = None
_embedder_lock = None
_chroma_lock = None
_knowledge_fingerprint: str = ""
_knowledge_last_check_ts: float = 0.0

# LRU cache: avoid re-embedding identical strings (shared across agent loops)
import functools as _functools  # noqa: E402

_EMBED_CACHE_SIZE = 1024  # increased from 256; typical agent loops reuse learnings 2-5×


class _Model2VecAdapter:
    """Adapts a model2vec StaticModel to the SentenceTransformer.encode() interface
    Layla's embed()/embed_batch() call. Static embeddings = pure numpy, no torch,
    ~30k sentences/s on CPU, ~92% of MiniLM quality — the potato-tier default."""

    def __init__(self, static_model):
        self._m = static_model

    def encode(self, texts, convert_to_numpy=True, normalize_embeddings=True, batch_size=256, **_kw):
        import numpy as _np

        if isinstance(texts, str):
            texts = [texts]
        vecs = self._m.encode(list(texts), batch_size=batch_size)
        arr = _np.asarray(vecs, dtype="float32")
        if arr.ndim == 1:
            arr = arr[None, :]
        if normalize_embeddings:
            arr = arr / (_np.linalg.norm(arr, axis=1, keepdims=True) + 1e-12)
        return arr


def _record_embedder_failure(err: Exception) -> None:
    """Make an embedder load failure LOUD and actionable, exactly once.

    Loud because the alternative is what shipped: retrieval degrading to keyword-only with no error anyone
    would ever see. Once because this is reached from the per-turn prompt builder — an ERROR per turn would
    train the operator to ignore it.

    The message names the offline case explicitly. It is by far the most likely cause on this product (an
    offline first run is a SUPPORTED, advertised configuration, not an edge case) and the raw HuggingFace
    OSError does not mention that Layla can run without an embedder at all.
    """
    global _embedder_error, _embedder_error_logged
    _embedder_error = f"{type(err).__name__}: {err}".strip()
    if _embedder_error_logged:
        return
    _embedder_error_logged = True
    logger.error(
        "EMBEDDER UNAVAILABLE — semantic memory is DEGRADED, not off. Retrieval falls back to keyword "
        "search (BM25/FTS); it will still answer, but it can no longer match on meaning, so recall will "
        "quietly get worse rather than fail. Cause: %s\n"
        "  The installer pre-fetches the embedding model (provision_model.py -> prefetch_embedder), so "
        "reaching this means either the install ran OFFLINE and printed its own warning, or the cache has "
        "since been removed/corrupted.\n"
        "  If this machine is OFFLINE: the embedding model is downloaded from HuggingFace and is NOT "
        "bundled with the installer, so it cannot be fetched with no network. Fix: %s — or `pip install "
        "model2vec` and run once online to cache %s (the smallest option).\n"
        "  If this machine is ONLINE: the HuggingFace cache may be corrupt — clear ~/.cache/huggingface "
        "and retry.\n"
        "  Status is reported at GET /health/deps as embedder=unavailable.",
        _embedder_error,
        EMBEDDER_REMEDY,
        EMBED_MODEL_STATIC,
    )


def embedder_is_loaded() -> bool:
    """True once an embedder has been successfully loaded (cheap, no network, no load attempt).

    The prompt builder uses this to gate the knowledge-RAG path: it only retrieves when the embedder is
    ALREADY warm, so a cold first turn degrades to the static reference docs instead of blocking on a
    multi-hundred-MB model load. The embedder is warmed out-of-band by the app's startup warmup thread."""
    return _embedder is not None


def embedder_status() -> dict[str, Any]:
    """Observed embedder state, for /health/deps. Never loads anything and never touches the network.

    Deliberately reports only what has actually been OBSERVED. It does not probe, because the only honest
    probe is a real load, and a load attempt from a health check would either block for a 30-second network
    timeout or silently start a download — a health endpoint must do neither. So:
      loaded          -> ok       (proven: it embedded something)
      failed          -> unavailable + the reason
      never attempted -> unknown  (says "unknown", never "ok" — an unproven claim is what got us here)
    """
    if _embedder is not None:
        return {"status": "ok", "model": _current_model_name or "unknown", "detail": "", "remedy": ""}
    if _embedder_error:
        # 'remedy' (added with the installer prefetch): the status was knowable but not ACTIONABLE — a
        # reader of /health/deps saw an OSError and no way to fix it. The fix is one command; carry it.
        return {
            "status": "unavailable",
            "model": "",
            "detail": _embedder_error,
            "remedy": EMBEDDER_REMEDY,
            "impact": "semantic search is keyword-only until this is fixed",
        }
    return {
        "status": "unknown", "model": "", "remedy": "",
        "detail": "not loaded yet — no memory operation has run",
    }


def _local_model_path(repo_id: str) -> str:
    """The cached local snapshot of a HuggingFace model if present, else the repo id (first-run download).

    from_pretrained(<repo id>) asks huggingface.co for the latest revision on EVERY process start even when
    the files are cached ("Fetching 10 files" in the startup log) — an outbound call per launch from an app
    that promises no cloud, and a stall when offline. Loading the cached snapshot path makes no request.
    """
    try:
        from huggingface_hub import snapshot_download

        return snapshot_download(repo_id, local_files_only=True)
    except Exception:
        return repo_id


def _get_embedder():
    """
    Load the embedding model once. Preference order:
    - model2vec static embeddings (numpy, NO torch, ~30k/s CPU, ~92% MiniLM quality) —
      the low-end default when installed; drops the torch+sentence-transformers weight.
    - sentence-transformers nomic-embed-text-v1.5 (768d) / all-MiniLM (384d) — the
      "quality" embedder, used when `embedder_prefer_quality` is set OR model2vec is absent.

    Thread-safe: uses RLock to allow recursive acquisition in same thread.
    """
    global _embedder, _embedder_dim, _embedder_lock, _current_model_name
    if _embedder is not None:
        return _embedder
    if _embedder_lock is None:
        import threading as _t

        _embedder_lock = _t.RLock()
    with _embedder_lock:
        if _embedder is not None:
            return _embedder
        import logging
        log = logging.getLogger("layla")

        # Potato-tier default: model2vec static embeddings (no torch). Opt out with
        # config embedder_prefer_quality=true, or it auto-falls-back if not installed.
        _prefer_quality = False
        try:
            import runtime_safety as _rs
            _prefer_quality = bool(_rs.load_config().get("embedder_prefer_quality", False))
        except Exception:
            _prefer_quality = False
        if not _prefer_quality:
            try:
                from model2vec import StaticModel

                _m2v_name = EMBED_MODEL_STATIC
                _static = StaticModel.from_pretrained(_local_model_path(_m2v_name))
                _embedder = _Model2VecAdapter(_static)
                _embedder_dim = int(_embedder.encode(["dimension probe"]).shape[1])
                _current_model_name = _m2v_name
                log.info("Embedding model: model2vec %s (%dd, static CPU, no torch)", _m2v_name, _embedder_dim)
                return _embedder
            except Exception as _m2v_err:
                log.info("model2vec unavailable (%s); falling back to sentence-transformers", _m2v_err)

        try:
            from sentence_transformers import SentenceTransformer
        except Exception as _st_err:
            # Neither model2vec nor sentence-transformers: there is no embedder at all.
            _record_embedder_failure(_st_err)
            raise
        try:
            model = SentenceTransformer(_local_model_path(EMBED_MODEL_QUALITY), trust_remote_code=True)
            _embedder_dim = 768
            _current_model_name = EMBED_MODEL_QUALITY
            log.info("Embedding model: nomic-embed-text-v1.5 (768d)")
        except Exception:
            # BL-374: this last resort was unguarded, so an offline box raised straight out of
            # _get_embedder() into callers that all swallow — the failure vanished. It still raises (the
            # callers' keyword fallbacks are genuinely the right degradation), but no longer silently: the
            # reason is recorded and logged loudly before it leaves.
            try:
                model = SentenceTransformer(EMBED_MODEL_FALLBACK)
            except Exception as _mini_err:
                _record_embedder_failure(_mini_err)
                raise
            _embedder_dim = 384
            _current_model_name = EMBED_MODEL_FALLBACK
            log.info("Embedding model: all-MiniLM-L6-v2 (384d) [nomic unavailable]")
        # Quantize to int8 for faster CPU inference when torch is available
        try:
            import torch
            if torch.cuda.is_available():
                model = model.half()  # float16 on GPU: 2× VRAM reduction
                log.info("Embedder: float16 on GPU")
            else:
                # Dynamic int8 quantization for CPU: prefer torchao, fallback to torch (deprecated)
                try:
                    # torchao currently emits deprecation warnings for legacy internal
                    # re-export paths; suppress those noisy upstream warnings locally.
                    with warnings.catch_warnings():
                        warnings.filterwarnings(
                            "ignore",
                            message=r"Importing from torchao\.dtypes\..*is deprecated.*",
                            category=DeprecationWarning,
                        )
                        from torchao.quantization import Int8DynamicActivationInt8WeightConfig, quantize_
                    quantize_(model[0].auto_model, Int8DynamicActivationInt8WeightConfig())
                    log.info("Embedder: int8 quantized on CPU (torchao)")
                except Exception as e:
                    # Skip quantization when torchao unavailable; avoid deprecated torch.quantization
                    log.info("Embedder: no quantization (torchao unavailable: %s)", e)
        except Exception as _exc:
            logger.debug("vector_store:L91: %s", _exc, exc_info=False)
        _embedder = model
        return _embedder


def prefetch_embedder(*, force: bool = False) -> dict[str, Any]:
    """Download AND load the preferred embedding model NOW. Never raises. Safe to call twice.

    This is the installer's hook (and the self-test's probe). Semantic search used to be decided by
    whether the user happened to be online the first time a memory operation ran — months after install,
    with no message either way. Doing the fetch AT INSTALL TIME, while the user is demonstrably online
    and watching a progress log, turns that coin flip into a decision they can see.

    Deliberately calls `_get_embedder()` rather than reimplementing the download, so the model this warms
    is by construction the model the runtime will later load (config `embedder_prefer_quality` included).

    It also EMBEDS one string before declaring success. A `from_pretrained()` that returns an object which
    cannot encode is not a warm cache, and the whole point of this function is that its "ok" is trustworthy
    enough to stop shipping installs whose semantic search is quietly dead.

    Args:
        force: reload even if an embedder is already loaded (e.g. retry after fixing the network).

    Returns a dict, never an exception:
        {"ok": True,  "model": "<repo id>", "detail": "", "already_loaded": bool}
        {"ok": False, "model": "", "detail": "<why>", "already_loaded": False}
    """
    global _embedder, _embedder_error, _embedder_error_logged, _embedder_lock

    if _embedder is not None and not force:
        # Idempotent: a second install pass, a re-run of the self-test, or the app's own first memory
        # operation must not re-download anything.
        return {"ok": True, "model": _current_model_name or "unknown",
                "detail": "already loaded", "already_loaded": True}

    if _embedder_lock is None:
        import threading as _t

        _embedder_lock = _t.RLock()

    with _embedder_lock:
        if force:
            _embedder = None
            _embedder_error = None
            _embedder_error_logged = False
            try:
                _embed_cached.cache_clear()  # stale vectors from a previous model would be nonsense
            except Exception as _exc:  # pragma: no cover — cache_clear does not fail in practice
                logger.debug("prefetch_embedder: cache_clear: %s", _exc)
        elif _embedder is not None:
            return {"ok": True, "model": _current_model_name or "unknown",
                    "detail": "already loaded", "already_loaded": True}

        try:
            model = _get_embedder()
            vec = model.encode(["layla embedder prefetch probe"],
                               convert_to_numpy=True, normalize_embeddings=True)
            if vec is None or len(vec) == 0:
                raise RuntimeError("embedder loaded but produced no vector for the prefetch probe")
        except (KeyboardInterrupt, SystemExit) as err:
            # NOT swallowed: an installer you cannot Ctrl+C out of mid-download is a worse bug than a
            # missing embedder. State is still recorded so the status does not lie afterwards.
            _embedder = None
            _record_embedder_failure(RuntimeError(f"interrupted: {type(err).__name__}"))
            raise
        except Exception as err:  # noqa: BLE001 — a prefetch must never take the installer down
            # Keep the observed state honest: nothing usable is loaded, so embedder_status() must say
            # 'unavailable' (with the reason) rather than inherit a half-initialised object.
            _embedder = None
            _record_embedder_failure(err)
            return {"ok": False, "model": "", "detail": _embedder_error or repr(err),
                    "already_loaded": False}

        _embedder_error = None  # a success invalidates any earlier recorded failure
        _embedder_error_logged = False
        return {"ok": True, "model": _current_model_name or "unknown",
                "detail": "", "already_loaded": False}


@_functools.lru_cache(maxsize=_EMBED_CACHE_SIZE)
def _embed_cached(text: str) -> tuple:
    """Cached embedding. Returns tuple (for hashability). Use embed() externally."""
    model = _get_embedder()
    vec = model.encode([text], convert_to_numpy=True, normalize_embeddings=True)[0]
    return tuple(vec.astype("float32").tolist())


def embed_batch(texts: list[str]) -> list:
    """Embed multiple texts in one forward pass — much faster than one-by-one."""
    if not texts:
        return []
    model = _get_embedder()
    vecs = model.encode(texts, convert_to_numpy=True, normalize_embeddings=True, batch_size=32)
    return [v.astype("float32") for v in vecs]


def chroma_client(path):
    """The ONE place a ChromaDB client is built. chromadb's default Settings enable anonymized product
    telemetry (PostHog) — an outbound call per client start / collection op, which VALUES.md forbids.
    It only failed by accident (posthog API drift), so turn it off explicitly for every client."""
    import chromadb
    from chromadb.config import Settings

    # With telemetry off chromadb sets posthog.disabled, but posthog>=6 changed capture()'s signature, so
    # chromadb still logs a TypeError per event ("capture() takes 1 positional argument") — noise, not a send.
    logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)
    return chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False))


def _get_chroma_collection():
    """Get or initialize ChromaDB learnings collection. Thread-safe with RLock."""
    global _chroma_collection, _chroma_lock
    if _chroma_collection is not None:
        return _chroma_collection
    if _chroma_lock is None:
        import threading as _t

        _chroma_lock = _t.RLock()
    with _chroma_lock:
        if _chroma_collection is not None:
            return _chroma_collection
        if not _real_chroma():
            # Compiler-free fallback (REQ-72): SQLite+NumPy stand-in so memory works
            # without chromadb/chroma-hnswlib on a box with no C++ toolchain.
            from .fallback_store import get_fallback_collection
            _chroma_collection = get_fallback_collection("learnings", _chroma_path())
            logger.info("vector_store: chromadb absent — using compiler-free fallback store (learnings)")
            return _chroma_collection
        client = chroma_client(_chroma_path())
        _chroma_collection = client.get_or_create_collection(
            name="learnings",
            metadata={"hnsw:space": "cosine"},
        )
        try:
            if _chroma_collection.count() > 0:
                peek = _chroma_collection.peek(limit=1)
                stored_embs = peek.get("embeddings") or []
                if stored_embs and stored_embs[0]:
                    stored_dim = len(stored_embs[0])
                    _get_embedder()
                    current_dim = _embedder_dim
                    if stored_dim != current_dim:
                        logger.warning(
                            "ChromaDB dimension mismatch: stored=%d, current=%d. "
                            "Run POST /memory/rebuild to rebuild the collection.",
                            stored_dim,
                            current_dim,
                        )
                # P1-4: check embed_model provenance mismatch
                stored_metas = peek.get("metadatas") or []
                if stored_metas and isinstance(stored_metas[0], dict):
                    existing_model = stored_metas[0].get("embed_model", "")
                    if existing_model and _current_model_name and existing_model != _current_model_name:
                        logger.warning(
                            "Embedding model mismatch: collection uses %s but current model is %s. "
                            "Semantic search quality may be degraded.",
                            existing_model,
                            _current_model_name,
                        )
        except Exception as _dim_e:
            logger.debug("ChromaDB dimension check failed: %s", _dim_e)
        return _chroma_collection


def rebuild_collection() -> dict:
    """
    Delete and recreate the ChromaDB learnings collection, then re-index from SQLite learnings.
    Call this after an embedder model change that causes a dimension mismatch.
    """
    global _chroma_collection
    try:
        client = chroma_client(_chroma_path())
        try:
            client.delete_collection("learnings")
            logger.info("ChromaDB: deleted old 'learnings' collection for rebuild")
        except Exception as _del_e:
            logger.debug("ChromaDB delete collection failed (may not exist): %s", _del_e)
        _chroma_collection = None
        coll = _get_chroma_collection()
        count = 0
        try:
            from layla.memory.db import get_recent_learnings
            from layla.memory.db_connection import _conn as _db_conn

            learnings = get_recent_learnings(n=10000)
            for row in learnings:
                # get_recent_learnings yields sqlite3.Row (no .get); normalize to dict so the
                # chroma rebuild doesn't abort and drop every semantic recall to the FTS fallback.
                if not isinstance(row, dict):
                    row = dict(row)
                content = row.get("content") or ""
                if not content.strip():
                    continue
                vec = embed(content)
                meta = {"content": content, "type": row.get("type", "fact")}
                tags = row.get("tags")
                if tags:
                    meta["tags"] = str(tags)
                # P1-4: embed model provenance
                if _current_model_name:
                    meta["embed_model"] = _current_model_name
                uid = str(uuid.uuid4())
                coll.add(ids=[uid], embeddings=[vec.astype(float).tolist()], metadatas=[meta])
                # P1-9: update SQLite embedding_id to match the new UUID
                learning_id = row.get("id")
                if learning_id:
                    try:
                        with _db_conn() as db:
                            db.execute(
                                "UPDATE learnings SET embedding_id = ? WHERE id = ?",
                                (uid, int(learning_id)),
                            )
                            db.commit()
                    except Exception as _upd_e:
                        logger.debug("rebuild: failed to update embedding_id for learning %s: %s", learning_id, _upd_e)
                count += 1
        except Exception as _idx_e:
            logger.warning("rebuild re-index failed: %s", _idx_e)
        logger.info("ChromaDB rebuild complete: %d documents re-indexed", count)
        return {"ok": True, "indexed": count}
    except Exception as e:
        logger.warning("rebuild_collection failed: %s", e)
        return {"ok": False, "error": str(e)}


def _use_chroma() -> bool:
    """Return True if chromadb is importable and available."""
    if (os.environ.get("LAYLA_CHROMA_DISABLED") or "").strip().lower() in ("1", "true", "yes"):
        return False
    try:
        import chromadb  # noqa: F401
        return True
    except ImportError:
        return False


def _vector_enabled() -> bool:
    """True if vector memory should run at all — i.e. not explicitly disabled.

    When chromadb is present we use it; when it is absent (e.g. a CPU box with no C++
    toolchain to build chroma-hnswlib) we transparently fall back to the SQLite+NumPy
    store (REQ-72), so memory/RAG keeps working instead of silently turning off. Set
    LAYLA_CHROMA_DISABLED=1 to turn vector memory off entirely.
    """
    return (os.environ.get("LAYLA_CHROMA_DISABLED") or "").strip().lower() not in ("1", "true", "yes")


def _real_chroma() -> bool:
    """True if the real chromadb package is importable (ignores the disabled flag)."""
    try:
        import chromadb  # noqa: F401
        return True
    except ImportError:
        return False


# ─── Public API ─────────────────────────────────────────────────────────────

def get_embed_model_name() -> str:
    """Return the name of the currently loaded embedding model (P1-4 provenance)."""
    return _current_model_name


def embed(text: str) -> Any:
    """Return a normalized float32 embedding. Results are LRU-cached per text."""
    return np.array(_embed_cached(text), dtype="float32")


def add_vector(vec: np.ndarray, metadata: dict) -> str:
    """Add a vector + metadata to ChromaDB. Returns the document ID."""
    uid = str(uuid.uuid4())
    try:
        coll = _get_chroma_collection()
        meta_flat = {k: (v if isinstance(v, (str, int, float, bool)) else str(v)) for k, v in metadata.items()}
        # P1-4: embed model provenance — record which model produced this vector
        if _current_model_name:
            meta_flat["embed_model"] = _current_model_name
        coll.add(ids=[uid], embeddings=[vec.astype(float).tolist()], metadatas=[meta_flat])
    except Exception as _exc:
        # RE-RAISE (do not swallow + return a fake uid). Returning uid on a failed write made every caller
        # record embedding_id for a vector that does not exist and left needs_reindex=0, so the learning
        # was invisible to recall AND never self-healed. Every caller wraps this in try/except (their
        # needs_reindex / dedup-retry recovery), so raising is what actually triggers that recovery.
        logger.warning("vector_store add_vector failed (write not committed): %s", _exc, exc_info=True)
        raise
    return uid


def patch_learning_metadata(embedding_id: str, updates: dict) -> None:
    """Merge updates into Chroma metadata for a learning vector (e.g. success_score)."""
    if not embedding_id or not updates:
        return
    try:
        coll = _get_chroma_collection()
        got = coll.get(ids=[embedding_id], include=["metadatas", "embeddings", "documents"])
        ids = got.get("ids") or []
        if not ids:
            return
        meta = dict((got.get("metadatas") or [None])[0] or {})
        for k, v in updates.items():
            if isinstance(v, (str, int, float, bool)):
                meta[k] = v
            else:
                meta[k] = str(v)
        emb = (got.get("embeddings") or [None])[0]
        doc = (got.get("documents") or [None])[0]
        if emb is not None:
            coll.upsert(
                ids=[embedding_id],
                embeddings=[emb],
                documents=[doc if doc is not None else meta.get("content", "")],
                metadatas=[meta],
            )
        else:
            coll.update(ids=[embedding_id], metadatas=[meta])
    except Exception as _exc:
        logger.debug("patch_learning_metadata: %s", _exc)


def upsert_vector(doc_id: str, vec: np.ndarray, metadata: dict) -> None:
    """Upsert a vector by id. Used when re-embedding distilled learnings."""
    try:
        coll = _get_chroma_collection()
        meta_flat = {k: (v if isinstance(v, (str, int, float, bool)) else str(v)) for k, v in metadata.items()}
        # P1-4: embed model provenance
        if _current_model_name:
            meta_flat["embed_model"] = _current_model_name
        coll.upsert(ids=[doc_id], embeddings=[vec.astype(float).tolist()], metadatas=[meta_flat])
    except Exception as _exc:
        logger.warning("vector_store:L161: %s", _exc, exc_info=True)


def delete_vectors_by_ids(ids: list[str]) -> None:
    """Remove vectors from ChromaDB by id list."""
    if not ids:
        return
    try:
        coll = _get_chroma_collection()
        coll.delete(ids=ids)
    except Exception as _exc:
        logger.warning("vector_store:L172: %s", _exc, exc_info=True)


_knowledge_collection = None
_knowledge_lock = None

def _get_knowledge_collection():
    global _knowledge_collection, _knowledge_lock
    if _knowledge_collection is not None:
        return _knowledge_collection
    if _knowledge_lock is None:
        import threading as _t

        _knowledge_lock = _t.Lock()
    with _knowledge_lock:
        if _knowledge_collection is not None:
            return _knowledge_collection
        if not _real_chroma():
            from .fallback_store import get_fallback_collection
            _knowledge_collection = get_fallback_collection("knowledge", _chroma_path())
            logger.info("vector_store: chromadb absent — using compiler-free fallback store (knowledge)")
            return _knowledge_collection
        client = chroma_client(_chroma_path())
        _knowledge_collection = client.get_or_create_collection(name="knowledge", metadata={"hnsw:space": "cosine"})
        return _knowledge_collection


def reset_chroma_clients() -> None:
    """Clear cached Chroma client singletons (e.g. after deleting chroma_db during repair)."""
    global _chroma_collection, _knowledge_collection
    _chroma_collection = None
    _knowledge_collection = None


def search_similar(query_vec: np.ndarray, k: int = 5) -> list:
    """Return up to k items from ChromaDB learnings collection. Each item has id (embedding_id), content, type."""
    try:
        coll = _get_chroma_collection()
        if coll.count() == 0:
            return []
        n = min(k, coll.count())
        res = coll.query(
            query_embeddings=[query_vec.astype(float).tolist()],
            n_results=n,
            include=["metadatas"],
        )
        ids = (res.get("ids") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        if not metas:
            return []
        out = []
        for i, meta in enumerate(metas):
            item = dict(meta) if isinstance(meta, dict) else {}
            if i < len(ids):
                item["embedding_id"] = ids[i]
            out.append(item)
        return out
    except Exception as _exc:
        logger.warning("vector_store:L211: %s", _exc, exc_info=True)
    return []


def query_learnings_best_similarity(query: str, *, top_k: int = 5) -> tuple[float, dict[str, Any]] | None:
    """
    Best hit in the learnings collection with cosine similarity derived as (1 - distance),
    matching convention used in get_knowledge_chunks. Read-only; no writes.
    Returns (similarity, metadata_dict) or None if Chroma unavailable, empty, or on error.
    """
    if not _vector_enabled():
        return None
    try:
        coll = _get_chroma_collection()
        if coll.count() == 0:
            return None
        n = min(max(1, int(top_k)), coll.count())
        qvec = embed(query)
        res = coll.query(
            query_embeddings=[qvec.astype(float).tolist()],
            n_results=n,
            include=["metadatas", "distances"],
        )
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0] if res.get("distances") else []
        ids = (res.get("ids") or [[]])[0]
        if not metas:
            return None
        best_i = 0
        best_sim = -1.0
        for i, _meta in enumerate(metas):
            dist = float(dists[i]) if i < len(dists) and dists[i] is not None else None
            sim = (1.0 - dist) if dist is not None else 0.0
            if sim > best_sim:
                best_sim = sim
                best_i = i
        out: dict[str, Any] = dict(metas[best_i]) if isinstance(metas[best_i], dict) else {}
        if best_i < len(ids):
            out["embedding_id"] = ids[best_i]
        return (float(best_sim), out)
    except Exception as _exc:
        logger.debug("query_learnings_best_similarity: %s", _exc)
    return None


# ─── BM25 hybrid search ──────────────────────────────────────────────────────

_bm25_index = None
_bm25_docs: list[dict] = []
_bm25_doc_count: int = -1
_bm25_lock = None


def _get_bm25_index():
    """Lazily build BM25 index over all learnings. Rebuilt when count changes."""
    global _bm25_index, _bm25_docs, _bm25_doc_count, _bm25_lock
    if _bm25_lock is None:
        import threading as _t

        _bm25_lock = _t.Lock()
    try:
        from layla.memory.db import get_recent_learnings
        with _bm25_lock:
            docs = get_recent_learnings(n=2000)
            if len(docs) == _bm25_doc_count and _bm25_index is not None:
                return _bm25_index, _bm25_docs
            from rank_bm25 import BM25Okapi
            tokenized = [d["content"].lower().split() for d in docs]
            _bm25_index = BM25Okapi(tokenized)
            _bm25_docs = docs
            _bm25_doc_count = len(docs)
            return _bm25_index, _bm25_docs
    except Exception:
        return None, []


def _reciprocal_rank_fusion(
    lists: list[list[dict]],
    k: int = 5,
    rrf_k: int = 60,
    weights: list[float] | None = None,
) -> list[dict]:
    """Fuse multiple ranked result lists using Reciprocal Rank Fusion. Optional per-list weights."""
    scores: dict[str, float] = {}
    content_map: dict[str, dict] = {}
    w = weights or []
    for li, ranked_list in enumerate(lists):
        wt = w[li] if li < len(w) else 1.0
        for i, item in enumerate(ranked_list):
            key = (item.get("content") or "")[:120]
            scores[key] = scores.get(key, 0.0) + wt * (1.0 / (rrf_k + i + 1))
            if key not in content_map:
                content_map[key] = item
    sorted_keys = sorted(scores, key=lambda x: scores[x], reverse=True)
    return [content_map[kk] for kk in sorted_keys[:k]]


def retrieval_fusion_mode() -> str:
    """rrf (default) or weighted linear blend — see search_hybrid."""
    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        m = (
            os.environ.get("LAYLA_RETRIEVAL_FUSION")
            or cfg.get("retrieval_fusion")
            or "rrf"
        )
        m = str(m).strip().lower()
        return m if m in ("rrf", "weighted") else "rrf"
    except Exception:
        return "rrf"


def _bm25_norm_map(query: str) -> dict[str, float]:
    """Map learnings content prefix (120 chars) → normalized BM25 score in [0,1]."""
    try:
        bm25, docs = _get_bm25_index()
        if not bm25 or not docs:
            return {}
        scores = bm25.get_scores(query.lower().split())
        if not scores:
            return {}
        mx, mn = max(scores), min(scores)
        span = (mx - mn) if mx != mn else 1.0
        out: dict[str, float] = {}
        for i, d in enumerate(docs):
            if i >= len(scores):
                break
            key = (d.get("content") or "")[:120]
            val = (scores[i] - mn) / span if span else 1.0
            out[key] = max(0.0, min(1.0, float(val)))
        return out
    except Exception:
        return {}


def _vector_candidates_with_distances(query_vec: np.ndarray, k: int) -> list[dict]:
    """Dense retrieval with cosine distances for weighted fusion."""
    try:
        coll = _get_chroma_collection()
        if coll.count() == 0:
            return []
        n = min(max(k, 1), coll.count())
        res = coll.query(
            query_embeddings=[query_vec.astype(float).tolist()],
            n_results=n,
            include=["metadatas", "distances"],
        )
        ids = (res.get("ids") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        out: list[dict] = []
        for i, meta in enumerate(metas):
            item = dict(meta) if isinstance(meta, dict) else {}
            if i < len(ids):
                item["embedding_id"] = ids[i]
            if i < len(dists) and dists[i] is not None:
                item["_distance"] = float(dists[i])
            out.append(item)
        return out
    except Exception as _exc:
        logger.debug("vector_candidates_with_distances: %s", _exc)
        return []


def _search_hybrid_weighted(query: str, k: int, *, coding_boost: bool = False) -> list[dict]:
    """
    Linear fusion: w_e * emb_sim + w_k * bm25 + w_r * recency + w_s * success_proxy.
    success_proxy uses adjusted_confidence from SQLite when available.
    """
    import math

    from layla.memory.db import get_learnings_by_embedding_ids
    from layla.time_utils import utcnow

    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        w_e = float(cfg.get("retrieval_weighted_w_emb", 0.6))
        w_k = float(cfg.get("retrieval_weighted_w_kw", 0.2))
        w_r = float(cfg.get("retrieval_weighted_w_recency", 0.1))
        w_s = float(cfg.get("retrieval_weighted_w_success", 0.1))
        if coding_boost:
            w_k *= float(cfg.get("retrieval_hybrid_coding_bm25_boost", 1.25))
        s = abs(w_e) + abs(w_k) + abs(w_r) + abs(w_s)
        if s > 0:
            w_e, w_k, w_r, w_s = w_e / s, w_k / s, w_r / s, w_s / s
    except Exception:
        w_e, w_k, w_r, w_s = 0.6, 0.2, 0.1, 0.1

    fetch_n = max(k * 12, 24)
    query_vec = embed(query)
    candidates = _vector_candidates_with_distances(query_vec, fetch_n)
    if not candidates:
        return []
    bm_map = _bm25_norm_map(query)
    emb_ids = [c.get("embedding_id") for c in candidates if c.get("embedding_id")]
    conf_map = get_learnings_by_embedding_ids([str(e) for e in emb_ids if e]) if emb_ids else {}

    def _recency_norm(created: str) -> float:
        if not created:
            return 0.5
        try:
            from datetime import datetime, timezone

            dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
            dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
            age_days = (utcnow() - dt_utc).total_seconds() / 86400.0
            return float(math.exp(-age_days / 90.0))
        except Exception:
            return 0.5

    scored: list[tuple[float, dict]] = []
    for c in candidates:
        dist = c.pop("_distance", None)
        if dist is not None:
            emb_sim = max(0.0, min(1.0, 1.0 - float(dist)))
        else:
            emb_sim = 0.5
        content = (c.get("content") or "")[:120]
        kw = bm_map.get(content, 0.0)
        eid = c.get("embedding_id")
        row = conf_map.get(str(eid), {}) if eid else {}
        created = str(c.get("created_at") or row.get("created_at") or "")
        rec_d = _recency_norm(created)
        succ = row.get("adjusted_confidence")
        if succ is None:
            try:
                meta_ss = c.get("success_score")
                if meta_ss is not None:
                    succ = float(meta_ss)
            except Exception:
                succ = None
        if succ is None:
            succ = 0.5
        else:
            succ = max(0.0, min(1.0, float(succ)))
        total = w_e * emb_sim + w_k * kw + w_r * rec_d + w_s * succ
        scored.append((total, c))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:k]]


def search_hybrid(query: str, k: int = 5, *, coding_boost: bool = False) -> list[dict]:
    """Hybrid search without Layla's own reflection rows. The SQL/BM25 side already excluded them; the vector side
    did not, so live (Qwen4) "Recall what you remember about aluminum" listed "Reflection (Recall what you remember
    about aluminum.): Worked: ..." rows instead of memories."""
    from layla.memory.internal_rows import is_internal_learning

    found = _search_hybrid_all(query, k * 2 + 4, coding_boost=coding_boost) if k > 0 else []
    return [r for r in found if not is_internal_learning(r)][:k]


def _search_hybrid_all(query: str, k: int = 5, *, coding_boost: bool = False) -> list[dict]:
    """
    Hybrid BM25 + dense vector search fused via Reciprocal Rank Fusion.
    BM25 catches exact keyword/code matches; vector catches semantic similarity.
    Falls back gracefully to pure vector search if BM25 index is unavailable.
    coding_boost: when True, up-weight BM25 (exact tokens / symbols) via config.
    """
    if retrieval_fusion_mode() == "weighted":
        return _search_hybrid_weighted(query, k, coding_boost=coding_boost)

    wv, wb = 1.0, 1.0
    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        wv = float(cfg.get("retrieval_hybrid_vector_weight", 1.0))
        wb = float(cfg.get("retrieval_hybrid_bm25_weight", 1.0))
        if coding_boost:
            wb *= float(cfg.get("retrieval_hybrid_coding_bm25_boost", 1.25))
    except Exception as _exc:
        logger.debug("vector_store:L278: %s", _exc, exc_info=False)
    query_vec = embed(query)
    vector_results = search_similar(query_vec, k=k * 3)

    bm25_results: list[dict] = []
    try:
        bm25, docs = _get_bm25_index()
        if bm25 and docs:
            scores = bm25.get_scores(query.lower().split())
            top_idx = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[: k * 3]
            bm25_results = [docs[i] for i in top_idx if scores[i] > 0]
    except Exception as _exc:
        logger.warning("vector_store:L290: %s", _exc, exc_info=True)

    if not bm25_results:
        return vector_results[:k]
    return _reciprocal_rank_fusion([vector_results, bm25_results], k=k, weights=[wv, wb])


# ─── Cross-encoder reranking ─────────────────────────────────────────────────

# BL-027: cross-encoder + MMR reranking split into vector_store_rerank.py (re-exported).
from layla.memory.vector_store_rerank import (  # noqa: E402,F401
    _get_bge_cross_encoder,
    _get_cross_encoder,
    mmr_rerank,
    rerank,
)

# ─── HyDE — Hypothetical Document Embeddings ─────────────────────────────────

def search_with_hyde(query: str, k: int = 5, fallback: bool = True) -> list[dict]:
    """
    HyDE: generate a short hypothetical answer, embed it, search with that vector.
    Dramatically improves recall when query phrasing doesn't match document language.
    Falls back to standard dense search if LLM is unavailable or too slow.
    """
    # Nothing to search, nothing to generate: live, every turn on a fresh install paid this extra model call
    # (a 120-token reply) for a vector store with no rows. And ask about the operator's words, not the
    # "[Active workspace: <path>]" line in front of them.
    try:
        if not _vector_enabled() or _get_chroma_collection().count() == 0:
            return search_similar(embed(query), k=k) if fallback and _vector_enabled() else []
        from services.prompts.prompt_optimizer import strip_enrichment_prefix

        query = strip_enrichment_prefix(query) or query
    except Exception as _exc:
        logger.debug("hyde precheck: %s", _exc)
    try:
        from services.llm.llm_gateway import run_completion
        hyp_prompt = (
            f"Write a concise, factual 2-3 sentence answer to this question. "
            f"Be specific and technical if relevant.\n\nQuestion: {query}"
        )
        result = run_completion(hyp_prompt, max_tokens=120, temperature=0.0)
        if isinstance(result, dict):
            hyp = ((result.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        else:
            hyp = ""
        if hyp and len(hyp.strip()) > 20:
            hyde_vec = embed(hyp.strip())
            results = search_similar(hyde_vec, k=k * 2)
            if results:
                # Fuse with original query results for robustness
                orig = search_similar(embed(query), k=k * 2)
                return _reciprocal_rank_fusion([results, orig], k=k)
    except Exception as _exc:
        logger.debug("vector_store:L436: %s", _exc, exc_info=False)
    if fallback:
        return search_similar(embed(query), k=k)
    return []


# ─── Parent-document retrieval ────────────────────────────────────────────────

def get_knowledge_chunks_with_parent(
    query: str,
    k: int = 5,
    *,
    aspect_id: str = "",
    project_domains: list[str] | None = None,
) -> list[dict]:
    """
    Retrieve knowledge chunks and enrich with surrounding parent document context.
    Each chunk's metadata carries a 'source' field; we load the full source file
    and return the surrounding paragraph (up to 1200 chars) around the matched chunk.
    """

       # Get initial chunks from standard search
    try:
        chunks = get_knowledge_chunks_with_sources(
            query, k=k * 2, aspect_id=aspect_id, project_domains=project_domains
        )
    except Exception:
        chunks = []

    enriched = []
    seen_sources: dict[str, str] = {}

    for chunk in chunks[:k]:
        source = chunk.get("source", "")
        text = chunk.get("text", "")
        if not source or not text:
            enriched.append(chunk)
            continue
        # Try to read the parent file
        if source not in seen_sources:
            try:
                # Look up path relative to knowledge/ dir
                from runtime_safety import knowledge_dir as _knowledge_root
                full_path = _knowledge_root() / source
                if full_path.exists():
                    seen_sources[source] = full_path.read_text(encoding="utf-8", errors="replace")
                else:
                    seen_sources[source] = ""
            except Exception:
                seen_sources[source] = ""
        parent_text = seen_sources.get(source, "")
        if parent_text and text in parent_text:
            # Find chunk in parent, extract ±600 chars of surrounding context
            idx = parent_text.find(text)
            start = max(0, idx - 400)
            end = min(len(parent_text), idx + len(text) + 400)
            extended = parent_text[start:end].strip()
            enriched.append({**chunk, "text": extended})
        else:
            enriched.append(chunk)

    return enriched


# ─── Full search pipeline: hybrid → rerank → parent context ──────────────────

def _apply_confidence_recency_boost(items: list[dict], k: int) -> list[dict]:
    """
    Re-rank by combined score: semantic order + recency + confidence.
    Items with adjusted_confidence (from BM25) or looked-up confidence (from DB) get boosted.
    """
    if not items:
        return items[:k]
    import math

    from layla.memory.db import get_learnings_by_embedding_ids
    from layla.time_utils import utcnow

    # Collect embedding_ids for DB lookup
    emb_ids = [it.get("embedding_id") for it in items if it.get("embedding_id")]
    conf_map = get_learnings_by_embedding_ids(emb_ids) if emb_ids else {}

    def score(i: int, item: dict) -> float:
        base = 1.0 / (i + 1)  # semantic rank (first = best)
        conf = item.get("adjusted_confidence")
        if conf is None and item.get("embedding_id"):
            row = conf_map.get(item["embedding_id"], {})
            conf = row.get("adjusted_confidence", 0.5)
        if conf is None:
            conf = 0.5
        created = item.get("created_at", "")
        recency = 1.0
        if created:
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
                age_days = (utcnow() - dt_utc).total_seconds() / 86400.0
                recency = math.exp(-age_days / 90.0)
            except Exception as _exc:
                logger.debug("vector_store:L529: %s", _exc, exc_info=False)
        return base * 0.6 + conf * 0.2 + recency * 0.2

    scored = [(score(i, it), it) for i, it in enumerate(items)]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [it for _, it in scored[:k]]


def _apply_domain_keyword_boost(items: list[dict], domain_keywords: list[str], k: int) -> list[dict]:
    """
    Post-retrieval domain relevance boost for the active aspect's expertise.

    Results whose content contains domain keywords get a score uplift,
    promoting domain-relevant memories when an aspect is active. The boost
    can promote items up 1-2 positions but won't completely override the
    original semantic ranking. Uses a flatter base curve so the boost
    meaningfully affects ordering.
    """
    if not items or not domain_keywords:
        return items[:k]
    # Normalise keywords for matching
    kw_lower = [kw.lower().strip() for kw in domain_keywords if kw.strip()]
    if not kw_lower:
        return items[:k]

    def domain_score(item: dict) -> float:
        content = (item.get("content") or "").lower()
        if not content:
            return 0.0
        hits = sum(1 for kw in kw_lower if kw in content)
        if hits == 0:
            return 0.0
        # Diminishing returns: first match = 0.15, second = +0.10, third+ = +0.05 each
        score = min(0.15 + max(0, hits - 1) * 0.10, 0.40)
        return score

    # Re-score: flatter base rank (so domain boost can actually promote items 1-2 positions)
    # Linear decay: position 0 = 1.0, position 1 = 0.92, position 2 = 0.84, etc.
    scored = []
    for i, item in enumerate(items):
        base = max(0.1, 1.0 - i * 0.08)  # flatter than 1/(i+1); floor at 0.1
        boost = domain_score(item)
        scored.append((base + boost, item))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [it for _, it in scored[:k]]


def search_memories_full(
    query: str,
    k: int = 5,
    use_rerank: bool = True,
    use_confidence_boost: bool = True,
    use_mmr: bool = False,
    cross_encoder_limit: int | None = None,
    coding_boost: bool = False,
    use_hyde: bool | None = None,
    domain_boost_keywords: list[str] | None = None,
) -> list[dict]:
    """
    Two-stage retrieval pipeline:
      1. Vector + BM25 + FTS5 → top 20
      2. Light rerank (MMR or take top 10) → top 10
      3. Cross-encoder (only on small candidate set) → top k
      4. Confidence + recency boost
      5. Domain keyword boost (optional, from active aspect expertise)
    cross_encoder_limit: max candidates to run cross-encoder on (config: retrieval_cross_encoder_limit).
    domain_boost_keywords: optional list of domain terms from the active aspect; results matching
      these terms get a small score uplift to surface domain-relevant memories.
    """
    if k <= 0 or not query or not query.strip():
        return []
    # Resolve cross_encoder_limit from config if not passed
    cfg_local: dict = {}
    if cross_encoder_limit is None:
        try:
            import runtime_safety
            cfg_local = runtime_safety.load_config()
            cross_encoder_limit = int(cfg_local.get("retrieval_cross_encoder_limit", 10))
        except Exception:
            cross_encoder_limit = 10

    if use_hyde is None:
        try:
            import runtime_safety
            cfg_local = cfg_local or runtime_safety.load_config()
            use_hyde = bool(cfg_local.get("hyde_enabled", False))
        except Exception:
            use_hyde = False

    # Step 1: hybrid vector + BM25 → top 20
    results = search_hybrid(query, k=20, coding_boost=coding_boost)
    if use_hyde:
        try:
            hyde_hits = search_with_hyde(query, k=15, fallback=True)
            if hyde_hits:
                results = _reciprocal_rank_fusion([results, hyde_hits], k=20)
        except Exception as _exc:
            logger.debug("vector_store:L581: %s", _exc, exc_info=False)

    # Step 2: merge FTS5 keyword results
    try:
        from layla.memory.db import search_learnings_fts
        fts_hits = search_learnings_fts(query, n=20)
        if fts_hits:
            results = _reciprocal_rank_fusion([results, fts_hits], k=20)
    except Exception as _exc:
        logger.debug("vector_store:L590: %s", _exc, exc_info=False)
    # HyDE and FTS hits join after search_hybrid's filter: drop Layla's own reflection rows here too (live, one
    # still came back at #7 of "What do you know about fixture plate?").
    from layla.memory.internal_rows import is_internal_learning

    results = [r for r in results if not is_internal_learning(r)]

    # Step 2b: light rerank → top 10 (reduce before expensive cross-encoder)
    light_k = min(cross_encoder_limit, 10)
    if use_mmr and len(results) > light_k:
        try:
            results = mmr_rerank(query, results, k=light_k, lambda_=0.7)
        except Exception:
            results = results[:light_k]
    else:
        results = results[:light_k]

    # Step 3: cross-encoder only on small candidate set
    if use_rerank and results:
        results = rerank(query, results, k=k)
    else:
        results = results[:k]

    # Step 4: confidence + recency boost (skip if weighted fusion already blended recency/success)
    if use_confidence_boost and results and retrieval_fusion_mode() != "weighted":
        results = _apply_confidence_recency_boost(results, k)

    # Step 5: domain keyword boost — small score uplift for results matching active aspect's domains
    if domain_boost_keywords and results:
        results = _apply_domain_keyword_boost(results, domain_boost_keywords, k)
    return results


def _read_pdf_text(path: Path) -> str:
    """Extract text from a PDF file. Returns '' if pypdf not available or on error."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        parts = []
        for page in reader.pages[:50]:
            t = page.extract_text()
            if t:
                parts.append(t)
        return "\n\n".join(parts) if parts else ""
    except Exception:
        return ""


def index_knowledge_docs(knowledge_dir: Path) -> None:
    """Chunk and index all .md, .txt, and .pdf under knowledge_dir into the 'knowledge' collection.

    Works with OR without chromadb: when chromadb is absent it indexes into the compiler-free
    SQLite+NumPy fallback store (verified: full knowledge base becomes semantically searchable on a
    default install). Only truly no-op if vector memory is disabled (LAYLA_CHROMA_DISABLED=1).
    Supports optional front matter: ---\\npriority: core|support|flavor\\ndomain: coding|personality|research\\n---
    If missing, priority=support. Excludes paths containing .identity (Lilith-only).
    Incremental: avoids duplication and preserves unchanged embeddings via content_hash."""
    global _knowledge_fingerprint
    if not _vector_enabled():
        return
    try:
        coll = _get_knowledge_collection()

        # A stored vector is only valid for the embedder that produced it. Namespace the
        # per-chunk content_hash by the active embedder's identity + dim so that swapping
        # models (e.g. 384d MiniLM -> 768d nomic) re-embeds every chunk instead of leaving
        # stale-dim rows the query layer would silently filter out, making the whole KB
        # appear empty (ST-1). Warm the embedder first so the globals are populated.
        try:
            _get_embedder()
        except Exception as _exc:
            logger.debug("vector_store:embed-warm: %s", _exc, exc_info=False)
        _embed_tag = f"{_current_model_name or 'unknown'}:{_embedder_dim}"

        # Existing hashes for dedupe / no-op updates
        existing_hash: dict[str, str] = {}
        existing_ids: set[str] = set()
        try:
            got = coll.get(include=["metadatas"])
            ids = got.get("ids") or []
            metas = got.get("metadatas") or []
            for i, cid in enumerate(ids):
                existing_ids.add(cid)
                m = metas[i] if i < len(metas) else {}
                if isinstance(m, dict) and m.get("content_hash"):
                    existing_hash[cid] = str(m.get("content_hash"))
        except Exception as _exc:
            logger.debug("vector_store:L653: %s", _exc, exc_info=False)

        # Preset scoping (v1.7.5): only index docs from enabled packs. Disabled-pack chunks then
        # fall out of new_ids and are pruned below, so toggling a pack off actually removes it from
        # search. Default (nothing configured) -> _enabled is None -> index everything.
        _enabled = None
        _is_enabled = None
        try:
            import runtime_safety as _rs

            from .knowledge_packs import is_doc_enabled, resolve_enabled_packs

            _enabled = resolve_enabled_packs(_rs.load_config())
            _is_enabled = is_doc_enabled
        except Exception:
            _is_enabled = None
        chunks: list[tuple[str, str, dict]] = []
        for ext in ("*.md", "*.txt", "*.pdf"):
            for f in sorted(knowledge_dir.rglob(ext)):
                if ".identity" in str(f):
                    continue
                if _is_enabled is not None and not _is_enabled(f, _enabled):
                    continue
                try:
                    if f.suffix.lower() == ".pdf":
                        text = _read_pdf_text(f)
                        fm = {"priority": "support", "domain": "", "aspects": [], "difficulty": "", "related": []}
                    else:
                        text = f.read_text(encoding="utf-8", errors="replace")
                        fm = _parse_knowledge_front_matter(text)
                        if text.strip().startswith("---"):
                            end = text.find("\n---", 3)
                            text = text[end + 4:].strip() if end >= 0 else text
                    for i, part in enumerate(_chunk_text(text, max_chars=600)):
                        part = (part or "").strip()
                        if not part:
                            continue
                        source = str(f.relative_to(knowledge_dir)).replace("\\", "/")
                        chunk_id = f"{source}_{i}"
                        content_hash = hashlib.sha1(
                            (_embed_tag + "\x00" + part).encode("utf-8", errors="ignore")
                        ).hexdigest()
                        aspects = fm.get("aspects") if isinstance(fm, dict) else []
                        if isinstance(aspects, str):
                            aspects = [a.strip() for a in aspects.split(",") if a.strip()]
                        if not isinstance(aspects, list):
                            aspects = []
                        aspects_str = ",".join(str(a).strip().lower() for a in aspects if str(a).strip())[:200]
                        related = fm.get("related") if isinstance(fm, dict) else []
                        if isinstance(related, str):
                            related = [a.strip() for a in related.split(",") if a.strip()]
                        if not isinstance(related, list):
                            related = []
                        related_str = ",".join(str(a).strip() for a in related if str(a).strip())[:300]
                        meta = {
                            "priority": str((fm.get("priority") if isinstance(fm, dict) else "") or "support"),
                            "domain": str((fm.get("domain") if isinstance(fm, dict) else "") or "") or "general",
                            "aspects": aspects_str,
                            "difficulty": str((fm.get("difficulty") if isinstance(fm, dict) else "") or "")[:40],
                            "related": related_str,
                            "source": source,
                            "chunk_index": i,
                            "content_hash": content_hash,
                        }
                        chunks.append((chunk_id, part, meta))
                except Exception as _e:
                    try:
                        rel = str(f.relative_to(knowledge_dir)).replace("\\", "/")
                    except Exception:
                        rel = str(f)
                    logger.warning("knowledge index skipped file %s: %s", rel, _e)
                    continue
        if not chunks:
            return

        new_ids = {c[0] for c in chunks}
        # Remove stale ids (deleted/renamed files or reduced chunk counts)
        stale = list(existing_ids - new_ids) if existing_ids else []
        if stale:
            try:
                coll.delete(ids=stale)
            except Exception as _exc:
                logger.debug("vector_store:L697: %s", _exc, exc_info=False)

        # Upsert changed/new chunks only
        upsert = [c for c in chunks if existing_hash.get(c[0]) != c[2].get("content_hash")]
        if not upsert:
            return
        ids = [c[0] for c in upsert]
        documents = [c[1] for c in upsert]
        metadatas = [c[2] for c in upsert]
        embs_list = embed_batch(documents)
        import numpy as _np
        embs = _np.array(embs_list).astype("float32")
        if hasattr(coll, "upsert"):
            coll.upsert(ids=ids, embeddings=embs.tolist(), documents=documents, metadatas=metadatas)
        else:
            try:
                coll.delete(ids=ids)
            except Exception as _exc:
                logger.debug("vector_store:L715: %s", _exc, exc_info=False)
            coll.add(ids=ids, embeddings=embs.tolist(), documents=documents, metadatas=metadatas)
        # Mark as up-to-date so the next request doesn't immediately reindex again.
        try:
            _knowledge_fingerprint = _knowledge_dir_fingerprint(knowledge_dir)
        except Exception as _exc:
            logger.debug("vector_store:L721: %s", _exc, exc_info=False)
    except Exception as _exc:
        logger.debug("vector_store:L723: %s", _exc, exc_info=False)


def _parse_knowledge_front_matter(text: str) -> dict[str, object]:
    """
    Parse optional YAML-ish front matter (single-level key:value lines; no nesting).
    Supported keys:
      - priority: core|support|flavor
      - domain: short string
      - aspects: comma-separated aspect ids
      - difficulty: beginner|intermediate|advanced
      - related: comma-separated doc names/paths
    """
    out: dict[str, object] = {"priority": "support", "domain": "", "aspects": [], "difficulty": "", "related": []}
    if not (text or "").strip().startswith("---"):
        return out
    try:
        first = (text or "").split("\n")
        if first[0].strip() != "---":
            return out
        i = 1
        while i < len(first):
            line = first[i].strip()
            if line == "---":
                break
            if ":" in line:
                key, _, val = line.partition(":")
                key = key.strip().lower()
                raw_val = val.strip()
                val_l = raw_val.lower()
                if key == "priority" and val_l in ("core", "support", "flavor"):
                    out["priority"] = val_l
                elif key == "domain":
                    out["domain"] = val_l[:100]
                elif key in ("aspects", "aspect"):
                    # Pack docs and the per-aspect docs say "aspect:" (singular). Only "aspects:" was read, so
                    # those were never tied to their aspect and got no aspect boost in retrieval.
                    parts = [p.split("#", 1)[0].strip().lower() for p in raw_val.split(",") if p.strip()]
                    out["aspects"] = [p for p in parts if p and p != '""'][:20]
                elif key == "difficulty" and val_l in ("beginner", "intermediate", "advanced"):
                    out["difficulty"] = val_l
                elif key == "related":
                    parts = [p.strip() for p in raw_val.split(",") if p.strip()]
                    out["related"] = parts[:30]
            i += 1
    except Exception as _exc:
        logger.debug("vector_store:L750: %s", _exc, exc_info=False)
    return out


def _knowledge_dir_fingerprint(knowledge_dir: Path) -> str:
    """Cheap fingerprint for change detection. Excludes paths containing .identity."""
    h = hashlib.sha1()
    # Fold the active embedder identity in so a model swap (different dim) flips the
    # fingerprint and forces a refresh even when no file changed (ST-1).
    h.update(f"{_current_model_name}:{_embedder_dim}".encode("utf-8", errors="ignore"))
    try:
        for ext in ("*.md", "*.txt", "*.pdf"):
            for f in sorted(knowledge_dir.rglob(ext)):
                if ".identity" in str(f):
                    continue
                try:
                    st = f.stat()
                    rel = str(f.relative_to(knowledge_dir)).replace("\\", "/")
                    h.update(rel.encode("utf-8", errors="ignore"))
                    h.update(str(int(st.st_mtime)).encode("utf-8"))
                    h.update(str(int(st.st_size)).encode("utf-8"))
                except Exception:
                    continue
    except Exception as _exc:
        logger.debug("vector_store:L771: %s", _exc, exc_info=False)
    return h.hexdigest()


def refresh_knowledge_if_changed(knowledge_dir: Path, min_interval_s: float = 30.0) -> bool:
    """
    Conditional refresh: if knowledge/ changed, update the Chroma knowledge index.
    - Debounced (min_interval_s)
    - Preserves existing unchanged embeddings via content_hash
    - Avoids duplicate chunks via deterministic ids
    """
    global _knowledge_fingerprint, _knowledge_last_check_ts
    now = time.time()
    if (now - _knowledge_last_check_ts) < float(min_interval_s):
        return False
    _knowledge_last_check_ts = now
    fp = _knowledge_dir_fingerprint(knowledge_dir)
    if fp and fp != _knowledge_fingerprint:
        index_knowledge_docs(knowledge_dir)
        # Recompute AFTER indexing rather than storing the pre-index `fp`: the fingerprint folds in
        # the embedder identity, and index_knowledge_docs warms the embedder, so `fp` computed above
        # may carry the cold-start default identity. Storing that stale value would make the next
        # cycle's (now-warm) fingerprint mismatch and trigger a spurious no-op reindex (ST-1).
        _knowledge_fingerprint = _knowledge_dir_fingerprint(knowledge_dir)
        return True
    return False


def _chunk_text(text: str, max_chars: int = 600) -> list:
    """Overlap-aware chunking via langchain-text-splitters, with plain fallback."""
    try:
        from langchain_text_splitters import RecursiveCharacterTextSplitter
        splitter = RecursiveCharacterTextSplitter(chunk_size=max_chars, chunk_overlap=100)
        return [c for c in splitter.split_text(text) if c.strip()]
    except Exception:
        # Fallback: paragraph-aware hard split
        out = []
        for para in text.split("\n\n"):
            para = para.strip()
            if not para:
                continue
            if len(para) <= max_chars:
                out.append(para)
            else:
                for i in range(0, len(para), max_chars):
                    out.append(para[i: i + max_chars])
        return out


_PRIORITY_ORDER = {"core": 0, "support": 1, "flavor": 2}


def get_knowledge_chunks(query: str, k: int = 5, *, aspect_id: str = "") -> list:
    """Return up to k text chunks from the knowledge collection most relevant to query. [] if not use_chroma.
    Retrieval priority: core > support > flavor (chunks with same relevance sorted by this)."""
    if not _vector_enabled():
        return []
    try:
        coll = _get_knowledge_collection()
        if coll.count() == 0:
            return []
        n_fetch = min(max(k * 3, k), coll.count())
        qvec = embed(query)
        res = coll.query(
            query_embeddings=[qvec.astype(float).tolist()],
            n_results=n_fetch,
            include=["documents", "metadatas", "distances"],
        )
        if not res or not res.get("documents") or not res["documents"][0]:
            return []
        docs = res["documents"][0]
        metas = (res.get("metadatas") or [[]])[0] if res.get("metadatas") else []
        dists = (res.get("distances") or [[]])[0] if res.get("distances") else []
        if not metas or len(metas) != len(docs):
            return list(docs)[:k]
        asp = (aspect_id or "").strip().lower()
        combined = []
        for i in range(len(docs)):
            meta = metas[i] if i < len(metas) else {}
            dist = float(dists[i]) if i < len(dists) and dists[i] is not None else None
            sim = (1.0 - dist) if (dist is not None) else (1.0 / (1.0 + i))
            pr = _PRIORITY_ORDER.get((str(meta.get("priority") or "support")).lower(), 1) if isinstance(meta, dict) else 1
            score = sim - (0.03 * pr)
            if asp and isinstance(meta, dict):
                m_asp = str(meta.get("aspects") or "").lower()
                if m_asp and (asp in [a.strip() for a in m_asp.split(",") if a.strip()]):
                    score *= 1.3
            combined.append((score, docs[i], meta))
        combined.sort(key=lambda x: x[0], reverse=True)
        return [c[1] for c in combined[:k]]
    except Exception:
        return []


def get_knowledge_chunks_with_sources(
    query: str,
    k: int = 5,
    *,
    aspect_id: str = "",
    project_domains: list[str] | None = None,
) -> list[dict]:
    """Return up to k chunks with text and source for RAG citation (Chroma or fallback store).
    Applies a relevance floor (knowledge_min_similarity, default 0.40) so only on-topic chunks return.
    [] if vector memory is disabled. Each item: {"text": str, "source": str} (source = path rel to knowledge/)."""
    if not _vector_enabled():
        return []
    try:
        coll = _get_knowledge_collection()
        if coll.count() == 0:
            return []
        n_fetch = min(max(k * 3, k), coll.count())
        qvec = embed(query)
        res = coll.query(
            query_embeddings=[qvec.astype(float).tolist()],
            n_results=n_fetch,
            include=["documents", "metadatas", "distances"],
        )
        if not res or not res.get("documents") or not res["documents"][0]:
            return []
        docs = res["documents"][0]
        metas = (res.get("metadatas") or [[]])[0] if res.get("metadatas") else []
        dists = (res.get("distances") or [[]])[0] if res.get("distances") else []
        if not metas or len(metas) != len(docs):
            return [{"text": d, "source": ""} for d in docs[:k]]
        asp = (aspect_id or "").strip().lower()
        dom_hints = [d.strip().lower() for d in (project_domains or []) if str(d).strip()]
        dom_boost = 1.15
        min_sim = 0.40  # relevance floor: below this a chunk is noise, not knowledge (measured on model2vec)
        try:
            import runtime_safety

            _cfg = runtime_safety.load_config()
            dom_boost = float(_cfg.get("knowledge_retrieval_domain_boost", 1.15))
            min_sim = float(_cfg.get("knowledge_min_similarity", 0.40))
        except Exception:
            pass
        combined = []
        for i in range(len(docs)):
            meta = metas[i] if i < len(metas) else {}
            dist = float(dists[i]) if i < len(dists) and dists[i] is not None else None
            sim = (1.0 - dist) if (dist is not None) else (1.0 / (1.0 + i))
            # Relevance gate: with a real cosine distance, drop chunks below the floor so
            # broadening WHEN we retrieve never injects off-topic docs into the prompt.
            if dist is not None and sim < min_sim:
                continue
            pr = _PRIORITY_ORDER.get((str(meta.get("priority") or "support")).lower(), 1) if isinstance(meta, dict) else 1
            score = sim - (0.03 * pr)
            if asp and isinstance(meta, dict):
                m_asp = str(meta.get("aspects") or "").lower()
                if m_asp and (asp in [a.strip() for a in m_asp.split(",") if a.strip()]):
                    score *= 1.3
            if dom_hints and isinstance(meta, dict):
                m_dom = str(meta.get("domain") or "").lower()
                if m_dom and any(h in m_dom or m_dom in h for h in dom_hints):
                    score *= dom_boost
            combined.append((score, docs[i], meta))
        combined.sort(key=lambda x: x[0], reverse=True)
        out = []
        for _score, doc, meta in combined[:k]:
            source = (meta.get("source") or "").strip() or "unknown"
            out.append({"text": doc, "source": source})
        return out
    except Exception:
        return []
