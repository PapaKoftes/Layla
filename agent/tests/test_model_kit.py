"""Tests for install.model_selector.recommend_kit — the hardware+domain+priority
aware "kit" recommender (Friend-Ready milestone, Track A).

Encodes the measured CPU reality: on a memory-bandwidth-bound CPU box a 7B-Q4 runs
~5 tok/s, so a 14B (~2 tok/s) is NOT a good experience even though it "fits". "Best
possible local coding" on CPU = the best *responsive* model, plus a same-family
speculative draft. Pure-stdlib over the bundled catalog; runs anywhere.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from install.model_selector import _params_b, recommend_kit  # noqa: E402

# Hardware profiles
FRIEND_LAPTOP = {"ram_gb": 16.0, "vram_gb": 0.0, "acceleration_backend": "none",
                 "gpu_name": "none", "physical_cores": 4}
GPU_WORKSTATION = {"ram_gb": 32.0, "vram_gb": 24.0, "acceleration_backend": "cuda",
                   "gpu_name": "RTX 4090", "physical_cores": 16}
POTATO = {"ram_gb": 4.0, "vram_gb": 0.0, "acceleration_backend": "none",
          "gpu_name": "none", "physical_cores": 2}


def test_cpu_coding_quality_respects_usability_ceiling():
    """The key insight: on a 16GB CPU box, 'quality' must NOT pick the 14B that
    technically fits — it's too slow. It should land on the 7B."""
    kit = recommend_kit(FRIEND_LAPTOP, domain="coding", prefer="quality")
    assert kit is not None
    assert _params_b(kit["primary"]) <= 9.0, "must stay within the CPU usability ceiling"
    assert "7b" in kit["primary"]["name"].lower()
    assert kit["primary"]["category"] == "coding"


def test_cpu_does_not_auto_enable_unproven_draft():
    """MEASURED: speculative decoding is unhelpful on pure CPU (prompt-lookup ran
    slower). So on CPU we must NOT auto-enable a draft — but we still expose a
    same-family candidate for users who want to A/B it on their own hardware."""
    kit = recommend_kit(FRIEND_LAPTOP, domain="coding", prefer="quality")
    assert kit["draft"] is None, "CPU must not auto-enable an unproven draft"
    assert kit["settings"]["speculative_draft"] is None
    cand = kit["draft_candidate"]
    assert cand is not None and cand["family"] == kit["primary"]["family"]
    assert _params_b(cand) <= 1.5
    assert "speculative decoding measured unhelpful" in kit["rationale"]


def test_gpu_auto_enables_same_family_draft():
    """With a GPU, a same-family draft IS enabled (speculative decoding pays off there)."""
    # Force a qwen primary (which has a 0.5B same-family draft) by asking for speed-ish
    # quality on a GPU sized so qwen-14b is the top usable qwen coder.
    gpu = {"ram_gb": 32.0, "vram_gb": 16.0, "acceleration_backend": "cuda",
           "gpu_name": "RTX 4080", "physical_cores": 12}
    kit = recommend_kit(gpu, domain="coding", prefer="quality")
    if kit["primary"]["family"] == "qwen":  # qwen has a 0.5B draft in the catalog
        assert kit["draft"] is not None
        assert kit["draft"]["family"] == "qwen"
        assert kit["settings"]["speculative_draft"] == kit["draft"]["filename"]


def test_gpu_unlocks_larger_models():
    """With a real GPU, 'quality' may exceed the CPU ceiling (bigger model is fine)."""
    cpu = recommend_kit(FRIEND_LAPTOP, domain="coding", prefer="quality")
    gpu = recommend_kit(GPU_WORKSTATION, domain="coding", prefer="quality")
    assert gpu is not None
    assert _params_b(gpu["primary"]) > _params_b(cpu["primary"]), "GPU should allow a bigger coder"


def test_speed_prefers_smaller_or_equal_than_quality():
    """On the same hardware, 'speed' must never pick a larger model than 'quality'."""
    q = recommend_kit(GPU_WORKSTATION, domain="coding", prefer="quality")
    s = recommend_kit(GPU_WORKSTATION, domain="coding", prefer="speed")
    assert _params_b(s["primary"]) <= _params_b(q["primary"])
    # speed should not attach a draft (it adds orchestration overhead for little gain)
    assert s["draft"] is None


def test_domain_maps_to_affinity_aspect():
    """A coding (qwen) kit should resolve to a personality via _recommended_aspects."""
    kit = recommend_kit(FRIEND_LAPTOP, domain="coding", prefer="balanced")
    assert kit["aspect"], "kit should carry a domain personality (aspect)"


def test_settings_reflect_cpu_vs_gpu():
    cpu = recommend_kit(FRIEND_LAPTOP, domain="coding", prefer="balanced")
    gpu = recommend_kit(GPU_WORKSTATION, domain="coding", prefer="balanced")
    assert cpu["settings"]["n_gpu_layers"] == 0
    assert gpu["settings"]["n_gpu_layers"] == -1
    assert cpu["settings"]["n_threads"] == 4


def test_potato_degrades_gracefully():
    """A 4GB box can't fit a 7B coder; it must still return *something*, not crash."""
    kit = recommend_kit(POTATO, domain="coding", prefer="balanced")
    assert kit is not None
    assert kit["primary"] is not None


def test_rationale_is_human_readable():
    kit = recommend_kit(FRIEND_LAPTOP, domain="coding", prefer="quality")
    assert "CPU-only" in kit["rationale"]
    assert "tok/s" in kit["rationale"]


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))


def test_balanced_on_a_gpu_takes_the_largest_model_that_fits_in_vram():
    """A 7B 'sweet spot' target handed 24 and 48 GB cards a 7B. With a GPU every candidate already fits in VRAM,
    so bigger is better; CPU-only keeps the responsive ~3B."""
    from install import model_selector as ms

    def pick(ram, vram):
        hw = {"ram_gb": ram, "vram_gb": vram, "acceleration_backend": "cuda" if vram else "none",
              "gpu_name": "test gpu" if vram else "none"}
        return ((ms.recommend_kit(hw, domain="coding", prefer="balanced") or {}).get("primary") or {})

    sizes = {v: ms._params_b(pick(64, v)) for v in (8, 16, 24, 48)}
    assert sizes[8] <= sizes[16] <= sizes[24] <= sizes[48], sizes
    assert sizes[16] >= 14 and sizes[48] >= 32, sizes
    for v, m in ((v, pick(64, v)) for v in (8, 16, 24, 48)):
        assert float(m["vram_required"]) <= v * ms._RAM_HEADROOM, (v, m["name"])
    assert ms._params_b(pick(8, 0)) <= 3.0, pick(8, 0)["name"]
