"""Text-to-speech works from many threads (the server's pattern) and can never hang a worker.

Live: the shared pyttsx3 engine hung SAPI's runAndWait() forever on the 2nd /voice/speak request (a different
worker thread than the one that created the engine), freezing the endpoint and holding the thread.
"""
import subprocess
import sys
import threading
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


@pytest.mark.skipif(sys.platform != "win32", reason="SAPI5 (pyttsx3's Windows driver) only")
def test_pyttsx3_synthesis_from_several_threads_including_concurrently():
    pytest.importorskip("pyttsx3")
    from services.infrastructure import tts

    first = tts._pyttsx3_in_subprocess("Voice check.")
    if not first or len(first) <= 1000:
        # CI's Windows runner has SAPI but no installed voice: every synthesis is a 46-byte empty WAV header.
        pytest.skip(f"no SAPI voice can synthesize on this machine (got {len(first) if first else first} bytes)")
    results = []

    def speak(i):
        results.append(tts._pyttsx3_in_subprocess(f"Thread {i} says hello."))

    for i in range(2):  # sequential, each on a fresh thread
        t = threading.Thread(target=speak, args=(i,))
        t.start()
        t.join(90)
        assert not t.is_alive(), "TTS hung a thread"
    ts = [threading.Thread(target=speak, args=(i,)) for i in range(2, 4)]  # concurrent
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
        assert not t.is_alive(), "TTS hung a thread"
    assert len(results) == 4 and all(r and r[:4] == b"RIFF" and len(r) > 1000 for r in results), \
        [len(r) if r else r for r in results]


def test_a_stuck_synthesis_is_killed_not_waited_on_forever(monkeypatch):
    from services.infrastructure import tts

    def _hang(*a, **k):
        raise subprocess.TimeoutExpired(cmd="pyttsx3_worker", timeout=k.get("timeout"))

    monkeypatch.setattr(subprocess, "run", _hang)
    assert tts._pyttsx3_in_subprocess("hello") is None


def test_speak_to_bytes_no_longer_drives_the_shared_engine():
    src = (AGENT_DIR / "services" / "infrastructure" / "tts.py").read_text(encoding="utf-8")
    body = src[src.index("def speak_to_bytes"):]
    assert "runAndWait" not in body and "_pyttsx3_in_subprocess(text)" in body
