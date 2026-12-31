# Layla agent harness vs. comparable projects (December 2026)

**Status:** research note, not committed. Written 2026-12-10 from the `fix/agent-tool-use-live` worktree (`C:\Users\minam\lw8`).
**Method:** I read Layla's code; nothing was run, no tests, no model. For the other projects I used their docs and repos (web search, December 2026) and the local copies of `claw-code-main` / `openclaude-main`.
**Scope:** the *harness*: the loop around the model, meaning how it picks tools, fills arguments, gates actions, plans, remembers, checks its own claims and gets measured. Model quality is out of scope.

> Caveat on claims about other projects: some of what follows comes from secondary write-ups where the primary docs were thin. Those places are marked *(secondary)*. Layla claims cite file paths. Every Layla claim is a **code reading**. Per AGENTS.md §1–2, none of it is proof that the path runs live.

---

## 1. Summary table

Legend: **●** strong / first-class · **◐** partial or opt-in · **○** absent or weak. "Local" means it works well with a small/medium GGUF (≤ ~30B) on consumer hardware, not just "can point at Ollama".

| Dimension | **Layla** | OpenHands | Aider | Goose | Cline / Roo | Continue | smolagents | Letta | Open WebUI | AnythingLLM | Open Interpreter | claw-code / OpenClaude |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Fully local on small GGUF | ● in-process llama-cpp | ◐ (Devstral-24B tuned for it) | ● (whole-file fallback) | ◐ (toolshim) | ◐ | ◐ | ◐ (CodeAgent) | ◐ | ● (chat) / ◐ (tools) | ● | ● | ◐ (OpenAI-compat shim) |
| Constrained decoding of tool choice | **●** GBNF pins tool name | ○ (native FC) | n/a (edit formats) | ◐ (shim model) | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Constrained **args** | **◐** grammar is `object`, validated after | ○ | n/a | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Forced tool (`tool_choice`) | ● narrow deterministic rules | ○ | n/a | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ◐ (API param) |
| Approval model | ● allow_write/allow_run + per-call approval + grants | ● confirmation + risk analyzer | ◐ asks before shell | ● 4 modes incl. Smart Approve | ● per-tool auto-approve + YOLO | ● layered permissions.yaml | ○ | ◐ | ◐ | ◐ | ◐ confirm / `-y` | ● (CC-derived) |
| Execution isolation | ◐ path jail for file tools; **shell runs as host user** | ● Docker workspace | ○ | ○ | ○ | ○ | ● E2B / Docker for code | ◐ | ◐ | ◐ | ○ | ◐ |
| Rollback | ● file checkpoints + restore route | ◐ | ● git auto-commit | ○ | ● checkpoints | ◐ | ○ | n/a | n/a | n/a | ○ | ◐ |
| Planning | ● SQLite plans + file plans + governance | ◐ | ● architect/editor | ◐ recipes | ● Plan/Act | ◐ | ◐ planning step | ○ | ○ | ○ | ○ | ● (plan mode) |
| Memory | ● SQLite + FTS (+opt. Chroma), GBNF fact extraction, distillation | ◐ condenser | ◐ repo map, no long-term memory | ◐ | ◐ memory bank (convention) | ○ | ○ | **●** core blocks + archival + sleep-time | ◐ | ◐ RAG workspaces | ○ | ◐ session memory |
| Honesty vs. fabricated tool output | **◐→●** forced read/write/shell + post-hoc "nothing ran" notes + untrusted-data framing | ◐ event stream visible | ● you see the diff | ◐ | ● every action visible | ◐ | ◐ | ○ | ○ (legacy mode fabricates often) | ○ | ◐ | ◐ |
| Real-model eval practice | ◐ 9-case capability set on SmolLM2-360M + golden QA + CI floor | ● SWE-bench harness | **●** polyglot leaderboard (public, per-model) | ◐ internal benchmarks | ○ | ○ | ◐ | ◐ | ○ | ○ | ○ | ○ |
| Install / ops footprint | ◐ heavy (Python 3.12, CUDA wheel, 207 tools, voice, browser) | ◐ Docker required | ● `pip install` | ● single binary | ● VS Code ext | ● ext / CLI | ● pip lib | ◐ server + DB | ◐ Docker | ● desktop app | ● pip | ● npm / cargo |
| UX surfaces | ● Web UI, MCP server, CLI, voice, launcher | ● web, CLI, SDK | ● terminal | ● desktop + CLI | ● IDE | ● IDE + CLI | lib | ● ADE + API | ● web | ● desktop / web | terminal | terminal |

**One-line verdict.** Layla is **ahead of every surveyed project on making a small local model choose tools reliably**: in-process GBNF over the live tool set, forced first tools and self-consistency voting. I found no other harness doing the first two. It is **behind** on four things: argument generation (one 80-token budget shared with tool choice), shell isolation, public per-model evals, and install weight. Its honesty layer is unusually explicit but narrow: three request shapes, all regex-detected.

---

## 2. Per-dimension findings

### 2.1 Tool-call reliability with local models

**What Layla does**
- **GBNF decision grammar.** `agent/services/llm/gbnf_grammar.py::build_decision_grammar` pins `action ∈ {tool, reason, think, none}` and `tool ∈ {exact valid tool names} ∪ null`, and bounds `thought` to 160 chars. It compiles through `llama_cpp.LlamaGrammar` in-process, so the model cannot emit a non-existent tool. It is on by default (`gbnf_decoding_enabled: True`, `agent/runtime_safety.py:747`). The fallback chain is outlines, then instructor (JSON_SCHEMA), then plain parse (`agent/services/agent/llm_decision.py:571-695`).
- **Forced first tool.** `agent/services/agent/forced_tool.py` forces `write_file`, `shell` or `read_file` when the request is unambiguous, through `build_forced_tool_grammar`. The docstring cites a measured failure on jinx-20b: the model filled arguments correctly but would not *select* the tool. This works like the API-level `tool_choice`, decided by narrow regex rules.
- **Self-consistency.** `services/llm/self_consistency.py` takes a majority vote over k grammar-constrained samples. The default is `self_consistency_samples: 1`, so it is off.
- **Tool-set narrowing.** `get_tools_for_goal` (`llm_decision.py:35-170`) applies, in order: intent routing, a deterministic task-type route, a toolchain route, a visibility cap (default 15) and plan-step allowlists. It then drops tools whose feature is disabled or whose dependency is missing. That last filter is important: it stops the "I can search the web" lie when `ddgs` is not installed.
- **Post-hoc validation.** `services/tools/tool_args.py::TOOL_SCHEMAS` checks required keys and types. `tool_output_validator.py` checks results deterministically per tool, for example that the written file exists and is non-empty. `tool_loop_detection.py` catches repeat and ping-pong loops.

**How others do it**
- Almost every other project relies on the model's **native function calling** and fails over to prompt-based parsing:
  - Open WebUI made Native the default in v0.10 and renamed prompt injection "Legacy". Its docs warn that many local models "claim support but often produce poor results".
  - AnythingLLM moved @agent to native tool calling in v1.11.1 and caps it at 10 tool calls per response.
  - Goose relies on a second **toolshim** model (Ollama `mistral-nemo` by default) to translate free text into tool calls for models without FC. Block wrote about fine-tuning a ≤12B shim because Gemma3, DeepSeek-R1 and Phi-4 did badly.
  - smolagents sidesteps JSON entirely: **CodeAgent** writes Python that calls tools. A *(secondary)* source claims ~30% fewer steps than JSON tool calling.
  - Aider avoids tool calling for edits. It picks an **edit format** per model and falls back to `whole` file for unknown models because that is easiest for weak models.
- **llama.cpp server** (`--jinja`) now has native tool calling with **lazy grammars**: the grammar engages only once the model starts a tool call. With `tool_choice: "required"` the grammar is eager. There is a known issue where large tool sets fail at grammar build time.

**Where Layla is behind**
1. **Arguments share one 80-token budget with the choice of tool.** `max_tok = 120 if reframe_candidate else (220 if show_thinking else 80)` (`llm_decision.py:570`). Only the forced `write_file` path gets 768 tokens (`:629`). In the grammar, `args` is a free `object`. So `apply_patch`, `replace_in_file`, `write_files_batch`, multi-line `shell` and `run_python` chosen *freely* must fit their arguments into roughly 80 tokens, or the JSON is truncated. The grammar comment at `gbnf_grammar.py:117-118` already records this failure mode for `thought`. Every native-FC harness gives argument generation the full budget.
2. **Arguments are not grammar-constrained per tool.** `TOOL_SCHEMAS` already holds the required keys and types, but they are enforced only *after* generation. `llama-cpp-python` ships `LlamaGrammar.from_json_schema`, so the schema could be enforced *during* generation.
3. **When `llama_server_url` is set, GBNF is skipped entirely** (`llm_decision.py:578`). The remote / llama-server path then falls back to outlines, instructor or plain parsing, even though llama-server accepts a `grammar` / `json_schema` field and native `tools` + `tool_choice`.

### 2.2 Safety / approval model

**Layla:** writes and runs are off by default. They are gated by `allow_write`/`allow_run` (`services/tools/tool_permissions.py`) plus a per-call approval queue (`shared_state.pending` → `POST /approve`). The queue has diff previews (`services/agent/approval_helpers.py::_approval_preview_diff`), session and DB grants (`_has_any_grant`), an admin-mode git checkpoint before mutations, and file checkpoints with a restore route (`layla/tools/sandbox_core.py::_maybe_file_checkpoint`, `routers/memory.py:292-307`). The file tools are path-jailed. **But** `docs/OPERATOR_SANDBOX.md` says outright that shell and `run_python` run as the OS user with full host access. Only the working directory is jailed. The real boundary is the approval gate, not the denylist.

**Others:**
- **OpenHands:** a confirmation mode, plus a *separate-LLM* `LLMSecurityAnalyzer` that rates each action's risk and feeds a `ConfirmRisky()` policy, plus an opt-in Docker workspace.
- **Goose:** four modes (Auto / Approve / Smart Approve / Chat). Smart Approve lets read-only tools through automatically and caches an LLM risk verdict per tool in `permission.yaml`.
- **Continue CLI:** a layered policy: mode flags (`--auto`/`--readonly`), then CLI flags, then `~/.continue/permissions.yaml` with allow/ask/exclude patterns, then defaults.
- **Cline:** per-tool auto-approve that the docs explicitly tie to checkpoints, plus a YOLO mode.
- **smolagents:** generated code goes to **E2B or Docker**.
- **Open Interpreter:** confirm-before-run, with `-y`/`auto_run` to skip it. Its "safe mode" adds a semgrep scan and is labelled experimental with no guarantee.

**Assessment:** Layla's gate is strict and well instrumented. Diff previews and grants put it at or above Cline and Goose. The gaps:
- **(a)** There is no containment for approved shell or Python. OpenHands and smolagents have it.
- **(b)** There is no middle tier between "ask every time" and a grant. Goose's read-only auto-pass plus risk classification and Continue's pattern file are both friendlier and still safe.
- **(c)** Approval fatigue becomes a safety problem on its own once 207 tools are in play.

### 2.3 Planning

**Layla** has the richest planning surface I saw:
- durable SQLite plans (`/plans`) and file-backed Pydantic plans (`services/planning/plan_schema.py`, `plan_service.py`, `plan_executor`);
- plan-step governance that rejects auto-filled or empty tool lists in hard mode (`services/planning/plan_step_governance.py`);
- per-step tool allowlists offered to the model (`llm_decision.py:132-143`);
- optional `planning_strict_mode`, where mutating tools need an approved plan (default off, `runtime_safety.py:630`);
- a task graph, a long-horizon planner and an optional engineering pipeline.

**Others:** Cline's **Plan/Act** split is a single, legible toggle, and it can use a different model per mode. Aider's **architect/editor** pairs a strong planner with a cheap editor.

**Assessment:** Layla's planning is ahead on rigor. Governance and allowlists are things others do not have. It is behind on **legibility**: there are many planners (`planner.py`, `long_horizon_planner.py`, `task_graph.py`, `multi_agent.py`, `debate_engine.py`, `engineering_pipeline.py`, `mission_manager.py`). AGENTS.md §1 ("built well and never plugged in") argues for a caller audit before anyone trusts these. Also, with one local model there is no architect/editor split. That split is still useful locally: the same model with a planning prompt, then an edit-format prompt.

### 2.4 Memory

**Layla:**
- Memory lives in SQLite `layla.db`, with optional Chroma. RAG falls back to FTS, per AGENTS.md.
- Operator facts are extracted under a **GBNF grammar** with a hard "None means store nothing" rule (`gbnf_grammar.py::build_memory_grammar`, `run_gbnf_memory_extraction`). This is a good guard against the "learnings table filled with docstrings" failure the code comments describe.
- Distillation uses word-overlap merging (`layla/memory/distill.py`). Scheduled consolidation runs in `services/memory_consolidation.py`. There are aspect-scoped memories.

**Others:**
- **Letta** has the most mature model: **core memory blocks** (always in context, editable by the agent through tools, shareable across agents), out-of-context archival and recall memory searched by tools, and **sleep-time agents** that reorganise memory off the hot path.
- **OpenHands** has a pluggable condenser (`LLMSummarizingCondenser`, pipeline condensers) for in-run context.
- The arXiv harness study (2609.00006) reports *(secondary)* that vector similarity is "conspicuously absent" across eleven production coding harnesses. That supports Layla's FTS-first fallback rather than shaming it.

**Assessment:** Layla is close to Letta on *storage* and ahead on extraction safety. It is behind on **visibility and editability**: Letta's operator and agent can both see and edit a small named set of blocks. Layla compresses steps deterministically (`decision_loop.py:220`, `_summarize_steps_deterministic`), which is the right call for an 80-token decision budget on a small model. Keep it.

### 2.5 Honesty against fabricated tool output

**Layla** has the most explicit anti-fabrication code of any project surveyed:
- **Forced reads** stop answers about a named file that was never read. The code cites a live failure: an invented "secret token" (`forced_tool.py:47-55`).
- **Forced shell** covers explicit "run X" requests. Live failure: invented `git version 2.42.0` output.
- **Post-hoc notes** compare *what was asked* with *what steps did*: `with_write_honesty` appends "no command was run" or "no file was written" notes (`services/agent/turn.py`). It does not parse the reply, so it produces no false positives on prose.
- A **single owner** produces the final answer (`answer_of`), and raw tool dicts can never leak into it.
- **Untrusted-data framing** wraps all tool output before it reaches the prompt (`services/agent/step_formatting.py:38-48`).
- **Dependency-aware tool hiding** keeps unavailable tools out of the offered set.

**Others:** these mostly rely on *visibility*. Cline and OpenHands render every action and observation, and Aider shows the diff and commits it. So fabrication gets noticed by the human rather than stopped by the harness.

**Where Layla is narrow:** the honesty checks cover three request shapes (create-one-named-file, run-explicit-command, ask-about-one-existing-file), all detected by regexes (`_WRITE_VERBS`, `_RUN_COMMAND`, `_FILENAME`). They miss:
- a reply that *claims* an action the operator never explicitly asked for ("I've updated the config");
- web or search answers given without a fetch;
- anything not phrased in English imperatives.

Generalising this needs a step-ledger check (see §3 #3), not more regexes.

### 2.6 Eval / benchmark practice

**Layla:**
- `agent/eval/golden_capabilities.json` has **9 cases** (3 tool, 2 qa, 2 grounding, 2 memory). `golden_set.json` has 15 QA cases.
- `scripts/run_real_eval.py` boots a real server on **SmolLM2-360M** in an isolated `LAYLA_DATA_DIR` and keeps an append-only history.
- CI gates on a pass-rate floor (`.github/workflows/ci.yml:457-521`, nightly) and runs inference-smoke.
- AGENTS.md §2–3 adds strong *process* rules: live measurement, probes that assert their own preconditions, interleaved runs.

**Others:**
- **Aider** publishes a **per-model polyglot leaderboard**: 225 Exercism tasks in 6 languages, with edit-format compliance recorded.
- **OpenHands** evaluates on SWE-bench through its own scaffold.
- **BFCL v4** offers a reproducible pip harness (`bfcl-eval`) with **irrelevance detection** and multi-turn/agentic categories. Epoch AI's Sept 2026 review rated it "Flawed", so use its categories, not its headline number.

**Assessment:** Layla's discipline is good, but its *instrument* is small. Nine cases on a 360M model measure plumbing, not the operator's model. The metric that mattered most in Layla's own history is **"did a tool actually run when it should have, and not when it shouldn't"**: zero tool executions for 16 days. It is not tracked per model, and there is no irrelevance case (a question that must *not* call a tool).

### 2.7 Install / ops footprint

**Layla:**
- a Python 3.11/3.12 venv;
- a llama-cpp-python wheel that needs a source build for Blackwell (sm_120) GPUs;
- optional faster-whisper, kokoro, Playwright and Chroma;
- 207 tools;
- an installer that builds its payload with `git archive`.

There is a lot of surface. The PREBUILT principle in AGENTS.md is a deliberate choice, but it costs install time and failure modes.

**Others:** Goose ships as a single binary. Aider and Open Interpreter install with one `pip install`. Cline and Continue are editor extensions. AnythingLLM is a desktop app with a built-in local runtime. OpenHands needs Docker.

**Assessment:** Layla is the heaviest local-only option here. Its in-process model is also what makes in-process GBNF possible, which is the core advantage. Keep it, and make the heavy pieces lazy.

### 2.8 UX surfaces

Layla's surfaces are the Web UI (`/ui`), an MCP server for Cursor (`cursor-layla-mcp/`), a CLI, voice I/O, a desktop launcher, approvals with diffs, and aspects/personas. That is broad. Others are deep on one surface: an IDE for Cline/Continue, a terminal for Aider, a desktop app for Goose/AnythingLLM. No surveyed project matches the persona/voice side. The gaps against IDE agents are an **inline action timeline** (every tool call and result as a card) and **one-click rollback per step**. The checkpoint data and restore route exist, so check whether the UI exposes per-turn restore before building anything (AGENTS.md §8).

### 2.9 Note on claw-code / OpenClaude

Both local copies describe themselves as derived from the **leaked Claude Code source** (March 31, 2026). claw-code is a Python and then Rust "clean-room-ish" port. OpenClaude is a fork with an OpenAI-compatible shim and a latency/cost `smart_router.py`. Use them for *ideas only*: layered permissions, compaction, hooks. **Do not copy code from them into Layla.** Their provenance is a licensing and legal risk Layla's VALUES and release process should not take on. Neither adds anything for small local models beyond pointing an OpenAI-compatible client at Ollama.

---

## 3. Ranked ideas Layla should adopt

Ranked by (expected live reliability gain × breadth) / effort. Each idea is meant to ship as a vertical slice with a live measurement (AGENTS.md §2, §8).

1. **Two-stage decode: choose the tool, then fill its arguments.** Keep the 80-token GBNF decision for `action` + `tool`. When a tool is chosen, run a second constrained call through `build_forced_tool_grammar(tool)`. Its budget should come from the tool (e.g. `write_file`/`apply_patch`/`run_python` 768–1536, `read_file` 64). This generalises what `forced_tool` already proved: selection and argument-filling are separate failures, and arguments need room.
   *Where:* `agent/services/agent/llm_decision.py` around lines 570–635 (the GBNF branch), reusing `run_gbnf_agent_decision(..., force_tool=chosen)`. Put the per-tool budget beside `TOOL_SCHEMAS` in `services/tools/tool_args.py`.
   *Measure:* free-choice `apply_patch` and `write_file` success rate on the operator's model, before and after, interleaved.

2. **Per-tool argument grammars built from `TOOL_SCHEMAS`.** Turn each schema's `required`/`types`/`any_of` into JSON Schema and compile it with `LlamaGrammar.from_json_schema`, or emit GBNF directly. Use it as the `args` rule in the forced/second-stage grammar. Missing required keys then become impossible instead of being caught afterwards.
   *Where:* a new `build_tool_args_grammar(tool)` in `agent/services/llm/gbnf_grammar.py`, consuming `services/tools/tool_args.TOOL_SCHEMAS`. Keep `tool_args.py` as the *one owner* of the schema (AGENTS.md §5), so the grammar is generated from it and never maintained separately.

3. **A general claims-vs-ledger honesty check.** Add one function that compares the *reply* with the turn's step ledger:
   - The reply asserts an effect class (wrote / ran / fetched / searched / committed) and no matching step succeeded or is awaiting approval: append the existing truthful note.
   - The ledger shows a step failed while the reply says it succeeded: flag it.
   Match effect verbs against `record_step` entries rather than parsing the operator's message. This covers actions the operator did not explicitly request. Keep `with_write_honesty` as the precise path.
   *Where:* `agent/services/agent/turn.py`, next to `with_write_honesty`, called from wherever the final answer is assembled (`services/agent/response_builder.py` / `run_finalizer.py`). Prove the caller by AST.

4. **Per-model tool-use eval with irrelevance cases.** Grow `agent/eval/golden_capabilities.json` from 9 cases to about 40, modelled on BFCL categories: single tool, multi-step, **irrelevance** (must answer without a tool), forced-read and must-not-fabricate. Score structurally, using whether a tool ran and which one, not text match. Let `scripts/run_real_eval.py --model <gguf>` run against *the operator's* model and append to `eval/history/history.jsonl` keyed by model and quant. Publish the table in `MODELS.md` like Aider's leaderboard, so model recommendations rest on measured harness compatibility.
   *Where:* `agent/eval/`, `agent/scripts/run_real_eval.py`, `services/llm/model_recommender.py` (consume the history).

5. **Risk-tiered approvals ("smart approve").** Add a third tier between "ask" and "granted":
   - auto-pass tools that are read-only by registry metadata;
   - ask for mutating ones;
   - always ask, with no grant allowed, for a `dangerous` class (shell with network, `pip_install`, `docker_run`, `send_email`).
   Optionally add an operator-editable allow/ask/deny pattern file, as in Continue's `permissions.yaml`. Precedence must be explicit, with one owner. The gate itself does not change (Hard rule 5): this only decides *which* calls reach it.
   *Where:* `agent/services/tools/tool_permissions.py` / `tool_policy.py`, reading `read_only`/`dangerous` from `agent/layla/tools/domains/*.py`, and `services/agent/approval_helpers.py::_has_any_grant`.

6. **Optional containment for approved shell / run_python.** Offer a `shell_isolation` setting:
   - `none` (today's behaviour);
   - `job` (Windows Job Object or POSIX rlimits: no child escape, a memory cap, optional no network through a firewall rule);
   - `container` (Docker/WSL, when present, mounting only the sandbox).
   This closes the gap `docs/OPERATOR_SANDBOX.md` states honestly. OpenHands' DockerWorkspace and smolagents' Docker executor are the reference designs.
   *Where:* the shell handler in `agent/services/tools/tool_dispatch.py` (`_handle_shell`) and the `run_python` impl in `agent/layla/tools/impl/code.py`. Add the config default in `runtime_safety.py` and check the other three default sources (AGENTS.md §5).

7. **Use llama-server's native constrained paths when `llama_server_url` is set.** Today GBNF is skipped there (`llm_decision.py:578`). Send the same grammar text through llama-server's `grammar` field, or use `tools` + `tool_choice: "required"` for forced calls. The remote and shared-inference setups then keep the main reliability advantage.
   *Where:* `agent/services/llm/gbnf_grammar.py::run_gbnf_agent_decision` (add an HTTP branch) and `services/llm/llm_gateway.py`.

8. **Visible, editable core-memory blocks (Letta-style).** Add a small fixed set of named blocks, for example `operator`, `current_project`, `preferences`, each about 500 chars. They are always injected, shown and editable in the UI, and updated only through the existing GBNF-validated extraction plus an explicit `memory_block_update` tool. Move consolidation into the existing scheduled `memory_consolidation` job (Letta's sleep-time idea). Layla's honesty culture benefits from an operator who can *see* what Layla believes about them.
   *Where:* the schema in `agent/layla/memory/migrations.py` (forward-only), the API in `agent/layla/memory/user_profile.py`, injection in `services/prompt_builder.py`, and the UI in `agent/ui/`.

9. **Per-turn action timeline with one-click restore.** Render each step (tool, args summary, ok/fail, approval state) as a card under the reply, with "restore files to before this turn" backed by the existing `POST /file_checkpoints/restore`. This is Cline's main trust mechanism, and it makes any remaining fabrication visible.
   *Where:* `agent/ui/index.html` plus the streamed `ux_state` events in `services/agent/ux_emitter.py`, and `routers/memory.py:307`. First confirm what the UI already exposes.

10. **Turn self-consistency on adaptively, not globally.** `self_consistency_samples` defaults to 1. Use k=3 only for the *first* decision of a turn, or after a loop-guard or no-progress signal. Those are the points where a wrong selection costs most, and an 80-token decode is cheap to repeat.
    *Where:* `agent/services/agent/llm_decision.py:585-600`, keyed on `state["consecutive_no_progress"]` and on whether `steps` is empty. Measure with interleaved runs (AGENTS.md §7).

**Considered and not recommended:**
- **CodeAgent-style "tools as Python".** It is too large a safety-model change for an approval-gated companion.
- **A separate toolshim model.** Layla's in-process grammar already does this job better and with no second model.
- **LLM-summarising condensation.** Deterministic step summaries suit the 80-token budget.
- **Copying anything from claw-code / OpenClaude.** See §2.9.

---

## 4. Sources

**Layla (code read, worktree `C:\Users\minam\lw8`, branch `fix/agent-tool-use-live`):**
- **Decision loop and tool choice:** `agent/services/llm/gbnf_grammar.py`, `agent/services/agent/llm_decision.py`, `agent/services/agent/forced_tool.py`, `agent/services/llm/self_consistency.py`, `agent/services/agent/decision_loop.py`.
- **Honesty and prompt framing:** `agent/services/agent/turn.py`, `agent/services/agent/step_formatting.py`.
- **Tool policy and validation:** `agent/services/tools/tool_args.py`, `tool_output_validator.py`, `tool_loop_detection.py`, `tool_permissions.py`.
- **Approvals, sandbox, memory and planning:** `agent/services/agent/approval_helpers.py`, `agent/layla/tools/sandbox_core.py`, `agent/layla/memory/distill.py`, `agent/services/planning/plan_step_governance.py`, `planner.py`.
- **Config:** `agent/runtime_safety.py`.
- **Eval and CI:** `agent/eval/*.json`, `agent/scripts/run_real_eval.py`, `.github/workflows/ci.yml`.
- **Docs:** `docs/OPERATOR_SANDBOX.md`, `AGENTS.md`, `PROJECT_BRAIN.md`.

**Other projects:**
- OpenHands security and confirmation: https://docs.openhands.dev/sdk/guides/security · https://docs.openhands.dev/sdk/arch/security · https://openhands.dev/blog/mitigating-prompt-injection-attacks-in-software-agents
- OpenHands condenser and Docker sandbox: https://docs.openhands.dev/sdk/arch/condenser · https://docs.openhands.dev/sdk/guides/agent-server/docker-sandbox · Devstral paper: https://arxiv.org/html/2509.25193v1
- Aider: https://aider.chat/docs/leaderboards · https://aider.chat/docs/usage/lint-test.html · https://aider.chat/docs/usage/modes.html · https://aider.chat/2024/09/26/architect.html
- Goose: https://goose-docs.ai/docs/guides/tool-shim · https://goose-docs.ai/blog/2025/04/11/finetuning-toolshim · https://goose-docs.ai/docs/guides/managing-tools/goose-permissions
- Cline: https://docs.cline.bot/core-workflows/plan-and-act · https://docs.cline.bot/features/checkpoints · https://docs.cline.bot/features/auto-approve.md · https://docs.cline.bot/features/yolo-mode
- Roo Code comparison *(secondary)*: https://www.qodo.ai/blog/roo-code-vs-cline/
- Continue tool permissions: https://docs.continue.dev/cli/tool-permissions
- smolagents: https://huggingface.co/docs/smolagents/guided_tour · https://huggingface.co/docs/smolagents/tutorials/secure_code_execution
- Letta: https://docs.letta.com/guides/agents/architectures/memgpt · https://www.letta.com/blog/memory-blocks · https://www.letta.com/blog/agent-memory
- Open WebUI: https://docs.openwebui.com/features/extensibility/plugin/tools.md · https://docs.openwebui.com/reference/server-side-tool-calling
- AnythingLLM: https://docs.anythingllm.com/agent/usage · https://docs.anythingllm.com/changelog/v1.11.1 · https://github.com/Mintplex-Labs/anything-llm/releases/tag/v1.12.0 · https://docs.anythingllm.com/agent/intelligent-tool-selection
- Open Interpreter: https://docs.openinterpreter.com/safety/safe-mode · https://docs.openinterpreter.com/safety/introduction
- LocalAI / LocalAGI: https://localai.io/features/mcp/ · https://localai.io/docs/features/openai-functions/
- llama.cpp function calling (lazy grammar, `tool_choice`): https://mintlify.com/ggml-org/llama.cpp/advanced/function-calling · https://github.com/ggml-org/llama.cpp/issues/25895
- BFCL v4 and its critique: https://gorilla.cs.berkeley.edu/leaderboard.html · https://pypi.org/project/bfcl-eval/ · https://epoch.ai/benchmarks/berkeley-function-calling-leaderboard/review
- Harness source-code study (11 systems) *(secondary coverage only; verify against the paper)*: https://arxiv.org/pdf/2609.00006
- claw-code / OpenClaude: local copies at `C:\Users\minam\local-jinx-agent\claw-code-main`, `openclaude-main` (READMEs, `smart_router.py`); provenance per their own READMEs.
