"""validate_gcode_text reads G-code WORDS, not substrings.

It matched "starts with G2" for arcs, so the standard first line "G21" (millimetres) counted as a feed-less cut and
EVERY ordinary program was rejected with feed_not_set_before_first_cut_move. "M30" also read as spindle-on M3.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from layla.geometry.machining_ir import validate_gcode_text

GOOD = "G21\nG90\nM3 S12000\nG0 X0 Y0 Z5\nG1 Z-1 F300\nG1 X10 Y0 F1200\nG1 X10 Y10\nG0 Z5\nM5\nM30\n"


def test_a_normal_program_starting_with_g21_passes():
    r = validate_gcode_text(GOOD)
    assert r["errors"] == [], r
    assert r["ok"] is True


def test_a_cut_before_any_feed_is_still_caught():
    r = validate_gcode_text("G21\nG90\nM3 S1000\nG0 X0 Y0\nG1 X10 Y0\nG1 X5 F200\nM5\n")
    assert "feed_not_set_before_first_cut_move" in r["errors"], r


def test_a_modal_cut_without_a_feed_is_caught():
    # G1 given once (with no axes), then bare coordinates keep cutting with no feed ever set before them
    r = validate_gcode_text("G21\nG1\nX10 Y0\nF300\nM3\nM5\n")
    assert "feed_not_set_before_first_cut_move" in r["errors"], r


def test_m30_is_not_spindle_on_and_comments_are_not_codes():
    r = validate_gcode_text("G21 (FACE PASS G2 M3 F)\nG0 X0 Y0\nG1 X1 F100\nM30\n")
    assert "missing_spindle_on_m3_m4" in r["warnings"], "M30 / a comment was read as spindle-on M3"
    assert "spindle_on_without_m5" not in r["warnings"]


def test_unknown_codes_are_still_reported():
    r = validate_gcode_text("G21\nG54\nG1 X1 F100\nM3\nM98\nM5\n")
    assert "unknown_g54" in r["errors"] and "unknown_m98" in r["errors"], r
