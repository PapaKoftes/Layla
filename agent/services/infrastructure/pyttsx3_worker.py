"""One pyttsx3 synthesis in its own process: argv = [text_file, out_wav]. Exit 0 on success.

Run by services.infrastructure.tts. A pyttsx3 engine shared across server threads hung SAPI's runAndWait()
forever on Windows (COM objects used outside the apartment that created them), holding a worker thread and
freezing /voice/speak. A fresh process per synthesis has its own COM apartment and can be killed on timeout.
"""
import sys
from pathlib import Path


def main() -> int:
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    out = sys.argv[2]
    import pyttsx3

    engine = pyttsx3.init()
    engine.setProperty("rate", 175)
    engine.setProperty("volume", 1.0)
    for v in engine.getProperty("voices") or []:
        if "female" in (v.name or "").lower() or "zira" in (v.name or "").lower():
            engine.setProperty("voice", v.id)
            break
    engine.save_to_file(text, out)
    engine.runAndWait()
    return 0 if Path(out).is_file() and Path(out).stat().st_size > 44 else 1


if __name__ == "__main__":
    sys.exit(main())
