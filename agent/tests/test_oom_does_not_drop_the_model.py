"""Running out of memory must not throw away the loaded model.

Live 2026-12-15 (jinx-20b in-process): numpy failed "Unable to allocate 786. MiB for an array with shape
(1024, 201088)". The KV-corruption check matched the word "shape", dropped the working Llama instance and the
retry reloaded 12 GB into the same memory pressure: "Failed to load model" for ~25 s, three turns answered
"Model error: the LLM could not be loaded". A real corrupted-KV error ("could not broadcast") still rebuilds.
"""
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _numpy_oom() -> BaseException:
    try:
        from numpy._core._exceptions import _ArrayMemoryError
    except ImportError:  # numpy < 2
        from numpy.core._exceptions import _ArrayMemoryError
    e = _ArrayMemoryError((1024, 201088), np.dtype("float32"))
    assert "shape" in str(e) and "Unable to allocate" in str(e), f"PROBE BROKEN: not the live message: {e}"
    return e


class _Llm:
    def __init__(self, exc):
        self.exc = exc

    def create_completion(self, *a, **k):
        raise self.exc


@pytest.mark.parametrize("exc,rebuilds", [
    (_numpy_oom(), False),
    (ValueError("could not broadcast input array from shape (4096,) into shape (2048,)"), True),
])
def test_only_a_corrupted_cache_rebuilds_the_model(monkeypatch, exc, rebuilds):
    import services.llm.inference_router as ir
    import services.llm.llm_gateway as gw

    dropped = []
    monkeypatch.setattr(gw, "invalidate_llm_cache", lambda **k: dropped.append(1))
    with pytest.raises(type(exc)):
        ir.run_completion_llama_cpp({"llm_local_timeout_seconds": 30}, "hi", 8, 0.1, 0.9, 1.1, 40, [], False,
                                    lambda: _Llm(exc), threading.Lock())
    assert bool(dropped) is rebuilds, (
        f"{type(exc).__name__}: model dropped={bool(dropped)}, expected {rebuilds} - "
        + ("an out-of-memory error threw away the working model" if not rebuilds else "corruption not fenced"))
