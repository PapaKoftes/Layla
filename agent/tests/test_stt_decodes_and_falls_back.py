"""Voice input transcribes on a fresh install and on a CUDA-13 GPU box.

Live (TTS -> STT round trip): every transcription returned ''. First faster-whisper's own decoder called
av.open(..., metadata_errors=...), which PyAV 19 rejects; then device "auto" chose CUDA and ctranslate2 could
not load cublas64_12.dll on a CUDA 13 machine.
"""
import io
import sys
import wave
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _wav_bytes(rate=24000, seconds=0.5):
    import math
    import struct

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(rate * seconds)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(n)))
    return buf.getvalue()


def test_audio_is_decoded_to_16k_mono_samples_without_the_models_decoder():
    pytest.importorskip("av")
    from services.infrastructure.stt import _decode_16k_mono

    samples = _decode_16k_mono(_wav_bytes(rate=24000, seconds=0.5))
    assert samples is not None and samples.dtype.name == "float32"
    assert 7000 <= len(samples) <= 9000, len(samples)  # 0.5 s at 16 kHz


def test_transcribe_bytes_hands_the_model_decoded_samples(monkeypatch):
    pytest.importorskip("av")
    from services.infrastructure import stt

    seen = {}

    class _Seg:
        text = " hello "

    class _Model:
        def transcribe(self, audio, **kw):
            seen["type"] = type(audio).__name__
            return iter([_Seg()]), type("I", (), {"language": "en"})()

    monkeypatch.setattr(stt, "_get_model", lambda: _Model())
    assert stt.transcribe_bytes(_wav_bytes()) == "hello"
    assert seen["type"] == "ndarray", seen


def test_missing_cuda_runtime_falls_back_to_cpu(monkeypatch):
    fw = pytest.importorskip("faster_whisper")
    from services.infrastructure import stt

    class _Seg:
        text = "ok"

    def _lazy_cuda_failure():
        raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
        yield  # pragma: no cover

    class _Gpu:
        def transcribe(self, audio, **kw):
            return _lazy_cuda_failure(), None

    made = []

    class _Cpu:
        def __init__(self, size, device, compute_type):
            made.append(device)

        def transcribe(self, audio, **kw):
            return iter([_Seg()]), type("I", (), {"language": "en"})()

    monkeypatch.setattr(fw, "WhisperModel", _Cpu)
    monkeypatch.setattr(stt, "_model", None)
    segs, _ = stt._transcribe(_Gpu(), b"x")
    assert [s.text for s in segs] == ["ok"] and made == ["cpu"]


def test_other_errors_are_not_swallowed_as_cuda_problems():
    from services.infrastructure import stt

    class _Bad:
        def transcribe(self, audio, **kw):
            raise ValueError("bad audio")

    with pytest.raises(ValueError):
        stt._transcribe(_Bad(), b"x")
