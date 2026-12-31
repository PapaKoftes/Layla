"""extract_frames works without an ffmpeg binary (none on a default Windows install; live sweep 2026-12-15)."""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


def test_frames_come_from_opencv_when_ffmpeg_is_missing(tmp_path, monkeypatch):
    import shutil

    from layla.tools.impl import general

    video = tmp_path / "clip.avi"
    vw = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 10, (32, 24))
    assert vw.isOpened(), "PROBE BROKEN: could not write a test video"
    for k in range(30):
        vw.write(np.full((24, 32, 3), k * 8, dtype=np.uint8))
    vw.release()
    from layla.tools import sandbox_core
    monkeypatch.setattr(sandbox_core._effective_sandbox, "path", str(tmp_path), raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setitem(sys.modules, "ffmpeg", None)  # no ffmpeg-python either
    out = general.extract_frames(str(video), fps=2.0, max_frames=10, output_dir=str(tmp_path / "f"))
    assert out["ok"], out
    assert out["frames_extracted"] == 6 and out["resolution"] == "32x24", out  # 3 s at 2 fps
