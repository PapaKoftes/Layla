# Model and engine benchmark — December 2026

Same machine throughout: RTX 5060 Ti 16 GB (Blackwell, sm_120), 31 GB RAM, Windows 11. Each configuration
ran 3 rounds through Layla's own HTTP API (`POST /agent`) with an isolated data dir, response cache off. This
benchmark's harness lives outside the repo; the cases are described here so results can be compared. The later
backend comparison has its harness in the repo: [BACKEND_BENCHMARK_2026-12.md](BACKEND_BENCHMARK_2026-12.md).

**Real-tool tasks (10):** read a token from a file, answer honestly about a missing file, sum numbers held in
two files, find which of four files defines a symbol, list the workspace, create a file (approval must be
queued, then the approved file must hold the token), edit a file, run a shell command (approval queued),
recall a remembered fact, and answer simple math without tools. A task passes only if the tool really ran
and the effect is on disk — reply text alone never passes.

**Product suite (18):** grounding, code, facts, instruction-following, greeting hygiene and routing; quality
pass rate and "a tool actually ran when one was required" (grounding) are reported.

## Results

| Configuration | Real-tool tasks (per round) | Write / edit / shell | Product quality | Grounding | Median turn | Generation |
|---|---|---|---|---|---|---|
| **Before Qwen** — jinx-20b in-process, harness as of 2026-12-10 | 8, 7, 6 | 0/3, 0/3, 3/3 | 82–91% | 50–83% | 17–19 s | — |
| jinx-20b in-process, current harness | 9, 6†, 7 | **3/3**, 0/3, 3/3 | 82% | 50–67% | 5–17 s | — |
| Qwen4-35B-A3B on llama-server, harness as of 2026-12-10 | 9, 9, 8 | 2/3, 0/3, 3/3 | 91% | 83% | 6.6–6.7 s | ~57 tok/s |
| Qwen4-35B-A3B on llama-server (Q4_K_M), current harness | **10, 10, 10** | 3/3, 3/3, 3/3 | 91% | 83% | 4.8 s | ~55 tok/s |
| **Qwen4-35B-A3B on Basalt (NVFP4)**, current harness | **10, 10, 10** | 3/3, 3/3, 3/3 | 91% | 83% | **1.0 s** | ~210 tok/s |

Time for the ten real-tool tasks: jinx 280–450 s, Qwen4 on llama-server ~135 s, Qwen4 on Basalt ~40 s.
Load time and VRAM are similar for all three (7–19 s, 15.1–15.7 GB).

† Round 2 lost two tasks to the out-of-memory reload bug fixed in this release (see CHANGELOG), not to the model.

All "missing file" results were rescored with one corrected rule (the first scorer failed honest replies such
as "There's no `notes_X.txt` in this workspace"); jinx's failures on that task are real fabrications.

## What the numbers say

- **The harness fixes mattered most for writes.** jinx went from 0/3 to 3/3 created files with the same model.
  Several fixes landed in between; the one seen live was the decision loop skipping a tool call the model
  marked as finishing the task.
- **jinx is the weak link now.** On the current harness it still fails edits (3/3), sometimes answers
  without opening the files, and once echoed its own tool-result block. Qwen4 does none of these.
- **Basalt is the fastest way to run Qwen4 on Blackwell**, at no cost in correctness: same pass rates as
  llama-server, ~5x shorter turns. Setup: [RUNBOOKS.md](RUNBOOKS.md), section *Running a model
  llama-cpp-python cannot load*.
