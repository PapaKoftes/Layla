"""Known workspace for tool cases: every answer is only obtainable by actually running a tool."""
from pathlib import Path

FILES = {
    "README.md": "# Bench workspace\n\nFixture files for the Layla backend benchmark.\n",
    "notes/alpha.txt": "Shift log, bay 3.\nThe launch code is VIOLET-7731.\nDo not share outside the team.\n",
    "config/settings.ini": "[machine]\nmax_spindle_rpm = 18000\ncoolant = flood\n",
    "src/calc.py": "def tangent_scale(x):\n    return x * 4.25\n\n\ndef offset(y):\n    return y + 0.5\n",
    "data/parts.csv": "part,qty\nbracket,4\nhinge,12\npanel,2\nscrew,140\ndowel,36\n",
}


def build(root: Path) -> Path:
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    assert (root / "notes/alpha.txt").read_text(encoding="utf-8").count("VIOLET-7731") == 1, "FIXTURE BROKEN"
    return root
