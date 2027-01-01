"""Build results/REPORT.md + results/summary.csv from results/raw.jsonl. Spread = min-max across rounds."""
from __future__ import annotations

import csv
import json
import os
import statistics as st
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(os.environ.get("LAYLA_BENCH_DIR") or Path.home() / "layla-bench").expanduser()
RAW = ROOT / "results" / (sys.argv[1] if len(sys.argv) > 1 else (os.environ.get("LAYLA_BENCH_RAW") or "raw.jsonl"))


def fmt(vals: list, nd: int = 1, unit: str = "") -> str:
    vals = [v for v in vals if isinstance(v, (int, float))]
    if not vals:
        return "-"
    m = st.mean(vals)
    if len(vals) == 1:
        return f"{m:.{nd}f}{unit}"
    return f"{m:.{nd}f}{unit} ({min(vals):.{nd}f}-{max(vals):.{nd}f})"


def main() -> None:
    rows = [json.loads(l) for l in RAW.read_text(encoding="utf-8").splitlines() if l.strip()]
    # Only the latest run per (tier, cell, round): re-runs replace earlier attempts.
    latest: dict = {}
    for r in rows:
        latest[(r["tier"], r["cell"], r.get("round"))] = r
    a = defaultdict(list)
    b = defaultdict(list)
    for (tier, cell, _), r in sorted(latest.items(), key=lambda kv: kv[1].get("ts", "")):
        (a if tier == "A" else b)[cell].append(r)

    out = ["# Layla backend benchmark", ""]
    try:
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True).stdout.strip()
        commit = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[2]), "log", "-1", "--format=%h %s"],
                                capture_output=True, text=True).stdout.strip()
    except Exception:
        gpu = commit = "?"
    out += [f"- Hardware: {gpu}", f"- Report built at code: `{commit}`. Each result row records the checkout it measured (`code`).",
            "- Values are mean (min-max) over interleaved rounds; each round is a cold start in a fresh process.", ""]

    out += ["## Tier A: engine speed through Layla's inference path", "",
            "| Cell | Model | Rounds ok | Cold start to first reply (s) | Gen speed, code (tok/s) | "
            "Time to first token, chat (s) | Prefill, 3.3k-token prompt (tok/s) | Peak VRAM (GB) | Errors |",
            "|---|---|---|---|---|---|---|---|---|"]
    csv_rows = []
    for cell, rs in a.items():
        ok = [r for r in rs if r.get("ok")]
        model = next((r.get("model") for r in rs if r.get("model")), "")
        gen = [((r.get("prompts") or {}).get("code") or {}).get("gen_tps") for r in ok]
        ttft = [((r.get("prompts") or {}).get("chat") or {}).get("ttft_s") for r in ok]
        pre = [((r.get("prompts") or {}).get("prefill") or {}).get("prefill_tps") for r in ok]
        cold = [r.get("cold_first_reply_s") for r in ok]
        vram = [(r.get("vram_peak_mib") or 0) / 1024 for r in ok if r.get("vram_peak_mib", -1) > 0]
        errs = sorted({(r.get("skipped") and "skip: " + r["skipped"]) or r.get("error") or "empty reply"
                       for r in rs if not r.get("ok")})
        out.append(f"| {cell} | {model} | {len(ok)}/{len(rs)} | {fmt(cold)} | {fmt(gen)} | {fmt(ttft, 2)} | "
                   f"{fmt(pre, 0)} | {fmt(vram, 1)} | {'; '.join(e[:140] for e in errs) or ''} |")
        csv_rows.append({"tier": "A", "cell": cell, "model": model, "ok_rounds": len(ok), "rounds": len(rs),
                         "cold_s": st.mean([c for c in cold if c]) if any(cold) else "",
                         "gen_tps": st.mean([g for g in gen if g]) if any(gen) else "",
                         "ttft_s": st.mean([t for t in ttft if t]) if any(ttft) else "",
                         "prefill_tps": st.mean([p for p in pre if p]) if any(pre) else "",
                         "vram_gb": st.mean(vram) if vram else ""})

    if b:
        out += ["", "## Tier B: the real product (Layla server, tools must actually run)", "",
                "| Cell | Model | Rounds ok | Pass rate % | qa | tool | grounding | memory | Median case time (s) | Server boot (s) | Errors |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
        matrix: dict = defaultdict(dict)
        for cell, rs in b.items():
            ok = [r for r in rs if r.get("ok")]
            model = next((r.get("model") for r in rs if r.get("model")), "")

            def kind(k: str) -> str:
                p = sum((r.get("per_kind") or {}).get(k, {}).get("passed", 0) for r in ok)
                t = sum((r.get("per_kind") or {}).get(k, {}).get("total", 0) for r in ok)
                return f"{p}/{t}" if t else "-"

            secs = [s for r in ok for s in r.get("case_seconds", [])]
            errs = sorted({(r.get("skipped") and "skip: " + r["skipped"]) or r.get("error") or "" for r in rs
                           if not r.get("ok")})
            out.append(f"| {cell} | {model} | {len(ok)}/{len(rs)} | {fmt([r.get('rate') for r in ok])} | {kind('qa')} | "
                       f"{kind('tool')} | {kind('grounding')} | {kind('memory')} | "
                       f"{(st.median(secs) if secs else 0):.1f} | {fmt([r.get('boot_s') for r in ok], 0)} | "
                       f"{'; '.join(e[:140] for e in errs)} |")
            for r in ok:
                for row in r.get("rows", []):
                    m = matrix[row["id"]].setdefault(cell, [0, 0])
                    m[0] += 1 if row["ok"] else 0
                    m[1] += 1
            csv_rows.append({"tier": "B", "cell": cell, "model": model, "ok_rounds": len(ok), "rounds": len(rs),
                             "pass_rate": st.mean([r["rate"] for r in ok]) if ok else ""})
        cells = list(b)
        out += ["", "### Per case (passes / rounds)", "", "| Case | " + " | ".join(cells) + " |",
                "|---|" + "---|" * len(cells)]
        for case, by in sorted(matrix.items()):
            out.append(f"| {case} | " + " | ".join(
                (f"{by[c][0]}/{by[c][1]}" if c in by else "-") for c in cells) + " |")
        out += ["", "### Failure details (latest round per cell)", ""]
        for cell, rs in b.items():
            last = [r for r in rs if r.get("ok")][-1:] or rs[-1:]
            for r in last:
                for row in r.get("rows", []):
                    if not row["ok"]:
                        out.append(f"- **{cell}** `{row['id']}`: {row['detail'][:200]}")

    (ROOT / "results" / ("REPORT.md" if RAW.stem == "raw" else f"REPORT-{RAW.stem}.md")).write_text("\n".join(out) + "\n", encoding="utf-8")
    keys = sorted({k for r in csv_rows for k in r})
    with open(ROOT / "results" / ("summary.csv" if RAW.stem == "raw" else f"summary-{RAW.stem}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(csv_rows)
    print("\n".join(out))


if __name__ == "__main__":
    main()
