# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> **Release state:** the current code is **1.7.7** (`agent/version.py`), tagged **`v1.7.7`**. The release
> build runs two gates before anything publishes: a packaged smoke on the build machine (launches the real
> payload, checks `/health` + the embedder), and a **clean-machine install** on a separate fresh Windows VM
> (silent install, first-run model download through the app, a real model reply). Prior tags: `v1.7.6`, `v1.7.5`,
> `v1.7.0`, `v1.5.0`, `v1.0.0`. (The earlier `[2.0.0] — 2026-02-22` entry was a mis-number for the first
> release and is corrected to `[1.0.0]`, matching the `v1.0.0` tag.)

---


## [Unreleased]

### Security
- **Telegram, Slack and Discord bots answer only people you allow.** With no allowlist and no pairing code, a bot answered anyone who found it, and that person could drive your Layla. Now it answers no one and tells each person their id (for example `telegram:123`), so you can add it to `transport_allowlist`. To open a bot to everyone, set `transport_open_to_anyone: true`. The old `transport_require_allowlist` setting is no longer read, because the settings template had written it as `false` into every install.
- **In-app updates check what they download.** The updater installs a release's code only if its SHA256 matches the one the release build listed in `SHA256SUMS.txt`.
- **`sql_query` can no longer reach files outside the sandbox.** With a DuckDB database, a query could read any file on the disk and create or replace files, without approval. A call now runs one `SELECT`, which can read files inside the sandbox only. `schema_introspect` opens DuckDB files the same way, because a view stored in one could do the reading.

### Changed
- **In-app updates work.** Releases now include `Layla-agent-<version>.zip`, the file the updater looks for; before, every update failed with "no zip asset". A release missing the installer, the update zip or the checksums now fails to publish instead of going out incomplete.
- **The installer needs no administrator permission.** It installs for you only, in `%LOCALAPPDATA%\Programs\Layla`, so Layla can update her own files. "Install for all users" (Program Files, needs admin) is still offered in the installer.
- **The default model now scales with your GPU.** With a GPU, setup picks the largest coding model that fits in its memory: 7B on 8 GB, 14B on 16 GB, DeepSeek-Coder-V2-Lite on 24 GB, 32B on 48 GB. Before, any GPU got a 7B at most. Without a GPU it is still the 3B, which stays quick.
- **One list of models.** The installer, the command-line setup, the web setup and the startup log all name the same model, from the catalog. Four other model lists are gone; one of them suggested files that were not in the catalog, so there was nothing to download.

### Fixed
- **Searching the files works.** `grep_code` searched for the last word of your message instead of what the model asked for, so "...Search the files, don't guess." searched for `guess.`, found nothing, and Layla said no file had the value, or made one up. It now runs the model's pattern, and a wrong file filter (`*.py` for a value in an `.ini`) widens to every file.
- **"Which file sets X?" and "search the files" are offered file search.** They were routed as a web search and a chat turn, so no file-search tool was offered. Now `grep_code` runs first. On jinx-20b this went from 0/2 (made-up answers) to 3/3 on both engines.
- **jinx-20b and other gpt-oss models can use tools on llama-server.** llama-server rejected every grammar-constrained decision from them (HTTP 500), so no tool ever ran. Decisions now go through the server's template and raw completion there.
- **Two empty memory searches are enough.** With nothing saved, a model kept rewording the same memory search. After two empty ones she says nothing is saved.
- **Layla stops re-reading a file she has already read.** A model that asked for the same read again was blocked, then asked again, up to 10 times, before the turn ended. After one blocked repeat she now answers from what she read. Finding a setting in a config file went from 32-38 s to 11-12 s (in-process) and from 13 s to 6 s (llama-server). Measured on stock Qwen2.5-Coder-7B, the only 7B on the test machine; the abliterated 7B run is pending.
- **Chats are no longer deleted after 90 days.** The daily cleanup removed old messages without telling you. Chats, journal entries, goals and memories are now kept unless you set a limit. The old limits (90 days, 365 days for summaries, 200,000 messages) were written into every settings file, so they no longer count; to have one, choose another number.
- **Memories in Russian, Chinese, Arabic and other scripts are no longer merged by mistake.** Any two of them counted as identical.
- **Merging similar memories can't lose them.** The originals were deleted before the merged one was saved, and that save can be refused.
- `sql_query` accepts `:memory:` again, and opens SQLite files with `#` or `%` in their name.
- **Models run in-process now get their own chat template.** Every GGUF except gpt-oss was sent raw text with no turn markers. The same Qwen2.5-Coder-7B scored 51% that way and 88% through llama-server, which applies the template.
- **Ollama-only and LiteLLM-only setups work.** Without a local GGUF, `/agent` refused every message with "no model".
- **`inference_backend: litellm` uses `litellm_default_model`.** It sent `remote_model_name` ("llama3.1"), which LiteLLM rejected on every turn. The new `litellm_api_base` points the default model at a server, such as a local Basalt.
- **One short outage no longer locks LiteLLM out for 5 minutes.** With a single provider, an open circuit now only moves it to the back of the queue.
- **Ollama failures are shown.** When Ollama's engine crashed, the reply was empty.
- **llama-server fits big models to the GPU.** Layla started it with `-ngl 999`, which forced all of Qwen4-35B-A3B onto a 16 GB card (7 tok/s). It now uses llama-server's own fitting, which keeps MoE experts in RAM.
- **"Search your memory for ..." searches it.** On every model tested, Layla answered from the chat instead: the quick-answer shortcut took the message as a plain question and the memory tools never ran. When you ask her to check her memory, she now searches first.
- **Reading a folder by mistake tells the model what is in it.** `read_file` on a folder said only "Not a file", and a 7B model retried it until the turn ran out. It now lists the folder and names a file to read.
- **Only uncensored models are recommended or downloaded**, on every hardware tier from 2 GB to Blackwell: jinx, abliterated builds, Dolphin, Hermes, Heretic. 20 of 36 catalog models, including every default, were stock refusal-trained builds. See [MODELS.md](MODELS.md).
- **A tool call cut off inside its arguments is asked for again with more room**, instead of running with half its arguments.

## [1.7.7] — 2026-12-31

### Security
- **A website open in your browser can no longer control Layla.** Any page could send her requests, enough to switch off `safe_mode` and turn on `tool_approval_bypass`. Requests and sockets from other sites are now refused; a site you named in `remote_cors_origins` still works.
- **With remote access off, only this computer gets an answer.** The autostart task and the Windows service listen on the whole network, and another device could get in without a login by faking one header.
- **Docker publishes the port to this computer only** (`127.0.0.1:8000:8000`). To reach it from elsewhere, set up remote access first.
- **More tools ask first:** `http_request`, `git_pull`, `extract_archive`, `create_archive` and `merge_pdf`. They could send data out, bring in remote code or overwrite files without approval. They can no longer be scheduled. Reading a page with `fetch_url` still needs no approval.
- **Git tools refuse values that git would read as options**, such as a remote that names a program to run.
- **Only this computer can change reserved and switched-off tools.** `PUT /aspects/tool-locks` lacked the local-only check, so with remote access on and that address allowed, a signed-in remote caller could switch a denied tool back on.
- **Remote access can no longer choose the program Layla launches or the file she loads as her model** (`model_server_dir`, `model_server_model`, `model_server_engine`, `models_dir`, `model_filename`), **or send conversations and memory to another server** (`llama_server_url`, `elasticsearch_url`, `discord_webhook_url`). These settings now change only from the machine Layla runs on.
- **Saving a chart, image, QR code, speech file, video frames or database backup no longer replaces a file without asking.** `plot_chart`, `plot_scatter`, `plot_histogram`, `tts_speak`, `image_resize`, `generate_qr`, `extract_frames` and `db_backup` keep an existing file unless the call says `overwrite=true`, and that waits for your approval. Without a path, each result gets a file name of its own.
- **Those tools refuse a path outside the sandbox.** The three plot tools, `tts_speak` and `extract_frames` wrote anywhere; `image_resize` saved under a different name without saying so.
- **`git_stash` asks before `push`, `pop` and `apply`**, which change your files. `list` is still free.

### Added — aspects are experts who stay in their field
- **Every aspect has her own field, school of thought, background and evidence standard** (`lane` in `personalities/<id>.json`), and questions go to whoever owns the field. When the words don't make it clear, Layla asks the model (about 0.4 s, only with a model server such as Basalt). On 34 everyday questions, matching words found the right aspect for 11 and the model for 33.
- **Outside her field an aspect says so**, gives at most a short take labelled as an outsider's, and offers to switch to the owner.
- **Council:** a judgement question that spans fields gets each owner's position and where they disagree, in one reply.
- **Brigid, a seventh aspect** for machining, CAD, electronics, robotics and 3D printing.
- **A knowledge base for every aspect.** New packs: security and reliability (Cassandra), creative and design (Eris), ethics, rights and strategy (Lilith), CAD, printing and automation (Brigid).
- **Your own aspects can be experts too.** Give a new aspect fields of expertise and Layla researches them on the web and writes her a cited knowledge base; a field without usable sources is reported, not made up. Switch: `aspect_knowledge_research_enabled`. A custom aspect without fields no longer ties with the one she is based on, which left their questions to neither.
- An aspect is now one file: roster, routing, council, voice speed, tool order and titles are read from it, so adding a file adds an aspect.
- Switches: `aspect_lanes_enabled`, `aspect_council_enabled`, `aspect_lane_model_enabled`.

### Fixed — upgrades overwrote edited knowledge files
- **An upgrade keeps your edits to the knowledge files that ship with Layla.** Every release gives all its files a new date, so an installed copy replaced an edited file even when the release hadn't changed it. Files you haven't edited are still updated.

### Fixed — knowledge reached the model only with Chroma installed
- **Without Chroma, every answer was grounded in the first 4 KB of the same two documents**, whatever was asked. Layla now searches the knowledge library by keyword, prefers the active aspect's documents, and adds nothing when nothing fits.
- **Starting the model engine and waiting for it took the full 10-minute timeout** even when it was ready in seconds.

### Added — Layla runs the model engine for you (Basalt / llama-server)
Models the bundled llama-cpp-python cannot load (Qwen4) run in a separate engine. Before, you had to start it by hand, the right way (CUDA DLLs, grammar on, thinking off), before Layla. With `model_server_enabled`, Layla starts it at startup, shows it in `/health` (starting / ready, or exited with the log tail), and stops it on shutdown. On Windows it also stops when the Layla window is closed, so it never keeps holding 15 GB of VRAM. A message sent while the model loads waits instead of failing, and an engine already running on the port is reused, not started twice. The server address, model name and context size come from the same settings, so they can't disagree with what's running. See docs/RUNBOOKS.md. Measured with Qwen4 on an RTX 5060 Ti: about 3× faster turns than llama-server, the same answers.

### Fixed — tools found broken by calling all 207 of them
- **A tool switched off for everyone is really off.** `read_file`, `list_dir` and the other basic tools came back when Layla picked the tools for a request. Switched-off tools are also no longer exposed over MCP.
- **Asking for a tool that is off or reserved gets the reason**, instead of "Ready. What do you need?".
- **Follow-up questions keep their expert.** 'And which of them is faster?' was routed without the message before it and could jump to another aspect.
- **A question inside one field is no longer debated.** It took five model calls and 9 s; now the expert answers alone, and debates stay for questions that are contested.
- **Choosing an approach for hard tasks had no effect**: whatever the model picked, 'reasoning first' was used. The choice now counts and takes one model call instead of two.
- **Self-reflection works again, as an option.** The switch had done nothing since a refactor in May. Turned on, Layla checks longer answers that used no tools and adds what she doubts as a labelled second look. It is off by default: in testing it found real mistakes but was sometimes wrong itself.
- **Fixed: leaked speaker labels from newer aspects.** A stray "[Brigid]:" or custom-aspect label is now removed from replies the way the first six aspects' labels were.
- **Requests to work on existing code open the code.** "Fix the failing tests" or "add a dark mode to the app" was treated as a general question and answered without looking at a single file.
- **Plugins can be added, changed, switched off and removed while Layla runs** (Plugins screen), and their tools work: every tool a plugin added used to be refused as unknown. A plugin can no longer replace a built-in tool, and looking at the dashboard no longer runs plugin code again.
- **Tools can be switched off for everyone** in Reserved tools. One that is off stays off; basic file and memory tools used to come back.
- **Contradicting memories can be settled** from the memory self-check: keep one, the other, or both. A forked chat can be compared with its original (⇄), past decisions can be searched, and a learned skill can be forgotten.
- **Aspects can be switched on and off while Layla runs.** One that is off takes no questions and joins no council; her memories stay.
- **Goals get a screen.** Add goals, note progress, and finish, pause, resume or drop them.
- **Fixed: aspects preferred tools that do not exist**, and the top bar cut off its right-hand buttons in windows narrower than about 1210 px.
- **Tools can be reserved for certain aspects.** `aspect_tool_locks` (or `PUT /aspects/tool-locks`) keeps a tool, a group or a feature to the aspects you name. Set it under "Reserved tools". Nothing is locked by default.
- **Fixed: a scheduled task could skip approval.** `schedule_task` ran any tool by name, so a tool that asks for approval could be run through it without asking. Such tools, and tools you denied, can no longer be scheduled.
- **Two features get a screen.** "Automation rules" (when this happens, do that) and "How you work" (what Layla keeps in mind about you) existed only as an API.
- **Features that said yes and did nothing.** A connected Obsidian vault is remembered after a restart. Automation rules on "new file" and "on a schedule" now fire, and "reindex on commit" indexes the repo you committed to. Goals report an unknown goal or status instead of answering ok, and the Intelligence panel shows goal progress and decisions.
- **Settings that did nothing.** `force_full_pipeline`, `planning_outcome_bias_enabled`, `run_budget_summary_log_enabled` and `ui_theme_preset` now work. Fifteen others never had a feature behind them and are gone, including the avatar seed and style boxes; a test keeps new ones from creeping in.
- **The header named the wrong model.** With the managed model server it showed the unused GGUF file; `/health` now reports the model that answers.
- **Web search failed at random.** The default region made the search library call a Wikipedia address that does not exist, and that error could fail the whole search. It now uses a valid region and tries once more if every engine it picked fails.
- **Every ordinary G-code program failed validation.** The check read the standard first line `G21` (millimetres) as a `G2` arc with no feed rate, and `M30` (program end) as `M3` (spindle on). It now reads G-code words, so `validate_fabrication_bundle` and `cam_build_machine_intent` accept normal programs, and real problems are still caught.
- **Wikipedia lookups always failed** ("Expecting value: line 1 column 1"). Wikipedia now refuses the library's default User-Agent; Layla sends its own. "Lathe" also no longer returns the page for "Late": the exact title is tried before the library's guess.
- **Translation failed whenever Google throttled**, on the very first request. It now falls back to MyMemory's free service and, if both fail, says why for each.
- **check_ci accepts `owner/repo`**, as it always claimed; before, only a local clone worked. Private repositories use `GITHUB_TOKEN`.
- **json_query understands `users[0].name` and `$.users[0].name`**, not only `users.0.name`.
- **Grammar-constrained tool decisions could switch off for a whole session.** Layla checks once whether the engine is llama.cpp-compatible, and only then constrains tool decisions with a grammar. A check made while the engine was still loading failed and was remembered. Failed checks are no longer remembered.
- **Most tools were never shown to the model.** Calling every tool through the real model (Qwen4) showed that 94 of 196 plain requests ("Parse the G-code in part.gcode", "Search arXiv for …", "Look up Lathe on Wikipedia") were never offered the tool they asked for, so the model could only read files or answer from memory. The tool that matches your words is now always offered, still within your tools policy and the approval gate. Tool ranking also matched fragments of words ("ci" inside "specific"), which pushed the CI and GitHub tools into unrelated requests. On 40 newly worded requests, the right tool was offered for 17 before and 37 after.
- **Tools that need a library you don't have are no longer offered.** Object detection, scene detection, QR codes, calendars, the clipboard, desktop control, PowerPoint and DXF-to-G-code were offered without their optional library and failed when chosen. They are now hidden until it is installed, like the web tools already were.
- **The model's argument names are checked on every route.** Tools now receive arguments under the names they expect, whether called directly, in a plan or after an approval. The decision prompt lists each tool's argument names, and an obvious alias (`file` for `path`) is accepted. Before, an approved call could fail on a misnamed argument after you had approved it. Now a call that can't run is reported straight away and never queued for approval. `git_commit` defaults to the workspace repository.
- **Relative paths reach every tool.** With the workspace at the sandbox root, tools that don't resolve paths themselves (scene detection, project discovery, archives, databases, DXF/G-code inputs) looked in Layla's own folder. Relative paths are now resolved against the workspace for all of them. Git paths stay relative to their repository, and a GitHub `owner/repo` stays as written.
- **The model now sees what its tools returned.** Only results with a `content`, `output`, `matches` or `entries` field reached the model. Every other successful result (a document's text, spreadsheet rows, a file hash, a calculation) arrived as the single word "ok". The model then said it couldn't see the result, called the tool again until the duplicate guard stopped it, or wrote a pretend tool call in its reply. Successful results now pass their data (internal fields left out).
- **Folder listings reach the model in full.** A listing was cut at 300 characters (about six entries), so in a real folder the model missed most of it. Once it said a repository wasn't one because it never saw `.git`. Listings are now names with `/` after folders, within the normal budget.
- **"Remember this", "forget" and "recall" did nothing with a workspace open.** With a workspace selected, requests reach Layla with a workspace note in front, and the memory commands only matched at the very start. The model replied "Noted." and nothing was saved. They now work with or without a workspace.
- **Long research and "explain" requests were cut to their first 8 words.** The prompt optimizer's research and explain templates kept only the first 8 words of a request over 12 words and dropped the rest. A request to summarize five sentences reached the model as two and a half, and the reply was about something else. The optimizer can still add guidance, but it never drops your words now.
- **"Remember this: X" stored "this: X", and "Recall what you remember about X" searched for that whole phrase.** Only X is stored or searched now.
- **Replies no longer promise an action that never happens.** After a failed or partial step the reply said "Let me target it directly." or "Executing now." and the turn ended. The reply is now told nothing runs after it, so it reports what happened and what is still undone.
- **A tool's hint is no longer lost behind a long error.** `git diff` outside a repository returns its whole usage text, and the hint naming the right repository was cut off. Hints now come first.
- **"Recall" listed Layla's own reflections as memories.** Keyword search already skipped Layla's per-turn reflection notes, but vector search returned them by their text. Both sides now share one rule (`layla/memory/internal_rows.py`).
- **A failed tool call showed the model nothing.** If a failure came back with an empty output (most git errors), the model saw an empty line: no error, and not the hint naming the right repository. It guessed, or stopped with "let me check repo/". Failures now always show their error and hint, plus any output they did produce.
- **`run_python` without a working folder was refused, and the model then made up the output.** A left-out `cwd` now means the workspace, like a left-out repository.
- **A search term under another name reaches the tool.** `search_codebase` called with `query` instead of `symbol` was refused. Argument names are repaired the same way at decision and call time: exactly one missing argument and exactly one alias of it, otherwise nothing is guessed.
- **Clustering a CSV by name works.** `cluster_data(data="data.csv")` used the file name as the data. A table file given as the data (in the workspace) is now read.
- **Ingested docs and chat exports are no longer at risk of being committed.** `knowledge/_ingested/` was not in `.gitignore`.
- **git on the wrong folder says where the repository is.** "Not a git repository" now lists the git repositories directly inside the folder, so the model can retry with the right one.
- **Tool choice reads what you asked, not what you pasted.** File names, URLs, quoted text and the material after "Summarize this:" were scored like instructions. So "sha256 of data.csv" offered the CSV tools, and a Wikipedia link offered Wikipedia search instead of link extraction. Also fixed: word forms like *renaming*/*rename*, and phrasings like "which tool should I use", "how long will part.nc run" and "what's changed in the repo". Of 196 sweep requests, every one whose tool can work in this setup is now offered that tool or an accepted alternative. 38 of 40 held-out rephrasings are offered; the other 2 are tools hidden for missing libraries.
- **Pretend tool calls are removed from replies.** A ```` ```tool ```` block or `<tool_use>` tag written into the answer looked like an action but ran nothing. Real code blocks are kept.
- **A plan step that recovered counts as done.** A step failed if *any* tool call in it had failed, even when the model fixed its argument and the next call worked, or when the "failure" was the guard blocking a repeat. Tools the planner filled in by itself were also treated as required. Each of these sent finished steps into minutes of retries.
- **git:**
  - When git fails, the model is told git's reason. Before, it got an empty failure and repeated the call.
  - Staging uses the files you name.
  - Cloning works from a local repository given relative to the workspace.
  - A git or project tool given no repository uses the workspace (project memory had been written to another project).
- **File search and patches use the model's arguments.** "Find all .py files under proj" no longer searches for "proj.". `apply_patch` no longer tries to patch a file called "workspace:" taken from the workspace header line.
- **Video frames without ffmpeg.** `extract_frames` uses OpenCV, which every install already includes, when no ffmpeg program is installed. That's the default on Windows; before, it just failed.
- **Short requests no longer turn into failing multi-step plans.** "Summarize this in 2 sentences" or "Analyze the G-code in part.gcode" was sent to the planner, because the decision about whether to plan read the request *together with* the workspace line and retrieved memories. Every step then failed, retries took 3–5 minutes, and the reply was a list of `step_failed` lines. Planning now judges only your words. If a plan does run and none of its steps work, Layla answers normally instead of showing the failed plan.
- **The hardware benchmark no longer loads a second model.** With the model server running, "benchmark this machine" loaded the old local GGUF inside Layla's own process (+8 GB of RAM with the GPU already full). That starved the engine until it refused every request, and the tool's timeout didn't stop the load. It now times the engine that actually answers. Nothing loads a local model while a model server is in use.
- **git status / diff / log / branch use the repository you name.** They ignored the model's arguments and always ran in the workspace root, so asking about a repo in a sub-folder failed with "not a git repository".
- **A spreadsheet with empty cells no longer breaks the reply.** Empty cells came back as NaN, which can't be sent as JSON, so the whole request failed (HTTP 500, empty reply). Tool results now carry `null` instead.
- **Arguments in an unambiguous different shape are accepted:** a dict or list sent as JSON text, `value` for the identity tool, `encoding` for base64's `encode`, `integrate` for `integrate.quad` with the function written as a `lambda`, and a one-item list for an economic series.
- **Tools that can't work are not offered:** tools whose setting is off (Elasticsearch, the MCP client, skill-pack execution, a CAM bridge URL) and a formatter with neither ruff nor black installed.
- **`structured_llm_task` accepts the expected shape as an object**, not only as text (it crashed with `'dict' object has no attribute 'strip'`).
- **When the model engine refuses a request, you see why.** Basalt's RAM guard stopped 147 requests in a row ("RAM low … request stopped"), and Layla showed only "HTTP Error 500 … Is the model server running?" (it was). A failed streamed reply showed nothing at all. Both now show the engine's own reason. The refusals happened because Basalt fills RAM until exactly its guard's reserve is left, so anything that grows later (Layla loading a voice, vision or embedding model, a browser) pushes it under. A bigger reserve only moves the line (6 GB failed the same way). Layla now caps the RAM Basalt uses for model experts (`model_server_ram_budget_gib`, default 4, lowered automatically on a machine with less RAM). The rest are read from the SSD. Measured with Qwen4: same speed, about 4 GB of headroom above the guard instead of none.

### Fixed — the agent didn't use its tools with a real model
Found by driving the real app with the real model (jinx-20b) rather than the test suite, which mocks the model. Asked to read a file, Layla answered without reading it and printed `read_file("…")` as text. Asked to create a file, it didn't, then said it had.
- **New users got an agent that avoided even read-only tools.** On a fresh install every operator is "unknown", and the new-operator caution told the model to prefer answering over using tools. The caution now covers *changes* only (writing, running, deleting, installing). Reading and inspecting are always allowed.
- **Retrieved memories could make write requests read-only.** Tool selection classified the request *after* memories were appended to it. Past 400 characters that read as "reasoning", whose tool set is read-only, so `write_file` was never offered, and it got worse the more Layla remembered. Tool selection now classifies your message alone.
- **gpt-oss models (Jinx, gpt-oss-20b) now get their own chat format.** Raw text left them mid-reasoning. On the real decision prompts the right tool *and* file was picked in 2 of 6 cases before and 5 of 6 after. Other models are unchanged.
- **Correct tool calls are no longer thrown away.** A decision like `{"action":"write_file", …}` (the tool's name in `action`) was rejected, and the turn fell back to a reply that only *described* the write. A decision's "thought" could also run past its token limit and cut off the JSON. Both now parse.
- **Explicit file requests now pick the right tool.** Prompt wording couldn't make the model choose `write_file`: it picked "think" or "reply" in every sample, though it fills a write's path and content correctly once it does. Now, if your message asks to create one named file (and writes are allowed), the first step must be a `write_file` call, and the model only fills in the path and content. If your message names a file that exists in your workspace, the first step reads it. The approval gate is unchanged: the write is queued, and nothing touches disk until you approve.
- **The reply answers what you asked.** When the model "revised the objective", its rewrite replaced your message in the reply prompt. "Say hello" was answered with "Probe_token.txt exists.", and "What sentence did I ask you to remember?" with a line from Layla's own instructions.
- **Layla no longer recalls her own bookkeeping as memories.** After every turn a "reflection" was saved alongside your learnings and recalled into later prompts as if it were a fact about you. One reply was literally "list_dir succeeded; Task completed | … outcome_score=0.85". Reflections are still kept for self-improvement, but no longer recalled into conversations.
- **"The workspace root" works.** The model addresses it as `/`. On Windows that meant `C:\`, so listing failed ("Path not found") and the reply said the workspace was empty.
- **Asking for approval no longer disables writing.** An approval waiting for you was scored as a failed tool call. That dropped the turn's score low enough that, in the same conversation, the next request had every write tool withheld. Only tool calls that actually ran are scored now.
- **A reply can no longer claim a write that didn't happen.** If you asked to create a file and nothing was written or queued for approval, the reply now ends with "Note: no file was written in this turn…". Before, one reply said "File created." with nothing on disk.
- **Tools never read paths out of Layla's own notes.** When the model gave no path, the fallback searched the step's working text and passed `list_dir` the "path" `far]:` (from "[Tool results so far]:"). Fallbacks now search only your message.
- **Correct answers were being thrown away.** The model often began its reply by repeating the tool call it had just made (`{"action":"tool",…}`), then gave the real answer. The reply cleaner treated the whole reply as junk, so "List the files in my workspace" came back as "Ready. What do you need?" in 3 of 4 tries. The repeated line is now removed and the answer kept. If a reply is still empty after a successful listing, the listing itself is shown.
- **"Create a file named X" no longer depends on how the previous turn went.** If the conversation's last turn scored badly (it hit the tool limit, timed out, or a tool failed), every writing tool was removed from the next turn, including when you explicitly asked for a file with writing allowed. Live, 1 of 3 identical requests replied "banana" and wrote nothing. An explicit request is now always offered the write; you still approve it. Layla's automatic look at a file before touching it also no longer counts as "work already done" for the verify-first rule.
- **Tool-reliability learning finally has data.** Learning reads only tool calls known to come from real use, and the label was set only on a path the agent never takes: all 114 recorded calls on the test machine were unlabelled, so the feature never saw anything. Layla's own calls and the ones you approve are now labelled. It also judges each tool on its last 100 uses instead of all time, so a bug that is since fixed can't keep a tool marked unreliable forever.
- **An updated fact replaces the old one in recall.** When Layla merged similar memories, she put the oldest first: "my favorite color code is teal-d2c3" plus the update "...teal-ebab" became one memory that led with the old value, and she answered with the old value. A later merge could drop the newest value entirely. The newest statement now comes first, and an older value of the same fact is dropped (kept as "Earlier: …", the model still picked it).
- **In the web UI, asking about a file reads it.** The UI doesn't send a workspace folder (it uses the default one), and the "named file means read it first" rule only looked at the request's folder. So in the UI, "What is the secret token in probe_token.txt?" got no read and an invented answer. The rule now uses the same default folder the file tools use.
- **A turn waiting for approval says so** ("I need your approval before I run write_file on notes.txt…"), instead of "Ready. What do you need?".
- "Does this direction align with your goals?" is no longer appended to ordinary answers.

### Privacy
- **The vector database no longer tries to send usage telemetry.** ChromaDB's default settings turn on anonymous PostHog telemetry. Sending only failed by accident, because of a library version mismatch. Every ChromaDB client is now created with telemetry off, and a test fails if new code goes around that.
- **Layla no longer contacts huggingface.co on every start.** Loading the embedding model by name made the HuggingFace library check online for a newer version each launch, even with the model already downloaded, and startup stalled when offline. Layla now loads the copy already on disk and only downloads it the first time.

### Fixed — other
- **Plans actually have steps.** The planner pulled the JSON out of the model's reply with a pattern that stopped at the first `]`, which is inside the first step's tool list, so every model-written plan came back empty and could not be approved. The same mistake was in plan templates, strategy selection and research output parsing; all now use one parser that reads the complete JSON value.
- **A planned request no longer freezes the server.** With plans working, a request that got planned ran its steps on other threads, and each step waited for the one run slot its own parent was holding. Every planned request hung forever. Steps of a run now go through their parent's slot. Short "coding" questions ("What is my favorite color code?") also no longer get turned into multi-step plans just because they mention code; a plan now needs a genuinely complex or long request.
- **Layla runs a command you ask her to run, instead of inventing its output.** Asked "Run the shell command: git --version" with running allowed, she ran nothing and replied with a made-up result. An explicit request to run a command now uses the shell tool (you still approve it), and if nothing ran, the reply says so.
- **Text-to-speech no longer hangs.** The second spoken reply froze `/voice/speak`, because the Windows speech engine was shared between server threads. Each synthesis now runs in its own short-lived process and is stopped if it takes too long.
- **Voice input works.** Every transcription returned nothing. faster-whisper's audio decoder passes an argument newer PyAV versions removed (so this hit every fresh install), and on a GPU machine Whisper picked CUDA and then couldn't find CUDA 12's cuBLAS. Layla now decodes the audio itself and falls back to the CPU when the GPU runtime is missing. Verified by speaking a sentence with text-to-speech and getting the exact sentence back.
- **Seven tools that failed when actually run now work.** Found by executing every registered tool for real (184 of 207; the rest send data outside the machine or drive the desktop): `fabrication_assist_run` passed an argument its target doesn't accept and had never returned a result; `merge_pdf` used an API removed in pypdf 5 and claimed "pypdf not installed"; `run_tests` ran whatever `python` was on PATH (here a Python without pytest; on an installed copy possibly none), and now uses the project's own venv or Layla's interpreter; `timestamp_convert` rejected ISO times ending in `Z`; `translate_text` crashed on a rate limit instead of reporting it; `plot_chart` rejected a plain list of numbers; `code_format` failed with an empty error when its formatter wasn't installed, and now falls back between ruff and black and says when neither is installed.
- **Telling Layla a new value replaces the old one.** Facts of the form "<subject> is <value>" with a subject of three or more words ("The operator's favorite color code is teal-ae0a") now replace older values of the same subject, both in memory and in the knowledge graph. Before, contradictory values piled up and the model blended them ("teal-c2ad. Earlier, it was teal-7c2c; now it's teal-ae0a"). Short subjects ("The user is a developer" / "The user is from Berlin") and statements without "is" ("I like Python" / "I like Rust") are never treated as updates.
- **Correcting a fact works.** `POST /learn/correct` failed on every call (it updated a column the table doesn't have). It now stores the correction through the normal save path, honoring encryption, and removes the old fact and its search entry.
- **Finished background tasks can be read back.** Checking a finished task's status failed with a server error (part of its stored state couldn't be converted to JSON), so the UI could never show a background task's result.
- **UI updates reach the browser immediately.** The web UI's CSS and JS were served without a cache header, so browsers kept running the old versions after an update. Assets now revalidate on every load (a cheap 304 when unchanged).
- **"/workspace" means the workspace.** The model sometimes calls the workspace root `/workspace`, which pointed at a non-existent subfolder, so "List the files" replied that the workspace path was invalid. That name and the workspace folder's own name now mean the root, unless a real subfolder by that name exists.
- **Short requests no longer trigger an extra planning call.** The "is this a broad task?" check counted the `[Active workspace: …]` prefix toward its length limit, so every request with a workspace ("Say hello" included) ran an extra ~4 s model call. Its sub-goals were then injected into the turn. Only your own words count now.
- **Layla no longer holds a second copy of the model in RAM.** With every layer on the GPU, the memory-mapped model file stayed resident anyway: +16 GB of host RAM for jinx-20b, which pushed a 31 GB PC to 95% (lag, and Layla's own overload check refusing turns as "system busy"). A fully offloaded model now loads without it: +2 GB, and it loads faster (7 s vs 12 s). Partial and CPU loads are unchanged; set `use_mmap_full_offload` to keep the old behavior.
- **Replies start about twice as fast after the first turn.** Every reply re-processed its whole ~3,000-token prompt (~20 s on this GPU), because the stable part of the prompt changed every turn: a live "(74% of 274 interactions)" counter, the per-turn task placed mid-prompt, and the same sub-objectives repeated in the scratchpad. The stable part now stays identical, and the prompt-prefix cache is on by default: about 10–13 s.
- **Layla's own bookkeeping no longer leaks back in as "facts".** Before reflections were excluded from recall, memory distillation merged them into ordinary memories, which then appeared in prompts as "Personal context: Learning: Reflection (…)". A one-time migration re-tags them, and distillation never merges them again.
- **A llama.cpp server gets the same tool-call safeguards as the built-in model.** With `llama_server_url` set, decisions ran unconstrained and an explicit "Create a file named …" was never forced into a write: live with Qwen4-35B-A3B, the model showed the content and asked "Want me to write it?". Layla now detects a llama.cpp server (its `/props` endpoint) and sends it the same decision grammar and forced first tool. Other OpenAI-compatible servers are unchanged and never receive llama.cpp-only fields.
- **Thinking models on a server are no longer silent.** A model that spent its whole token budget on hidden reasoning returned an empty answer, which became "Ready. What do you need?". On a llama.cpp server Layla now asks the chat template to skip thinking (`remote_disable_thinking`, on by default), and if a reply is still reasoning only, it says so and how to fix it.
- **Plan steps see their own tools.** A plan step is offered exactly the tools its step allows (plus a plain reply), instead of the whole request's tool set, which the step's allowlist then refused.
- **The workspace path no longer steers tool choice.** Tool routing read the `[Active workspace: …]` line as part of your request, so a workspace folder named like `data_x` routed "Create a file …" to the data tools and hid `write_file`.
- **A tool call marked "done" still runs.** A decision that chose a tool and also said the task was complete (`objective_complete`) was treated as "just reply": live, "Create a file named w.txt …" produced a correct `write_file` that never ran, and the reply said nothing was written. The tool now runs (writes still wait for your approval).
- **Asking to change a file offers the tools that change it.** "In cfg.txt change the color from blue to green" was offered only reading tools, so the model re-read the file until the loop guard stopped it. An edit request naming an existing file (with writes allowed) now gets `replace_in_file` and `write_file`, and counts as an explicit request, so a poorly scored previous turn can't withhold them.
- **A rejected tool call says what was wrong.** The model saw only `tool_args_validation_failed`; it now sees the missing argument and every argument the tool needs, so it can correct the call. A blocked repeat call now says the earlier result is already available.
- **A model server that refuses grammars is asked once.** Basalt answers a request grammar with HTTP 400 unless started with `--gbnf-grammar on`; Layla now stops sending them after the first refusal and logs how to enable them.
- **Answers work on servers that cap stop strings.** Basalt (like OpenAI's own API) rejects more than 4 stop strings; Layla sends 27 anti-echo stops, so every streamed answer was a 400 and the operator saw "Sorry - I couldn't generate a response". Layla now remembers the cap per server and sends the first ones, and a rejected request logs the server's reason instead of a bare "Bad Request".
- **Relative paths mean your workspace, everywhere.** With the chat's workspace a sub-folder of the sandbox, file tools looked in the sandbox root while the approval preview looked in the workspace: `read_file notes.md` missed the workspace's file, and an approved write could show the diff of one file and write another. Relative paths are now joined to the workspace once, before any guard, preview or tool sees them; the sandbox boundary is unchanged.
- **Reply suggestions are for you, not the model.** The inline "Next:" line could say "you used `list_dir` repeatedly - consider a helper script", advice about the model's own tool calls. Those agent-facing hints are gone; the line now appears only for something you can act on (a step that failed, the DXF->G-code workflow, test/docs/refactor follow-ups).
- **Running low on memory no longer unloads the model.** numpy's "Unable to allocate ... for an array with shape ..." matched the corrupted-KV-cache check (it looked for the word "shape"), so one failed allocation dropped the working model and the retry tried to reload 12 GB into the same memory pressure - about 25 s of "the LLM could not be loaded". Out-of-memory errors are now reported without a reload; real cache corruption still rebuilds.
- **The structured (instructor) decision path holds the generation lock.** It generated on the shared local model without the lock every other caller takes, so it could run at the same time as a background generation. The lock-coverage check now counts every reference to a native generation method, not just direct `create_completion` calls.
- **A reply that copies the tool-results block is shown readably.** A model could answer with the prompt's own data line (`list_dir: [{'name': ...` cut at 300 characters); Layla now renders that result as a list or file contents instead.
- **No second copy of the model with a remote server.** With `llama_server_url` set, startup still loaded the GGUF in-process. Pre-warm now only runs for the in-process backend.
- **No wasted retrieval call on an empty memory store.** HyDE generated a hypothetical answer (an extra model call each turn) even when there were no stored memories to search, and asked about the `[Active workspace: …]` line instead of your words.
- **Garbled characters removed from prompts and tool messages** (mis-encoded arrows and dashes, e.g. `ÃÃ¥Ã` in the step summary).
- **The shell tool accepts every argument shape it can run.** Its argument check required `argv`, while the tool itself also takes `command` or `cmd`, so valid calls were rejected before they ran.
- **No more hidden model work after every message.** After each request, Layla ran a 400-token "project discovery" completion in the background and threw the result away. It kept the GPU busy between turns and made your next message wait behind it ("project_discovery timed out" in the log). It no longer runs per request; the explicit discovery action still works.
- **Questions that need no tools answer faster.** When the model kept choosing "think", Layla allowed 8 in a row (about 26 to 107 seconds for "What is my favorite color code?") and then ended the turn as a failure, which also restricted the next turn. After 2 she now answers from what she has, as a normal finish.
- **Model routing follows what you asked, not Layla's persona.** The classifier read the start of the whole prompt, which is persona text, so even "Say hello" was routed as a coding task. With a code model configured, every turn went to it.
- **A missing routed model is reported once, not about 4 times per turn.**
- **The model's own "revised objective" no longer replaces yours.** It was often the model's answer ("The secret token is TOK-…") and became the objective that later decisions, verification and reflection worked from. It is now kept as a labelled note next to your message.
- **Reference docs are no longer pushed out by the knowledge graph.** On small context windows, a one-line graph association took the last of the budget, and anyone with a knowledge graph got no reference docs. The docs now get budget first.
- **Features now look in the right folders.** Several modules computed Layla's folders one level off. Background subprocess workers pointed at a script that doesn't exist. `/doctor` checked a config file that never exists and the wrong database and models folder. Plugins in `plugins/` and markdown skills in `skills/` were never loaded. LAN discovery announced version 0.0.0. About 20 tool functions also added an internal folder to the front of Python's import path on every call. All of these now use the single owner of each path, and a test checks every such constant. The example plugin moved to `plugins/_example`; `_`-prefixed plugin folders are examples and are never loaded.
- **The getting-started tour no longer covers the message box.** It sat on top of the input, so a first-time user's typing and Enter did nothing until they clicked through every step. It now sits under the top bar.
- **Two model calls no longer run at the same time.** The agent's tool decision and the after-turn memory extraction called the model directly, without the lock every other model call holds. A background extraction from one turn could then run on the model while the next turn was deciding, which can corrupt that decision (and, in native code, memory). Every model call now goes through one lock.
- **Cached answers work.** Reusing a cached model answer crashed instead of returning it (an internal context token was reset twice), so every cache hit failed. Project discovery, which asks the same question each turn, failed on every turn after the first.
- **The server log no longer fills with "Unknown event_type" warnings.** 17 of the 26 event types Layla records were missing from her own list, which logged about 15 false warnings per turn and buried real ones.
- A scheduled job turned `lens_knowledge/sources/README.md` (folder docs) into a "README" lens that was injected into prompts as domain knowledge.
- LAN discovery advertised port 8000 even when Layla was running on another port (after moving off a busy 8000, or started with `--port`), so other devices were sent to a dead port.
- Fresh installs no longer send coding requests to Magicoder, a model nobody had downloaded. The shipped example config pre-selected it, causing a fallback and a warning on every coding turn.
- The self-test (`scripts/selftest.py`, also run by the GPU setup) passed a "reply" made of raw chat-template tokens. It now fails, naming a prompt-format mismatch.

### Fixed — features that never worked on an installed copy
The installer puts Layla in `C:\Program Files\Layla`, which a normal Windows user can't write to. Every feature that saved something inside that folder failed on every installed copy, while all the tests (which run from source) passed. That data is now saved in your own Layla data folder (`%LOCALAPPDATA%\Layla`). Running from source is unchanged.
- **Approvals.** Any tool that needs your approval (writing a file, running code, restoring a file checkpoint) crashed the turn instead of asking you. Approve, deny and the audit log failed the same way.
- **Knowledge:** chat imports, saving fetched web pages (`fetch_url(store=True)`), saving crawled pages (this one failed silently), document ingestion, the Obsidian vault, and restoring a memory backup. Knowledge now lives in your data folder, starting with a copy of the knowledge that ships with Layla. Upgrades refresh the shipped files, and files you added are never touched.
- **Research missions** (including their sandbox), **browser tools** (screenshots and profiles), semantic code search, installing skill packs, LAN pairing and cluster settings, the execution and event logs, and the KB builder.
- The scheduled clean-up of old research output deleted from a folder nothing writes to, so it never removed anything. It now cleans the right folder.

### Release engineering
- The clean-machine install test now also checks, on a fresh VM, that an approval gets queued and listed and that a knowledge import works.
- A new test fails if new code writes into the install folder without going through the data-folder helpers.
- Fixed a unit test that killed whatever real process happened to have PID 4242. It took down the Windows CI job (and could kill one of your programs if you ran the tests). The Playwright install step now retries on a network blip.

## [1.7.6] — 2026-09-25

### Security
- **Web content can no longer pose as instructions.** Everything fetched from the web (page fetches, browser page text and form results, search results, Wikipedia, arXiv, RSS, crawls, raw HTTP requests, research-plan article fetches) is now fenced as untrusted data, with injection markers ("ignore previous instructions", fake role labels, etc.) redacted, including inside individual search hits.
- **An inference API key is only ever sent to the server you configured.** It's never attached to failover URLs on other hosts, and you get a warning if it would travel over plain `http://` to a non-local machine.
- **A fresh install stays in the safe content mode until you make the first-run choice.** Two paths used to turn uncensored mode on before you'd chosen: the model-provisioning config writer, and one prompt block that read the raw setting.

### Added
- **Use an authenticated OpenAI-compatible server (a cloud model, or a secured vLLM).** Set `inference_api_key` and Layla sends `Authorization: Bearer …`. The key is kept in the OS keyring and hidden in Settings. Local stays the default.

### Fixed
- **Installed builds saved models outside Layla's data folder.** On first launch the per-user config was copied from the example, which pins `models_dir: ~/.layla/models`, so downloaded models landed in `~/.layla` instead of `%LOCALAPPDATA%\Layla\models`, and uninstalling ("delete Layla data") left gigabytes behind. New installs now keep models in the data folder. Existing configs aren't changed and their models are still found. (Found by the new clean-machine install gate.)
- **Multi-minute stall on the first message in a Python project.** Code analysis read and parsed every file inside `.venv` and cache folders on every turn. They're skipped now (measured: 400 s+ → 7.5 s).
- **GPU install:** re-running the installer now actually switches a CPU install to the GPU build. Enabling the GPU no longer aborts halfway and leaves the CUDA files missing. If the GPU self-test fails it retries with partial offload. The installer only says "runs on your NVIDIA GPU" after checking that it really does.
- **Config files saved with a byte-order mark (BOM) are now read correctly by the install-time tools too** (GPU setup, model provisioning, docs download), matching the app itself.
- **`max_mission_steps` now takes effect.** Three settings that did nothing were removed from the example config, and the tool count in the docs is corrected to 207 everywhere (a test now pins it).

### Release engineering
- **New clean-machine install gate.** Every release is now installed on a separate fresh Windows VM with no repo and no Python, and has to complete a first-run model download and a real model reply before it can publish. The same gate also runs on PRs that change packaging.
- The two real-model CI checks now actually run the model. Before, they passed without loading anything: the smoke test couldn't find the model and skipped, and the loop test counted `error` as a pass.
- Fixed two flaky tests, both caused by leftover background threads. A test's background writes could land in the next test's database; the `isolated_db` fixture now waits for them to finish.

## [1.7.5] — 2026-08-26

### Fixed — full end-to-end verification pass (6 parallel subsystem audits, every finding independently confirmed)
- **Installer shipped without the knowledge base or personality.** The payload was `git archive HEAD agent personalities`, which omitted the root-level `knowledge/` tree (92 files, incl. the 1.7.5 knowledge packs) and `personality.json` — so every `.exe` install ran with no knowledge injection/indexing and no personality, silently. Both now ship, and the packaged-smoke gate asserts their presence so it can't regress.
- **Remote clients could enable plugin code execution via `POST /settings/themes`.** The themes endpoint wrote security-critical flags (`plugins_enabled`, `mcp_client_enabled`, `remote_enabled`) with none of the `_REMOTE_PROTECTED_KEYS` guard that `POST /settings` enforces, and it's remotely reachable. It now applies the same `is_direct_local` refusal. (Regression-tested: remote → 403, local → allowed.)
- **A failed vector write silently orphaned a learning forever.** `add_vector` swallowed the store exception and returned a fake id, so the learning recorded a non-existent embedding and `needs_reindex` stayed 0 (never self-healed). It now re-raises so the caller's `needs_reindex` recovery fires.
- **A network blip mid model-download could commit a corrupt GGUF.** Resume appended at end-of-file from a smaller `meta` offset (duplicating bytes), and read errors weren't caught. Resume now truncates to the checkpoint offset before appending, and a mid-stream read error checkpoints and fails cleanly so the next run resumes correctly.
- **A stuck model could spin ~15 min instead of answering.** A decision carrying a `revised_objective` every step bypassed every iteration backstop; it's now counted toward the same no-op spin cap as `think`/`none`, ending in the forced wrap-up answer.
- **`safe_mode` floor now gates every approval-required tool** (not only the `DANGEROUS_TOOLS` subset) — `invoke_skill`, `type_text`, `click_ui`, etc. no longer auto-approve under `tool_approval_bypass` while `safe_mode` is on.
- **BOM-tolerant config everywhere:** the setup-status, setup-download, and other config readers now read `utf-8-sig` (the load-config fix wasn't propagated), so a BOM'd `runtime_config.json` no longer wipes settings or falsely reports "no model".
- **`/v1/chat/completions` no longer keeps generating after a client disconnect** (client-abort wired + keepalive), and **`/obsidian/writeback` returns cleanly on a non-numeric `n`** instead of 500.
- **Duplicate health polling in the Web UI:** the legacy-poller kill ran before it was defined, so the old `/health` loops ran alongside the new poller (2× requests, no tab-hidden pause). Fixed the ordering.

### Added
- **Knowledge packs + presets.** Curated domain knowledge under `knowledge/packs/` (core, fabrication, embedded, engineering, research, reasoning, psychology). Pick a bundle via `knowledge_preset` (companion / maker / engineer / researcher / everything) or an explicit `knowledge_packs` list; `core` is always on and your loose `knowledge/` files are never filtered.
- **Settings → Knowledge packs** UI (preset dropdown + per-pack toggles + live indexed-chunk count) and `GET`/`POST /knowledge/packs`. Toggling a pack re-indexes scoped, so disabled packs drop out of search.
- First-run wizard maps your purpose choice to a starting preset.
- Config: `knowledge_min_similarity`, `knowledge_preset`, `knowledge_packs`.

### Fixed — a fresh install now launches, remembers, and answers (all verified against a real packaged build)
- **Packaged app could not start (boot crash).** With the bundled embeddable Python, the launcher ran the engine as `python -m uvicorn main:app` and relied on `PYTHONPATH`/cwd to import `main` — but an embeddable Python runs *isolated* (a `python*._pth` file), so it ignores `PYTHONPATH` **and** `-m` does not add the working dir. `main:app` was unimportable and the engine died before `/health`. The launcher now starts uvicorn via an explicit `sys.path` bootstrap, verified against a real embeddable Python. The startup error handler is also crash-proof now (`layla.exe` is `console=False`, so `sys.stderr` was `None` and the handler double-faulted, hiding the cause), and the launcher never mistakes the frozen `layla.exe` for a Python interpreter.
- **Semantic memory was degraded on every fresh install.** `model2vec` (the default, torch-free embedder) was in `pyproject.toml` but missing from `agent/requirements.txt` — the list the installer's embedded Python actually installs. Without it, embedding fell through to `sentence-transformers`, which on a fresh box pulled a newer `transformers` and died with `ImportError: is_torch_npu_available`, leaving keyword-only memory. Added `model2vec>=0.5,<1`; verified in a real embeddable-Python payload (embedder loads `potion-base-8M`, no torch).
- **"Service temporarily unavailable" with a model already installed.** A `runtime_config.json` written with a UTF-8 BOM made the JSON loader raise and silently fall back to defaults (`model_filename` → `your-model.gguf`), ignoring the real model. The config loader now reads `utf-8-sig`, tolerating a BOM. Regression-tested.
- **Knowledge retrieval now fires for practical questions**, not just "research/explain" phrasing. A relevance floor (`knowledge_min_similarity`, default 0.40) keeps chit-chat turns clean. Corrected docstrings that claimed knowledge RAG is Chroma-only (it works on the compiler-free fallback store).
- Context pollution: stale tool count (157 → 204), 13 dead doc links removed, stale planning-doc counts fixed, `services/infrastructure/README.md` added.

### Release safety
- **Packaged-smoke gate.** The release build now runs the *actual* built payload (embeddable Python + frozen `layla.exe`) and fails the release unless the launcher reaches `/health` 200 **and** the embedder loads — so a non-launching or memory-degraded installer can no longer be published. The embedded-Python bundle also fails the build loudly if provisioning is incomplete, instead of shipping a dep-less runtime.
- **Repair tool.** `installer/Fix-Layla.ps1` (shipped + a "Repair Layla" Start-menu entry) recovers an install in place without a reinstall.

## [1.7.0] — 2026-08-06

The companion + polish + reliability release. Layla stops being clinical when you're hurting, the whole
interface can speak your language, and the app has been hardened against the failure modes that actually
break a local-first assistant.

### 1.7.0 patch — 2026-08-11 (same release): end-to-end reliability + safety hardening

An adversarial, run-it-don't-read-it verification pass (CPU **and** GPU/Blackwell, a live HTTP `/agent`
turn, and an install/config/detection sweep) fixed real defects a user could actually hit:

**Correctness / data integrity**
- **Memory recall no longer dies on a cold/offline embedder** — `retrieve_relevant_memory` now falls back
  to BM25/FTS as documented (it silently returned nothing before), and `search_learnings_fts` OR-matches
  query terms so natural-language questions actually hit stored facts.
- **`search_router`'s SQLite tiers were both dead** (a `limit=` vs `n=` kwarg mismatch + an import of a
  non-existent `get_db`) — keyword search returned nothing on any no-vector-store install. Fixed + a
  non-mocked guard test added.
- **Multi-agent stream dropped the operator's message on Stop** — `agen_ma` gained the BL-245 abort-persist
  its sibling paths already had.

**Safety**
- Latent **XSS** closed — the streaming reply sanitizer failed *open* when its global wasn't loaded; now
  escapes (fails closed). The streaming output guard also now fails closed, matching the input/JSON guards.
- Capability-manifest **disclosures are truncation-proof** — reordered disclosures-first so a tight head
  budget can never strip the "I CANNOT / BROKEN" caveats and leave only the positive claims.
- content_guard de-space evasion (`a k e y l o g g e r`) and url_guard CGNAT (`100.64.0.0/10`) closed.

**Robustness / UX**
- `save_learning` no longer spawns unbounded daemon threads (shared bounded pool).
- A hung embedder leg can no longer stall the whole turn (per-leg retrieval timeout).
- The hardware summary no longer mislabels **every** real install as a "sub-1B model" (it now resolves the
  real model path before sizing).
- A JSON typo in `runtime_config.json` no longer **silently** discards your config/model — it logs loudly
  and records the parse error.
- The interactive installer wizard now recommends a **hardware-appropriate** model (it was offering a 0.5B
  to a 16 GB-VRAM workstation).

**Internal / verification**
- `build_system_head` (the ~1,117-line per-turn prompt assembler) decomposed into six named,
  byte-identical helpers.
- Verified live on real hardware: CPU inference, GPU (Blackwell `sm_120`) inference, and a streamed HTTP
  `/agent` turn end-to-end.

### 1.7.0 patch — 2026-08-07 (same release)
- **No more phantom "REFUSED: Manipulation and Coercion" after a normal reply.** On the Lilith aspect a small
  model would answer a benign, playful, or affectionate message and then tack on a spurious refusal block,
  often rendered as a big markdown heading. Fixed in depth: the `[REFUSED:]` refusal *template* is no longer
  taught to any aspect (it was priming the model to complete one), the aspect's refusal instruction now
  excludes ordinary conversation and forbids emitting a refusal label, and the reply sanitizer strips a
  leaked `REFUSED:` block even when wrapped in markdown decoration (`## `, `**`, `> `).
- **NVIDIA GPU acceleration is now automatic.** The installer detects an NVIDIA card (`nvidia-smi`) and
  installs the CUDA build of llama.cpp so the model runs on the GPU, with an automatic CPU fallback if the
  CUDA build can't load. `-Accel gpu|cpu` (Windows) / `--accel` (Linux) forces it; already-installed users can
  run `install\enable_gpu.ps1` to switch on GPU without re-downloading the model.
- **Re-running the installer no longer re-downloads what you already have** — an existing `.venv` is reused
  and a present model is skipped, so installing an update is fast.
- **Complete uninstall** — `uninstall.ps1 -Purge` / `uninstall.bat purge` (Windows) and `./uninstall.sh --purge`
  (macOS/Linux) wipe everything the installer created (venv, models, data, config, knowledge, logs) with no prompts.

### Companion quality — the crown-jewel fix
- **Emotional messages now get warmth, not a task list.** An "I'm in pain about my relationship" message
  used to route to the task/coding blade under an anti-warmth output-discipline and come back clinical —
  advice lists, "draft her a message", "seek counseling" — and kept pushing a draft even after being told to
  stop. A new distress detector routes affective turns to the warm aspect (Echo) with a warmth-first
  discipline: validate first, stay present, no unsolicited plans/drafts/clinical advice, and honor "stop."
  Measured on the real conversation that surfaced this: companion-quality score rose from ~3.3/10 (refusing,
  draft-obsessed, looping) to a present, boundary-respecting reply.

### Chat fixes
- **Formatting no longer collapses when streaming ends.** A repetition-collapser was flattening every
  numbered list / multi-paragraph reply onto one line in the final frame; newlines are now preserved.
- **Stop button** actually aborts a streaming reply.
- **Edit an earlier message** — ChatGPT-style edit + regenerate-from-there.
- **No more phantom approvals.** The small model would propose `write_file`/`git_commit` on ordinary chat
  turns, each raising an approval prompt; mutating tools are now suppressed on non-agentic turns.

### Internationalization
- **The interface actually switches language now.** Previously shell-only — the whole navigation, every
  overlay-panel title, and panel interiors (input placeholders + action buttons) are localized, applied on
  mount via a central observer. German + Spanish/French/Italian/Portuguese fully translated; Japanese/
  Korean/Arabic/Russian/Chinese carry English fallbacks pending native translation.

### Reliability & operability
- **Governor no longer evicts the model while you're active.** It was unloading the LLM ~2 min after any
  system-wide keyboard activity, so the app felt "always down" and every message paid a cold reload. The
  model now stays warm (opt back in via `governor_unload_model_when_user_active`).
- Verified by a full crash-course: hard-kill mid-write → **zero corruption, in-flight writes survive,
  auto-recovers**; 1,000 chats / 500-message conversation / 10,000 indexed docs with clean integrity;
  1,600 concurrent config writes with no corruption; 14/14 malformed inputs handled gracefully; SQLi
  parameterized; corrupt config → defaults restored; migration is idempotent with zero data loss;
  fully offline after first-run.

### UI & onboarding polish
- Warmer, de-cluttered empty state; sentence-cased panel titles matched to the nav; in-panel explainers
  (Knowledge base / Background tasks / Journal / Deliberate); intake-quiz gained a companion half whose
  answers shape Layla's tone; English added to the language tutor; installer "no model" path points at the
  one-command provisioner.

---

## [1.6.3] — 2026-07-27

Finalization pass: make what Layla *says about herself* match what the code actually does, wire the last
inert producer, fix the learning-feedback loop end-to-end, and benchmark the whole thing on real CPU-only
hardware. The full test suite is green (4333 passed) and the shipping-model numbers are recorded.

### Honesty — the self-description manifest now matches reality
- Layla stopped **understating** herself. `.identity/capabilities.md` had frozen weeks earlier and was
  telling the model to *deny* capabilities that now work. Corrected against the code (and re-verified by
  driving the real path): **encryption at rest fires** for high-risk memories by default (a credential-shaped
  memory persists as ciphertext; ordinary memories stay plaintext — she no longer claims *everything* is
  encrypted, which would also be false); **LAN inference offload is wired** (off by default);
  spaced-repetition review over learnings, self-improvement from real telemetry, the entity-graph
  router+viewer, first-class custom aspects, two-way Obsidian sync, and `/v1`+Ollama honouring
  temperature/max_tokens are all now stated truthfully. The honesty guard-tests were updated to the repo's
  own "drive the fix, then flip the guard" pattern so the old lies can't return.

### The learning-feedback loop actually closes now
- **Outcome evaluations are written, read back, and cleared correctly.** The read used `.get()` on a
  `sqlite3.Row` (which has none), so every persisted outcome evaluation was silently unreadable across a
  restart — the "does it learn from how a turn went" loop had a broken read half. Fixed, and the liveness
  signal now fires once per committed turn (verified live: 6/6 turns in a real-model eval, previously 0).
- **`clear` now clears the durable record, not just memory.** Once the read worked, clearing only the
  in-memory copy left the append-only row behind and the next read resurrected it; `clear_outcome_evaluation`
  now deletes the row too. Pinned by a cross-instance regression test.

### Knowledge cross-device sync has a producer
- Built KB articles now persist into the node-syncable `knowledge_entries` table, so knowledge (not just
  learnings and memories) actually replicates to paired devices. The sync engine already handled the
  `knowledge` kind — it had simply never had anything to ship. Proven end-to-end (build → row → export).

### Benchmarked on this system (CPU-only, potato tier)
- **Coding pass@1: 100%** on both the core (10/10) and hard (12/12) tiers (Qwen2.5-Coder-3B), well past the
  0.60/0.50 CI floors. **Product turn:** hygiene clean 100%, routing streams 100% (no tool-thrash), 0 errors;
  median first-token ~47s / ~12 tok/s / ~65s per turn — the CPU-prefill reality. Retrieval recall ~3ms.
  Honest weak spot recorded: on CPU-class hardware the model under-calls tools (grounding ~33%) — a model
  ceiling, not a wiring defect (every offered tool executes+verifies when the model emits the call). Full
  numbers in `.planning/benchmarks/REPORT.md`.

---

## [1.6.0] — 2026-07-23

Everything below shipped since 1.5.0: the agent actually executes tools now (it never did before),
memory persists across a conversation, several silent failures were made loud, and the release
plumbing (CI, versioning, metrics) was repaired.

### Performance & memory (P13 Phase A)
- **Replies start ~35× faster after the first one.** Every call was clearing the KV cache before
  running, throwing away the prompt prefix the previous turn had just paid to compute. The stable
  part of the prompt is now prefilled once and reused: first token drops from **~22.6s to ~0.6s**
  from turn 2 onward. Cold start is unchanged. (`llm_reset_kv_each_call` restores the old behaviour
  if a backend ever needs it.)
- **She can see the conversation.** `convo_turns` shipped as `0`, meaning she could not read her own
  previous replies — every message arrived with no history at all, which is why she repeated herself
  and lost the thread. The default is now `6` and it is editable in Settings. **Existing installs
  keep whatever their config already stores**, so if yours says `0` you need to change it; the
  setting now explains its own cost (~1.9s at 2 turns, ~3.3s at 6 on a 4-core CPU box).
- **She knows who you are.** The context window on CPU machines went from 2048 to 8192, which
  roughly doubles the system prompt that survives truncation (~833 → ~1601 tokens). The practical
  effect: the details onboarding collected — your name, goals, communication style, humour
  preference, risk tolerance — were being written to disk, formatted correctly, and then cut off
  before reaching the model. They now arrive. More of her persona lands too, and the Missions
  planner no longer fails for want of context. Costs ~1.6s once per session and ~223 MB of RAM.
- **Fixed: the "lean prompt on weak hardware" setting never did anything.** `system_head_budget_ratio`
  is meant to give weaker machines a smaller prompt, but a `max(1024, …)` floor swallowed it — the
  two weakest tiers computed 450 and 573 tokens and both got clamped to an identical 1024. Every
  tier now gets a genuinely different prompt budget, and a test fails if the floor ever binds again.

### The engineering agent actually uses its tools now (P13 Phase E)
- **She reads your files instead of guessing about them.** Asked to read a file and report what's in
  it, she would answer confidently *without ever opening it* — inventing headings and contents. Two
  bugs caused it, and neither was the model: the dispatcher **threw away the file path the model had
  correctly chosen** and tried to re-extract it from the raw sentence (which only worked if the path
  contained a `/` or `\`, so a plain `README.md` always failed), and separately, any slightly-wrong
  argument name from the model **crashed the whole turn** before the tool could be recorded. Fixed
  both. Before: 104 completed runs over 16 days with **zero** tool executions. After: she opens the
  file and answers from its real contents.
- **If a tool can't run, she says so.** The fallback that handled "the tool didn't work" was writing
  an ordinary reply with no indication anything had failed — which is exactly how a file that was
  never opened produced a confident description of its contents. She now states that she couldn't
  read it, says what she tried, and asks for the exact path.
- **Better tool choices.** The decision prompt's examples led with "just answer" and included a
  worked example she sometimes copied word-for-word into unrelated answers. Tool examples now lead,
  and she's told plainly: if the request names a file, read *that* file rather than answering from
  memory.
- **Fixed: CI's lint gate had been failing.** 63 errors, one of which was a real crash-on-error-path
  bug. Now zero.

### Memory that actually persists (P13 Phase B)
- **Every aspect can remember you now, not just Echo.** Session memories were filed under a
  hardcoded `"echo"` regardless of which aspect you were talking to, and the reader looks memories up
  *by aspect* — so Morrigan, with 120 recorded interactions, could read exactly zero of her own.
  Five of six aspects had no episodic memory at all. Existing rows stay filed under Echo; new ones
  go to the right aspect.
- **Conversations no longer fall off a cliff at 20 messages.** Older turns were supposed to be
  distilled into a running summary. That summariser was gated on the conversation growing past ~4900
  tokens — but it watched a fixed 20-slot buffer that discards the oldest message when full, so it
  could never grow past ~1400 tokens and the gate never opened once. Anything older than 20 messages
  was silently deleted rather than summarised. Compaction now triggers on the buffer filling up,
  a few slots before anything is lost. **This also restores relationship memory, the timeline, and
  episode history**, which all sat behind the same gate. Cost: a background summary roughly every 16
  turns (a few seconds of CPU, off the reply path).
- **"File not found" now tells you where she looked.** If her workspace folder is empty, she says so
  and names the setting to change, instead of reporting a bare not-found. Worth checking if her file
  tools have never worked for you — on the developer's own machine `read_file` had failed 13 times
  out of 13 because `sandbox_root` pointed at an empty folder, and nothing ever said so.
- **Fixed: new installs shipped with conversation history switched off.** The example config that
  seeds a fresh install explicitly set `convo_turns: 0`, which overrode the corrected default — so
  the Phase A fix reached nobody. A test now fails if the example config contradicts a shipped
  default without a written justification.

### Accuracy & safety (P13 Phase B/D)
- **She no longer claims things are related to your question when they aren't.** The prompt included
  a "Knowledge graph associations" block, and when nothing in memory actually matched your request it
  fell back to listing the five most *recent* notes anyway — under a heading telling the model they
  were relevant. On a real machine that meant an ordinary coding question arrived alongside leftover
  test data and prompt fragments. The block is now empty when nothing matches, and single-word
  fragments no longer qualify as "knowledge". **This does not remove incorrect notes already stored
  in your memory graph** — if you have test data or wrong facts in there, they can still surface on a
  genuinely matching question.
- **The planner stopped learning from its own self-test.** Tool success/failure was recorded without
  any record of *who* ran the tool, so a capability sweep — 150 tools each fired once, all the
  file-related ones failing against an empty workspace — was indistinguishable from real use. It had
  taught the planner to avoid `read_file`, `file_info` and `list_dir`. Tool outcomes now carry their
  origin, and only real usage informs those preferences.
- **Reading your clipboard and capturing your screen now require approval.** `clipboard_write` was
  gated while `clipboard_read` was not, and `screenshot_desktop` wasn't gated at all — backwards,
  since reading whatever you last copied (often a password) and capturing your whole screen are the
  sensitive ones. Both feed into model context, memory, and logs.
- **Fixed a shell blocklist bypass on Windows.** A secondary code path let `cmd.exe`, `powershell.exe`
  and full paths through (it compared against bare names like `cmd`), while wrongly blocking innocent
  commands that merely ended in a blocked word. That path was a stale duplicate of a check that was
  already correct elsewhere; it has been removed rather than patched, and the shell now refuses to run
  at all if the sandboxed runner is unavailable.

### Added
- **Task-aware model routing**: when `tool_routing_enabled` and task models are configured, `autonomous_run` sets `model_override` from `model_router.classify_task(goal, context)`; `llm_gateway._get_llm()` loads per-GGUF path (primary + `coding_model` / `reasoning_model` / `chat_model`). `model_router.select_model()` ties `llm_model_coding` capability (Magicoder id) to benchmarks and `coding_model`.
- **`performance_mode`** (`low` | `mid` | `high` | `auto`) in `system_optimizer.get_effective_config()`: missing config defaults to `mid` (backward compatible); explicit `auto` maps from `hardware_detect` tiers. Adjusts `n_ctx`, tool limits, cross-encoder, planning depth, cognitive workspace (runtime only, never persisted).
- **`models` block** in `runtime_config.example.json` (`default`, `code`, `fast`, `fallback`) with `magicoder` alias → known Magicoder GGUF basename under `models_dir`.
- **`llm_model_coding`** capability in `capabilities/registry.py` (`magicoder`, `default_coding` impls).
- **Plugin YAML `capabilities`**: `plugin_loader` registers `CapabilityImpl` entries via `register_implementation`.
- **Startup capability benchmarks**: when `benchmark_on_load`, background thread runs `benchmark_suite` for `embedding` + `vector_search`.
- **`services/output_polish.py`** (`polish_output`) applied to final agent replies and SSE stream completion in `routers/agent.py`.
- **Web UI**: Stop button (`AbortController` on `/agent`), Regenerate label on retry; **`GET /platform/plugins`** includes `capabilities_added`.
- **Tests**: `tests/test_capability_routing.py`; `pytest.ini` timeout 120s for slow first embedder load.
- **LLM lock**: `threading.RLock` for `llm_serialize_lock` / `_llm_lock` to allow nested model load during `autonomous_run` without deadlock.
- First-run onboarding (4-step guided tour)
- Model readiness banner
- Keyboard shortcut reference in Help panel
- Improved error messages (`formatAgentError` for 500/503/network)
- Empty state copy for study plans and approvals panels
- Loading skeletons for Health, Models, Knowledge panels
- Focus management (input after send, restore on modal close)
- Responsive layout (sticky header, mobile sidebar with hamburger)
- Accessibility (aria-label on icon buttons, focus-visible styles)
- Typography scale (--text-xs/sm/base/lg, --heading)
- Try-this suggestions (quantum entanglement, Python hello world chips)
- Destructive action confirmations (clear chat, delete session)
- Undo toast for approvals (write_file, apply_patch)
- Input affordances hint (attach, paste, Ctrl+K)
- Aspect switching feedback toast
- Inline docs mount (`/docs`), Config Reference link in Settings
- Troubleshooting section in Help panel and README
- ChromaDB FTS fallback when vector store fails
- TTS degradation (speakReply wrapped in try/catch)
- Health dashboard (db_ok, chroma_ok, uptime)
- Logging (LOG_LEVEL, LAYLA_LOG_JSON env)
- Saved workspaces (localStorage presets)
- Custom prompt prefixes (config + UI)
- PWA manifest
- ChromaDB as sole vector store (FAISS dual-write removed); learnings now linked via `embedding_id`
- `instructor` integration for grammar-constrained JSON output in agent loop
- Embedding-based aspect routing via cosine similarity (replaces keyword substring scoring)
- Overlap-aware document chunking via `langchain-text-splitters`
- `nomic-embed-text` as default embedding model (768 dim, replaces `all-MiniLM-L6-v2`)
- Tool dispatch table replacing 700-line if-elif chain
- Paginated `/learnings` and `/audit` API endpoints
- `Dockerfile` and `docker-compose.yml`
- GitHub Actions CI workflow
- `pyproject.toml` with ruff config
- Knowledge graph edges via cosine-similarity linking
- Open WebUI integration documentation

### Fixed
- `migrate()` called on every DB function; now runs once at startup with version guard
- Mission state reset on every `/research_mission` call (broken resume); state is now preserved for `next_stage=True`
- `copy_source_to_lab` now excludes `.git`, `.venv`, `node_modules`, `__pycache__`, and files over 5 MB
- `allow_write=True` in research intelligence stages changed to `allow_write=False`
- Sandbox path check uses `Path.relative_to()` consistently (was string prefix match)
- Wikipedia slug construction now uses full topic name with proper URL encoding
- `apply_patch` now uses pure-Python `unidiff` library (no system `patch` binary required on Windows)
- Distillation re-embeds merged learnings into Chroma (previously vector store diverged from DB)
- `C:\github` hardcoded default paths replaced with `Path.home()`

### Changed
- Internal package renamed from `agent/jinx/` to `agent/layla/`
- MCP server renamed from `cursor-jinx-mcp/` to `cursor-layla-mcp/`; tool renamed `chat_with_jinx` -> `chat_with_layla`
- All identity references anonymized for public release
- Dependency pins tightened: `llama-cpp-python`, `chromadb`, `apscheduler`, `sentence-transformers`
- Removed unused `httpx` and `requests` dependencies

### Removed
- `personalities/ishtar.json` (NSFW merged into Lilith with keyword-toggle)
- `faiss-cpu` dependency
- Hardcoded personal paths and identifiers throughout codebase

---

## [1.5.0] — 2026-07-06

### Intelligence tier (W13)
- Visual understanding (local GGUF VLM + BLIP + Tesseract/EasyOCR, `analyze_image` tool, `/v1` image inputs), workflow **macros** + event-driven **automation**, cross-project reasoning, temporal timeline, decision memory, personal operating manual, explainable reasoning, skill acquisition, plugin SDK + MCP-only plugins, proactive goals, world-state model, learning-from-feedback, emotional presence.

### Models & install
- **Uncensored-first model picker** over the full 42-model catalog, hardware-filtered, with a RAM warning when a box is tight; HF-Hub download button; ONNX Runtime backend; benchmark-driven selection; multilingual response-language; first-class `/v1` params (Cline/Continue/Aider).

### Correctness & quality
- Reason-first routing so trivial Q&A is answered directly (not tool-detoured); a `/v1` backstop + output-discipline prompt + junk cleaner so internal markers never leak into answers; KV-cache prompt-prefix reuse.

### Security & release hardening
- `/v1` content-guard floor now covers all paths; content_guard evasion-hardening (leetspeak/synonyms); `/v1` image-decode DoS cap; macro/automation local-only guards; expanded remote-protected settings; `/v1` RCE-guard + shell deny-by-default now behaviorally tested. CI: nightly benchmark + golden-eval gates actually fail now; pip-audit + gitleaks; `--strict-markers`; coverage ratchet 28→45%.

### Maximum practical parity (daily driver + docs)

- **Onboarding:** [`AGENTS.md`](AGENTS.md) **Start here** table; [`docs/GOLDEN_FLOW.md`](docs/GOLDEN_FLOW.md) §10 ten-minute checklist; [`README.md`](README.md) pointer.
- **Web UI:** header shows truncated **conversation id**, **`GET /session/stats`** totals, link to **`/ctx_viz`**; [`docs/WEB_UI_OPERATOR_RUBRIC.md`](docs/WEB_UI_OPERATOR_RUBRIC.md).
- **Quality:** `_run_edit_postchecks` in [`agent/agent_loop.py`](agent/agent_loop.py) for **`write_file`**; **`effective_auto_lint_test_fix_ruff_fix`** in [`agent/runtime_safety.py`](agent/runtime_safety.py) (explicit config wins; else ruff `--fix` only under Layla’s repo tree); tests in [`agent/tests/test_runtime_safety_ruff_workspace.py`](agent/tests/test_runtime_safety_ruff_workspace.py).
- **Operator docs:** [`docs/CODING_AGENT_WORKFLOW.md`](docs/CODING_AGENT_WORKFLOW.md), [`docs/OPERATOR_SANDBOX.md`](docs/OPERATOR_SANDBOX.md), [`docs/OPERATOR_APPROVALS.md`](docs/OPERATOR_APPROVALS.md); [`docs/PARITY_AUDIT.md`](docs/PARITY_AUDIT.md) MCP latency note; [`docs/VERIFICATION.md`](docs/VERIFICATION.md) daily-driver smoke explanation.

### Daily-driver Web UI (upgrade track)

- **Workspace awareness:** `POST /workspace/awareness/refresh`, optional auto-refresh config (`workspace_awareness_*`); Library → Workspace → **Awareness** shows refresh, **project memory** inspector (`GET /workspace/project_memory`), and **symbol search** (`GET /workspace/symbol_search`).
- **Tier-0 autonomous research UI:** Research tab form for `POST /autonomous/run`; optional **`progress_task_id`** registers an inline background task so tool steps append to **`GET /agent/tasks/{id}`** (`progress_tail`) while the request runs.
- **Controller / UX:** wiki candidate dedupe by slug; autonomous JSON adds **`planner_model`** + **`budget_counters`**; header polls **`/health?deep=true`**; connection banner tracks **`navigator.onLine`** + **`/health`**.
- **CI:** targeted pytest smoke (`test_edit_loop_tools`, `test_autonomous_v2`) after UI symbol check.

### First-run / models

- **Multi-root GGUF discovery:** `GET /setup_status` aggregates `*.gguf` from configured/default `models_dir` and repo-root `models/` (with `models_search_roots` in the JSON). `resolve_model_path()` falls back to the same roots by basename when the file is missing at the primary path.
- **Setup UI:** `/setup_status` and `/setup/models` use timed fetches with error + Retry; catalog parsing requires `Array.isArray(catalog)`; onboarding wizard disables Next until the initial setup check finishes and refreshes setup when entering the hardware/model step.

### Verification & diagnostics

- **`GET /doctor/capabilities`**: optional capability probe (inference backend, `llama_cpp` import, Playwright import/optional Chromium launch, voice stack imports/optional micro STT-TTS) merged with base `run_diagnostics`; query params `browser_launch` and `voice_micro` (slow / may download models).
- **`system_doctor`**: `python_ok` / `supported_runtime` / `unsupported_reason` aligned with `main.py` (3.11–3.12 production; 3.13+ only with `LAYLA_ALLOW_UNSUPPORTED_PYTHON`); human `layla doctor` output distinguishes production vs best-effort.
- **Pytest markers**: `browser_smoke`, `voice_smoke`, `gpu_smoke` (excluded from default PR CI marker expression); tests under `agent/tests/integration_smoke/`.
- **CI**: `.github/workflows/verify-deep.yml` — scheduled + `workflow_dispatch` deep jobs (UI e2e, browser smoke, voice smoke, doctor JSON artifact).
- **Tool domain contracts**: `tests/test_tools_domain_registry.py`; optional inventory generator `agent/scripts/generate_tool_inventory.py`.

### Documentation & GitHub presence

- Professional root **README**: centered hero, CI badge, screenshots (`readme-assets/`), table of contents, quality-enforcement callout, clone URLs, doc hub link.
- Expanded **docs/README.md** (documentation index) and **docs/media/README.md** (how to record demo GIFs/screenshots).
- **docs/GETTING_STARTED.md**: quality enforcement keys; link to media guide.
- **CONTRIBUTING.md**: canonical clone URL for GitHub.

### Quality parity hardening
- **Speculative decoding (local llama.cpp):** `services/llm_gateway.py` now optionally enables prompt-lookup speculative decoding (`speculative_decoding_enabled`, `speculative_num_pred_tokens`) for faster local inference when supported.
- **Decision reliability:** decision parsing now supports fenced/multiline JSON with simple repairs; optional `decision_model` routes decision JSON generation to a dedicated structured-output GGUF; decision prompt appends few-shot JSON shapes when `decision_few_shot_enabled` is enabled.
- **Adaptive routing signals:** model outcomes are stored locally (`model_outcomes`) and `services/model_router.select_model` can soft-bias toward models with materially higher historical success rates (when enough samples exist).
- **Golden examples:** high-score runs can persist small successful patterns and inject them into the system head as bounded few-shot context (`golden_examples_enabled`).
- **Cursor MCP approvals:** `cursor-layla-mcp/server.py` now reads pending approvals from **`GET /pending`** (`agent/routers/approvals.py`) instead of a non-existent `/approvals` endpoint.
- **Higher reliability on small models:** decision prompt now includes concrete one-line JSON examples; structured decision generation remains enabled by default (`structured_generation_enabled`, `use_instructor_for_decisions`).
- **Coding quality loop enabled by default:** `auto_lint_test_fix` + `auto_lint_test_fix_run_tests` default **on** (skips trivial `reasoning_mode=none` turns).
- **Self-reflection enabled by default:** critic pass now uses configurable `self_reflection_min_length` (default 200) to avoid latency on short replies.
- **Output quality gate enabled everywhere:** agent loop now passes `cfg` into `services/output_polish.polish_output`, enabling deterministic hedge/dedupe cleanup when configured.
- **Conversation continuity:** `shared_state.get_conv_history` rehydrates from SQLite `conversation_messages` on first access after restart.
- **Deterministic quality enforcement:** deterministic tool verification + reduced tool visibility (default cap 15) + plan pre-validation + multi-dimensional validation matrix + strict completion gate + proactive context protection thresholds.

### Cohesive execution wiring
- **Single HTTP entry:** `services/coordinator.run` (resume merge, optional git worktree, `memory_consolidation.consolidate_session` after run) → `dispatch_autonomous_run`; `routers/agent.py` uses `run` instead of calling `dispatch_autonomous_run` directly.
- **In-loop task graph:** `planner.execute_plan_with_optional_graph` runs **all** non-empty in-loop plans via `run_with_plan_graph` when `coordinator_graph_execution_enabled` (default **on**); fallback to sequential `execute_plan` is explicit via `plan_execution_fallback`.
- **Resume:** `autonomous_run(..., resume_execution_state=..., coordinator_trace=...)` hydrates state; `POST /agent/persistent_tasks/{task_id}/resume` continues from SQLite `tasks` row.
- **Planning:** `coordinator_plan_threshold` + `coordinator_trace.complexity_score` can force `should_plan`; `create_plan` / `build_planning_bias_prompt` honor `preferred_strategy`.
- **Coordinator retries:** `coordinator_dispatch_max_attempts` + `coordinator_dispatch_retry_on_statuses` add optional HTTP-level retries (default attempts=1).
- **Defaults:** `coordinator_graph_execution_enabled` and `execution_trace_log_enabled` default **true**; `llm_gateway.run_completion` wrapped with `otel_export.maybe_span`; tool calls also emit optional `maybe_span("tool_call")`.
- **UI:** `layla-app.js` — immediate typing row for send, longer stall threshold, non-stream FSM errors, `retryLastMessage` respects FSM, reply facet uses server `aspect` id.
- **Decision policy (enforced):** `services/decision_policy.build_policy_caps` is now applied in `agent_loop` for both tool *selection* (prompt boundary) and tool *dispatch*; caps can require verify-before-mutate and tighten tool-call budget after failures.
- **Outcome loop (closed):** `state["outcome_evaluation"]` is set for reflection; last structured outcome evaluation is persisted to SQLite (`outcome_evaluations`) and read back on restart; outcome memory now records tool-less finished runs.
- **CAM extensions:** stronger `validate_gcode_text` (units/spindle/feed/safe G/M codes), `generate_gcode` supports DXF `ARC`/`CIRCLE`, new `cam/simulator.simulate_gcode`, and `cam_build_machine_intent` bundle tool (IR + feeds/speeds + validation + simulation). Tool count bumped to **194**.
- **Ship UX hardening:** `pyproject.toml` version aligned to 1.2.0; CLI `layla ask --voice` fixed; installers fail-fast on setup errors; `.gitignore` tightened for caches/governance/models.

### Architecture overhaul (target state)
- **Coordinator + dispatch:** `services/coordinator.py` builds richer traces (task budget envelope, `get_preferred_strategy`), persists runs via `layla/memory/tasks_db.py` + `tasks` migration, updates `shared_state` execution snapshots, optional `log_execution_trace`.
- **Execution state:** `execution_state.py` dict-compatible state; `agent_loop` pipeline stages (`PLAN`/`EXECUTE`/`VALIDATE`/`DEBUG`/`REFLECT`) + tool-first hints; `failure_recovery` sets `pipeline_stage` when enforcement is on.
- **Prompt split:** `services/prompt_builder.py` (static cache per aspect/config fingerprint) wired into `_build_system_head`; goal-ordered tool lists for decisions.
- **Background jobs:** APScheduler — reflection scan, codex nudge, `memory_consolidation`, daily low-confidence prune (`main.py`).
- **Knowledge:** `knowledge/starter/*.md` pack expansion; hybrid Chroma retrieval gains **domain** boost vs project context (`knowledge_retrieval_domain_boost`).
- **UI:** `ui/js/state.js` (chat FSM), `api.js`, `chat.js`, `sidebar.js`, `panels.js`; Status tab execution trace + tasks; header **retry**; conversation rail `data-conv-id` + scroll-into-view.
- **Advanced:** `worktree_manager.py`, `otel_export.py`, `strategy_stats.get_preferred_strategy`, config keys in `runtime_safety.py` + `runtime_config.example.json`.

---

## [1.3.0] — 2026-04-15

### Phased execution (Layla repo–aligned)
- **Wave 1 — Foundation:** Python **3.13+** hard-exit at **`agent/main.py`** import; **`version.py` 1.2.0**; **`CHANGELOG`** tagged section; **`docs/RELEASE_CHECKLIST.md`** release verification table; tool-count docs synced to **191**; **`install.sh`** references **`agent/install/run_first_time.py`**.
- **Wave 2 — Closed loop:** **`services/outcome_metrics.py`**, **`evaluate_outcome_structured()`**, planner **`last_evaluation`**, SQLite **`strategy_stats`**, **`layla/memory/strategy_stats.py`**, **`agent_loop`** persistence hook.
- **Wave 3 — Initiative + autonomy:** **`services/initiative_engine.py`**, **`services/autonomy_optimizer.py`** (config **`initiative_engine_enabled`**, **`autonomy_optimizer_enabled`**).
- **Wave 4 — Advanced MVP:** **`services/toolchain_graph.py`**, **`services/codex_semantic.py`**, **`layla/cam/`** rule-based helpers, voice-adjustment learnings in system head, **`docs/IMPLEMENTATION_STATUS.md`** updates.

### Accumulated changes (previously Unreleased)

- **Layla v3 ship-ready features:** operator quiz + RPG-style profile (`services/operator_quiz.py`, `/operator/*`), maturity XP/rank/phase (`services/maturity_engine.py`, `/wakeup` fields), Warframe-inspired UI theme + mastery card, conversation rail polish + tags (`/conversations/*`), research reports + citations (`services/research_report.py`), deterministic output quality gate (`output_quality_gate_enabled`), operator journal (`/journal*`), codex proposals (`/codex/proposals*`), self-improvement proposals with safe apply semantics (`/improvements/*`), and plan completion reports under `{workspace}/.layla/plan_reports/`. Tool count **191** (includes **`cam_feed_speed_hint`**).

- **Remote + settings UX (v2 continuation):** **`remote_rate_limit_per_minute`** + **`services/remote_rate_limit.py`** middleware (non-localhost when **`remote_enabled`**). Expanded **`remote_mode=interactive`** allowlist (UI, settings, knowledge, plans, tunnel, SW, etc.). Web UI: **`layla-bootstrap.js`** adds **`Authorization: Bearer`** from **`localStorage.layla_remote_api_key`** for same-origin fetches on non-localhost; remote key banner. Settings modal: **`openSettings` / `saveSettings`** build form from **`GET /settings/schema`**; optional features panel (**`GET /settings/optional_features`**, **`POST /settings/install_feature`**); WhatsApp paste → **`POST /knowledge/import_chat`**; git undo checkpoint (**`POST /settings/git_undo_checkpoint`**). Learnings: **`save_learning(..., aspect_id)`**, **`search_learnings_fts`** / **`get_recent_learnings`** aspect filter; **`POST /learn/`** + **`GET /memories`** accept aspect. **`config_schema`**: **`remote_api_key`**, **`remote_rate_limit_per_minute`**, admin keys editable. Windows: **`installer/bundle_embedded_python.ps1`** + **`LAYLA_BUNDLE_EMBEDDED_PYTHON=1`** hook in **`build_installer.ps1`**. Tests: **`test_remote_rate_limit.py`**. **`AGENTS.md`** tool count **190**.

- **Layla v2 foundations (agent core + ship UX):** Optional **`outlines`** (Python &lt;3.13) for structured decisions via **`services/structured_gen.py`** + **`structured_generation_enabled`**. Context: **`context_aggressive_compress_enabled`**, sliding history, **`tool_step_context_max_tokens`**, **`format_tool_steps_for_prompt`** truncation. **`worker_pool`** caps concurrent read-only tool batches; **`hardware_class`** / **`task_budget`** scaling; **`plan_steps_to_task_graph`**, **`Plan.all_ready_steps`**. New tool **`replace_in_file`** (domain + **`agent_loop`** + previews). **Admin mode** (`admin_mode`, **`admin_auto_checkpoint`**, **`admin_blocklist_override`**) bypasses approval via **`require_approval`** + **`git_checkpoint_layla`**. Tunnel API **`/remote/tunnel/*`** (**`services/tunnel_manager.py`**), skill packs **`/skill_packs/*`**, **`POST /setup/auto`**, **`data_importers`**, stubs **`skill_discovery`**, **`tool_generator`**. CORS via **`remote_cors_origins`**. PWA **`/sw.js`** + UI register. Personalities: style cards in **`orchestrator`**, **`icon_svg`**, Lilith **`will_refuse`**, Echo **`can_refuse`**, dynamic deliberation conclusion. Docs **`GETTING_STARTED.md`**, **`SECURITY.md`**; repo **`skill_packs/*/manifest.json`**; installer stubs **`build_macos.sh`**, **`build_appimage.sh`**. **`EXPECTED_TOOL_COUNT`** tracks live registry size (currently **191**).

- **Ship hardening / safety / transparency:** Inno Setup **`AppId`** closing brace. **`GET /setup/download`** — basename + control-char checks, destination confined under **`models_dir`**. **`release_updater.assert_zip_extract_safe`** before **`extractall`** (zip slip). **`main._audit`** writes **`.layla_gov/audit.log`** and **`layla.memory.db.log_audit`** (SQLite) so **`GET /audit`** matches approvals. Launcher: **`atexit`** + **`SIGTERM`/`SIGINT`** terminate uvicorn child; tray mode **`proc.wait()`** keeps parent alive. **`operator_protection_policy_pin_enabled`** injected in **`agent_loop._build_system_head`**. **`agent_loop`** / **`vector_store`**: replace silent **`except Exception: pass`** with **`logger.debug`/`warning`**. Docs: **`ETHICAL_AI_PRINCIPLES`** (shell paths, audit), **`ARCHITECTURE`**, **`CONFIG_REFERENCE`**, **`PROJECT_BRAIN`**. Web UI: onboarding styles in **`layla.css`**, setup **Escape**, setup failure **toast**. Tests: **`test_release_updater`** zip slip, **`test_health_endpoint`** invalid setup filename.

- **Windows ship path / first-run UX:** Web UI **`checkSetupStatus`**, model catalog + SSE download, workspace path in setup overlay, onboarding steps (`layla-app.js`). Per-user **`LAYLA_DATA_DIR`**: **`runtime_safety.CONFIG_FILE`**, **`default_models_dir()`**, **`layla.db`** via **`db_connection`**. **`services/release_updater.py`** merges GitHub Release ZIP into **`agent/`** when **`LAYLA_DATA_DIR`** is set; **`POST /update/apply`** uses it instead of git. **`launcher/layla_launcher.py`** + **`launcher/layla.spec`**; **`installer/layla.iss`** + **`installer/build_installer.ps1`**. **`first_run.py`** uses **`runtime_safety.CONFIG_FILE`** / **`default_models_dir()`**; default workspace **`~/LaylaWorkspace`**. Docs: ethics telemetry clarification, **`CONFIG_REFERENCE`** sandbox note. Test: **`test_plan_workspace_store`** patches **`plan_workspace_store.inside_sandbox`**.

- **Consolidation hardening:** **`autonomous_run`** restores **`engineering_pipeline_mode`**, **`clarification_reply`**, **`skip_engineering_pipeline`** (execute path → **`run_execute_pipeline`**). **`routers/agent`** late-binds **`autonomous_run`** for test mocks. SQLite: **`db_connection._resolve_db_path()`** + **`migrations._effective_migrated()`** so tests patching **`layla.memory.db._DB_PATH`** / **`_MIGRATED`** work; barrel re-exports **`_DB_PATH`**, **`_MIGRATED`**. **`services/outcome_writer.py`** holds outcome / Echo memory / patch extract / auto-learnings. Relationship codex: **`_relationship_codex_context`** + **`memory_sections.relationship_codex`**; **`codex_suggest_update`** uses **`registry.inside_sandbox`** for monkeypatch parity. **`GET /study_plans`** **`last_studied`** falls back to DB column when audit has no rows. UI bootstrap **`bindChatInputNow`**. Removed duplicate **`docs/ARCHITECTURE.md`** (table merged into root **`ARCHITECTURE.md`**); archived stub **`docs/archive/sweep_stubs/LAYLA_MODULE_SECOND_SWEEP.md`**.

- **Repo consolidation (continuation):** Tool bodies in **`layla/tools/impl/*.py`** with thin **`registry_body.py`**. SQLite split: **`layla/memory/db_connection.py`**, **`migrations.py`**, domain modules (**`learnings.py`**, **`plans_db.py`**, …), barrel **`db.py`**. HTTP: **`routers/settings.py`**, **`session.py`**, **`conversations.py`**, **`voice.py`**, **`knowledge.py`**, **`workspace.py`**, **`openai_compat.py`**, **`missions.py`**, **`paths.py`**, **`route_helpers.py`**; agent surface split **`routers/learn.py`** + **`routers/agent_tasks.py`** + **`services/agent_task_runner.py`** (included from **`routers/agent.py`**). Tiered system-head caps: **`services/prompt_tier_budget.py`** + config **`tiered_prompt_budget_enabled`**.

- **Repo consolidation (partial):** Tool implementations split into **`layla/tools/registry_body.py`** + **`sandbox_core.py`**; thin **`registry.py`** assembles **`TOOLS`**. **`routers/system.py`** holds **`/health`**, **`/usage`**, **`/version`**, **`/update/*`**, **`/doctor`**, **`/skills`**, etc.; **`/study_plans`** enriched list + **`DELETE`** live only in **`routers/study.py`** (duplicate **`main.py`** routes removed). Dead stubs removed (**`integration_sandbox`**, **`decision_engine`**, **`self_improvement`**, **`tool_orchestrator`**, **`context_builder`**, **`core/loop.py`**). **`system_head_budget_ratio`** caps system-head **`n_ctx`** slice when **`prompt_budget_enabled`**. Config: duplicate **`inference_backend`** key removed from **`runtime_config.example.json`**.

- **Relationship codex (decision + initiative + read-only tool):** System-head digest moved **immediately after identity** (before heavy memory blocks). **`decision_bias_prompt_extension(..., relationship_codex_active=...)`** nudges JSON tool decisions when codex has entities and inject is enabled. **Inline initiative** prefixes suggestions when codex is populated. Tool **`codex_suggest_update`** returns heuristic suggestions only (no write). Default **`relationship_codex_inject_max_chars`** **1000**. Tests: cap + sandbox + injection; plan-governance tests accept **`create_plan`** `**kwargs` and higher **`max_runtime_seconds`** / **`max_tool_calls`**.

- **Operator UX (memory transparency + relationship codex):** [`docs/PRODUCT_UX_ROADMAP_VS_CURRENT.md`](docs/PRODUCT_UX_ROADMAP_VS_CURRENT.md) maps a legacy “Life OS” product draft vs shipped code. **`GET/PUT /codex/relationship`** ([`agent/routers/codex.py`](agent/routers/codex.py)) + Library → Workspace → **Codex** tab (JSON editor). Optional **`relationship_codex_inject_enabled`** / **`relationship_codex_inject_max_chars`** append a capped codex digest in **`agent_loop._build_system_head`**. Knowledge panel shows **`/memory/stats`**, richer copy, and **Delete** on recent learnings via **`GET/DELETE /learnings`**. Onboarding step points at Library → Knowledge/Codex. Tests: **`agent/tests/test_codex_router.py`**. Also fixes **`format_aspects_hint`** import in **`agent_loop`** (was referencing undefined `pm`).

- **North Star gaps (fabrication IR, evaluate, recovery, discovery, retrieval, initiative):** Deterministic **`layla.geometry.machining_ir`** + tool **`geometry_extract_machining_ir`**; **[docs/FABRICATION_IR_AND_TOOLCHAIN.md](docs/FABRICATION_IR_AND_TOOLCHAIN.md)**. **`services/outcome_evaluation`** + reflection integration. **`recovery_strategy`** on failure hints + replan prompt nudge. **`project_discovery_auto_inject`** + **`services/project_discovery_hooks`**. **`memory_retrieval_min_adjusted_confidence`**, **`inline_initiative_enabled`**, **`orchestrator.decision_bias_prompt_extension`**. Tool count **189**.

- **Structured engineering partner (optional):** Config **`engineering_pipeline_enabled`**, **`engineering_pipeline_default_mode`** (`chat` | `plan` | `execute`); **`POST /agent`** fields **`engineering_pipeline_mode`**, **`clarification_reply`**. Module **`agent/services/engineering_pipeline.py`** (blocking clarifier, forced critics, refiner overwrite, governed **`execute_plan`** with **`skip_engineering_pipeline`**, mandatory validator in execute mode, ContextVar lock vs legacy **`should_plan`**). Router precedence: when enabled, **`plan_mode`** / mode **`plan`** → **`run_plan_light`**; fast path + response cache bypass for **`plan`**/**`execute`**. MCP forwards pipeline fields; Web UI mode selector + clarification panel. Docs: **`docs/STRUCTURED_ENGINEERING_PARTNER.md`**, North Star **§21**, **`ARCHITECTURE.md`**, **`PROJECT_BRAIN.md`**, **`WORKFLOW.md`**, **`docs/CORE_LOOP.md`**, **`docs/IMPLEMENTATION_STATUS.md`**, **`docs/POST_AGENT_RESPONSE_CONTRACT.md`**. Tests: **`agent/tests/test_engineering_pipeline.py`**; governance tests force **`engineering_pipeline_enabled: false`** in config overlays.

- **File checkpoints & optional Elasticsearch & chat ingest:** Pre-write snapshots (`agent/services/file_checkpoints.py`) before `write_file` / `apply_patch` / `search_replace` / `write_files_batch`; retention via `file_checkpoint_max_count` / `file_checkpoint_max_bytes`; tools `list_file_checkpoints`, `restore_file_checkpoint`; `GET /memory/file_checkpoints`, `POST /memory/file_checkpoints/restore`. Optional ES mirror (`agent/services/elasticsearch_bridge.py`) on `save_learning`, `GET /memory/elasticsearch/search`, tool `memory_elasticsearch_search` (explicit `elasticsearch_disabled` when off; warning logs on index/search errors). Chat export → `knowledge/_ingested/chats/` via `ingest_chat_export` / tool `ingest_chat_export_to_knowledge`. **Intent routing:** `agent/services/intent_routing_hints.py` (decision prompt hints + goal arg fill), `decision_engine` / `intent_detection` / `tool_recommend` mappings. Web UI **Library → Memory:** Elasticsearch search box + checkpoint list/restore. Docs: `docs/EXTERNAL_RESOURCES.md`, `docs/BACKUP_INGESTION_AND_ELASTICSEARCH.md`; tests: `test_file_checkpoints`, `test_ingest_chat_export`, `test_intent_routing_hints`, `test_elasticsearch_bridge`.

- **Plan iteration engine:** [`agent/services/engine_plans.py`](agent/services/engine_plans.py) adds **`run_plan_iteration`** / **`run_file_plan_background_loop`** — background and single-shot runs with **`file_plan_id`** call the engine (analyze vs execute next step, strict-mode analysis-only when plan not approved, 1-pass quality refinement) instead of a raw `autonomous_run` goal-only loop. Project memory schema gains **`signals`**, **`last_iteration`**, **`repo_map`**, **`preferences`**, richer default **`aspects`**; **`aspect_hint()`**; optional **[`relationship_codex.json`](agent/services/relationship_codex.py)** helpers (not injected by default).

- **File-backed structured plans (`/plan/*`):** Pydantic **`Plan` / `PlanStep`** in [`agent/services/plan_schema.py`](agent/services/plan_schema.py); CRUD under **`.layla_plans/*.json`** via [`agent/services/plan_service.py`](agent/services/plan_service.py); step runner [`agent/services/plan_executor.py`](agent/services/plan_executor.py) calls **`autonomous_run`** (no in-process TestClient); optional refinement [`agent/services/plan_refinement.py`](agent/services/plan_refinement.py) + config **`file_plan_refinement_enabled`**. Router [`agent/routers/plan_file.py`](agent/routers/plan_file.py). Continuous execution hooks **`file_plan_step_mode`** / **`file_plan_id`** on background payloads in [`agent/routers/agent.py`](agent/routers/agent.py) and [`agent/background_job_worker.py`](agent/background_job_worker.py). Stub tool **`gencad_generate_toolpath`**. Project memory: **`summarize_memory`**, **`format_aspects_hint`**, default **`aspects`** map. Tests: [`agent/tests/test_plan_file_routes.py`](agent/tests/test_plan_file_routes.py`). **`EXPECTED_TOOL_COUNT`** → **186**.

- **Planning-first:** SQLite **`layla_plans`** (`agent/layla/memory/db.py`); **`GET/POST /plans`**, **`PATCH /plans/{id}`**, **`POST /plans/{id}/approve`**, **`POST /plans/{id}/execute`** (`agent/routers/plans.py`); **`plan_mode`** responses include **`plan_id`** + **`plan_steps`**; optional **`planning_strict_mode`** (default off) blocks mutating / run-class tools in **`agent_loop`** unless the run is bound to an **approved** plan; **`plan_id`** on **`POST /agent`** and background jobs; project memory **schema v2** (`modules`, `issues`, `plans`); Web UI **Workspace → Plans**. Docs: **`ARCHITECTURE.md`**, **`PROJECT_BRAIN.md`**, **`docs/LAYLA_PREBUILT_PLATFORM.md`**, **`docs/RUNBOOKS.md`**, **`docs/POST_AGENT_RESPONSE_CONTRACT.md`**, **`docs/IMPLEMENTATION_STATUS.md`**, **`agent/runtime_config.example.json`**. Tests: **`agent/tests/test_plans_api.py`**, **`agent/tests/test_planning_strict_mode.py`**.

- **Project memory:** Per-workspace **`.layla/project_memory.json`** via [`agent/services/project_memory.py`](agent/services/project_memory.py); tools **`scan_repo`** and **`update_project_memory`**; bounded injection in **`agent_loop._build_system_head`**; config keys `project_memory_*` in [`agent/runtime_config.example.json`](agent/runtime_config.example.json) / [`agent/runtime_safety.py`](agent/runtime_safety.py). **`POST /agent`** **`understand_mode`** runs deterministic scan + cognition sync (no full LLM loop). **`plan_mode`** optionally persists into project memory. Background jobs support **`continuous`**, **`max_iterations`**, **`iteration_delay_seconds`** (in-thread and **`background_job_worker.py`**). Docs: [`ARCHITECTURE.md`](ARCHITECTURE.md), [`docs/RUNBOOKS.md`](docs/RUNBOOKS.md), [`docs/POST_AGENT_RESPONSE_CONTRACT.md`](docs/POST_AGENT_RESPONSE_CONTRACT.md), [`docs/PARITY_AUDIT.md`](docs/PARITY_AUDIT.md). Tests: [`agent/tests/test_project_memory.py`](agent/tests/test_project_memory.py). Tool count **186** (`EXPECTED_TOOL_COUNT`).

- **API contract:** [`docs/POST_AGENT_RESPONSE_CONTRACT.md`](docs/POST_AGENT_RESPONSE_CONTRACT.md) documents `POST /agent` response variants (`state.status`, `state.steps`). Router now normalizes **`state.steps`** (always an array) for empty message, fast path, no-model, and error responses; adds **`load`** + **`conversation_id`** on empty-body short-circuit; full-loop `state` gets `steps` default via `setdefault`. Tests: [`agent/tests/test_runtime_validation_plan.py`](agent/tests/test_runtime_validation_plan.py) (subprocess background cancel with fake worker, `mcp_tools_call` through HTTP + mocked decision, timeout/system_busy/tool_limit copy, optional slow live multi-tool when a model is configured; `LAYLA_TRACE_CAPTURE` writes JSON).

- **Docs:** [`docs/PARITY_BACKLOG.md`](docs/PARITY_BACKLOG.md) — maps IN-PROGRESS / PARTIAL / FUTURE parity rows to code paths and suggested tests; [`docs/PARITY_AUDIT.md`](docs/PARITY_AUDIT.md) corrects **save_for_session** to IMPLEMENTED (API + session grants + Web UI checkbox).

- **DB migrations:** `layla_projects` `cognition_extra_roots` ALTER no longer runs before the table exists (fresh `layla.db` no longer aborts `migrate()` early). **`create_project` INSERT** placeholder count fixed (9 columns / 9 values).

- **Verification & parity hygiene:** [`docs/VERIFICATION.md`](docs/VERIFICATION.md) documents the CI-parity pytest command; CI runs `pytest-cov` with a floor in [`agent/.coveragerc`](agent/.coveragerc). [`docs/parity_manifest.yaml`](docs/parity_manifest.yaml) + [`agent/tests/test_parity_manifest.py`](agent/tests/test_parity_manifest.py) guard `PARITY_AUDIT`-related paths/symbols. [`docs/PARITY_AUDIT.md`](docs/PARITY_AUDIT.md) updated (concurrent read-only batches implemented; sub-agents partial via `POST /agents/spawn`; MCP client stub `services/mcp_client.py` + config keys). Root-level reference tree dirs ignored in [`.gitignore`](.gitignore). Tool count reconciled to **186** (`test_registered_tools_count.py`, `AGENTS.md`). Extracted `format_tool_steps_for_prompt` + context-window UX to [`agent/services/agent_loop_formatting.py`](agent/services/agent_loop_formatting.py) and [`agent/services/context_window_ux.py`](agent/services/context_window_ux.py).

- **Full improvement plan (native, no zip wiring):** Thread-safe config/hardware/aspect caches (`runtime_safety`, `orchestrator`, `agent_loop`); `invalidate_config_cache()`; blocking routes on `asyncio.to_thread`; SSE token/worker queues; inline UI tombstone when `index.html` missing; shell denylist/safe patterns + DB `tool_permission_grants`; file approval **diff** previews; HyDE + `hyde_enabled`; auto-compact on assistant turns (`shared_state.append_conv_history`); context SSE warnings + Web UI ctx bar, **⊙ Compact**, session stats row, **Skills** workspace tab, prompt **↑** history; `POST /compact`, `GET /ctx_viz`, `/session/stats`, `/history`, `/skills`; Ollama routing via `ollama_base_url` + `inference_router.ollama_http_base`; `concurrency_safe` metadata on read-only tools (batch execution future). See **`docs/PARITY_AUDIT.md`**.

- **Docs:** `docs/AI_HANDOFF_SESSION_2026-04-02.md` — session handoff for AI continuity (Web UI fixes, `window.*` export rule, `/health` coalescing, chat typing helpers, integrations zips, verification checklist); `AGENTS.md` links it for resuming sessions.

- **6-phase loop hardening (Tier 0–3):** Security, stability, and modularity improvements to the core execution pipeline.
  - **SSRF fix:** `192.168.x.x` range now blocked in `routers/agent.py` alongside existing 10.x / 127.x / 169.254.x blocks.
  - **Approval expiry:** `_write_pending()` now writes `expires_at` (now + `approval_ttl_seconds`, default 3600s); `POST /approve/{id}` returns **HTTP 410** if expired.
  - **Per-tool timeout:** `agent/core/executor.py` — wraps every generic tool dispatch in `ThreadPoolExecutor` with `tool_call_timeout_seconds` (default 60s); output capped at 256 KB with `[OUTPUT TRUNCATED]` suffix.
  - **n_ctx-proportional context budgets:** `services/context_budget.py` scales section budgets proportionally to the actual model context window (`n_ctx * 0.75`) instead of hardcoded 800-token values.
  - **New config keys:** `tool_call_timeout_seconds` (default 60), `approval_ttl_seconds` (default 3600), `hyde_enabled` (default false) — editable via Settings UI and documented in `docs/CONFIG_REFERENCE.md`.
  - **Orchestrator threshold:** Cosine similarity minimum raised from 0.15 → 0.35 to reduce false aspect matches.
  - **New core modules:** `agent/core/observer.py` (Phase 1 snapshot), `agent/core/executor.py` (Phase 4 timeout/sandbox), `agent/core/validator.py` (Phase 5 injection detection), `agent/core/loop.py` (thin orchestrator stub), `agent/core/__init__.py`.
  - **WORKFLOW.md:** Authoritative 6-phase loop contract (invariants, failure modes, termination conditions).
  - **docs/CORE_LOOP.md:** Technical spec of all 6 phases for operator and AI consumption.
  - **Cursor multi-agent tools:** 4 new MCP tools in `cursor-layla-mcp/server.py` — `delegate_task`, `poll_task`, `parallel_aspects`, `agent_handoff`.

- **Web UI:** **`/health` fetch coalescing** — concurrent callers no longer get `null` while another `fetchHealthPayloadOnce()` is in-flight (fixes Status / runtime panels stuck on skeletons). **`fetchWithTimeout`** now aborts the request when the **timeout** fires even if the caller passed an `AbortSignal` (linked controllers). **Chat UX:** one shared **`laylaShowTypingIndicator` / `laylaRemoveTypingIndicator` / phased non-stream status** (connecting → thinking → still working → preparing reply); **research** stream matches main chat (meta line, first-token + stalled hints, `fetchWithTimeout`); **Study now** uses the same typing + timeout pattern.
- **Web UI:** **Inline panel handlers** (`onclick` / `oninput` on Status, Workspace, Research, textarea, etc.) failed because the huge script wraps logic in `try{}`; function declarations are **block-scoped**, so names like `checkForUpdates` / `runKnowledgeIngest` were not on `window`. Added explicit `window.*` exports for those handlers; opening **Workspace** now refreshes the **active** subtab (default Models no longer stuck on “Loading…”).
- **Web UI:** Removed **duplicate** modal/overlay markup after `</script>` (second copies of `chat-search-overlay`, `setup-overlay`, `settings-overlay`, `batch-diff-overlay`, `diff-overlay` broke `getElementById` and could leave invisible full-screen layers stealing clicks). Initial load now calls `window.showMainPanel('status')` (bootstrap defines only `window.showMainPanel`).
- **Web UI:** Rebuilt right-hand control center as isolated `#layla-right-panel` (`.rcp-tab` / `.rcp-page`, Workspace `.rcp-subtab` / `.rcp-subpage`): `min-height: 0` on the flex column, one scroll container (`.rcp-body`), no nested tier1/ws-pane overflow trap; bootstrap delegation updated; onboarding selector points at new tabs. **Click fix:** `pointer-events: none !important` on `body::after` scanlines + `#doodle-overlay`; `#layla-right-panel` `z-index: 20` over `.main-area`; `.layout` `isolation: isolate`; right-panel tab clicks use **document capture** so they still run if something stops propagation on bubble.
- **Psychology / collaboration (non-clinical):** `docs/ETHICAL_AI_PRINCIPLES.md` §11; guardrails in `knowledge/echo-psychology-frameworks.md`; `direct_feedback_enabled` + `pin_psychology_framework_excerpt` (`runtime_safety` defaults, `runtime_config.example.json`, `config_schema` / Settings UI, `agent_loop._build_system_head`); wider `_needs_knowledge_rag` for reflective phrasing; `style_profile` **`collaboration`** snapshot (heuristic, no disorder labels); `docs/CONFIG_REFERENCE.md`, `docs/RUNBOOKS.md` (operator-local copyrighted texts); catalog [`docs/OPERATOR_PSYCHOLOGY_SOURCES.md`](docs/OPERATOR_PSYCHOLOGY_SOURCES.md) (in-repo knowledge, optional libs, research vs profiling).
- **CI & quality:** Ruff lint in CI uses full `[tool.ruff]` rules (includes **I** / import order), not only E/F/W; optional Playwright **e2e_ui** job + `agent/requirements-e2e.txt`; main pytest matrix excludes `e2e_ui`.
- **Web UI:** `BroadcastChannel('layla-health-v1')` syncs `/health` payload across tabs so header status stays fresh when another tab polls.
- **Settings & potato preset:** `EDITABLE_SCHEMA` adds **Runtime limits** (`performance_mode`, `max_runtime_seconds`, `research_max_*`, moved `max_tool_calls`); **Memory** toggles `learning_quality_gate_enabled` / `learning_quality_min_score`; `POST /settings/preset` with `{"preset":"potato"}`; Web UI preset button + study panel presets/suggestions/derive-topic endpoints; `docs/POTATO_MODE.md`.
- **Persona focus:** `POST /agent` optional `persona_focus` merges a second aspect into the system head; streaming path + Cursor MCP `persona_focus` field; transport `call_layla_*` passes it through.
- **Learnings:** optional `tags` column on `learnings`; `POST /learn/` accepts `tags`; Web UI **remember** on assistant bubbles; Discord `/note` → `/learn/` with `discord:explicit_note`.
- **Personalities:** `systemPromptAddition` restructured (voice contract + Core / Chat style / Hard limits) across `personalities/*.json`; RUNBOOKS personality editing guidance.
- **Installer / first_run:** optional potato preset prompt after hardware step.
- **Observability & golden flow:** `services/health_snapshot.py`; `GET /health` adds `active_model`, `effective_config` (sanitized + `effective_caps`), `features_enabled`, `dependencies` (Chroma vector probe when `?deep=true`); `GET /health/deps`; Web UI unified `/health` poller (60s deep interval), richer `header-system-status` (model, perf mode, LLM, deps, agent activity); [`docs/GOLDEN_FLOW.md`](docs/GOLDEN_FLOW.md); HTTP test [`agent/tests/test_golden_flow_http.py`](agent/tests/test_golden_flow_http.py); `docs/PRODUCTION_CONTRACT.md` updated.
- **Fabrication assist V1 hardening:** Pydantic **`schemas`** + typed **`errors`**; **`SubprocessJsonRunner`** + **`echo_kernel`** (real subprocess path, `PYTHONPATH` injection); session size/depth limits and **no silent corrupt JSON**; YAML load tolerates **`YAMLError`**; CLI **`--json`**, **`--dry-run`/`--explain`**, **`--runner stub|subprocess`**, **`-v`/`--debug`**, documented **exit codes 0–5**; **`continue_on_runner_error`** on **`assist()`**; tests: runner/timeout/kernel-fail, CLI E2E, session poison isolation, perf, doc link check, malformed YAML; **`pyproject.toml`** package discovery includes **`fabrication_assist*`**; CI **`pip install -e .`** + import check.
- **Web UI (pre–1.0 hardening):** Control Center panels — loading skeletons, `fetchWithTimeout`, HTTP error messages for platform/knowledge/projects/timeline/plugins/study/approvals; Health tab shows knowledge index + effective limits; header `header-system-status` from `/health`; memory search timeout + empty placeholder; double-send guard (`_laylaSendBusy` + `finally`); Study tab refresh on open.
- **Uniform depth (Tier 2):** `ARCHITECTURE.md` blockquote + `docs/README.md` technical-depth table + `.cursor/rules/layla-assistant.mdc` align with the sweep registry (`MODULE_SWEEP_STATUS` / `*_MODULE_SECOND_SWEEP.md`).
- **Uniform depth (Tier 1):** `docs/UI_MODULE_SECOND_SWEEP.md`; all rows in `docs/MODULE_SWEEP_STATUS.md` link to their `*_MODULE_SECOND_SWEEP.md`; `.cursor/rules/north-star.mdc` points AIs at the sweep registry; `PROJECT_BRAIN.md` lists UI sweep in examples.
- **`PROJECT_BRAIN.md`**: wired to the depth stack—`System Deep References`, `AI Usage Rules`, read-order link to `MODULE_SWEEP_STATUS` / per-subsystem sweeps; pointers from `docs/MODULE_SWEEP_STATUS.md`, `docs/RUNBOOKS.md`, and `AGENTS.md` quick orientation.
- **Docs (uniform technical depth)**: `docs/MODULE_SWEEP_TEMPLATE.md`; second sweeps for geometry, MCP+CLI, integrations; `docs/MODULE_SWEEP_STATUS.md` rows; `test_geometry_bridge_security.py` (bridge allowlist + sandbox, no CAD deps).
- **Geometry stack (`agent/layla/geometry/`)**: versioned `GeometryProgram` JSON (v1), executor, backends (ezdxf 2D, cadquery subprocess, OpenSCAD CLI, trimesh mesh info), optional HTTP bridge for external CAD-sequence services. Tools: `geometry_validate_program`, `geometry_execute_program` (approval), `geometry_list_frameworks`. Config: `geometry_frameworks_enabled`, `openscad_executable`, `geometry_subprocess_timeout_seconds`, `geometry_external_bridge_url`. Capabilities: `geometry_kernel_ezdxf`, `geometry_kernel_cadquery`, `geometry_kernel_trimesh`.
- **`PROJECT_BRAIN.md`**: root-level stable summary for humans/AIs (workflow discipline, doc map, pinned facts); linked from `AGENTS.md`, `docs/README.md`, `docs/RULES.md`, `.cursor/rules/north-star.mdc`.
- **Production contract & docs**: `docs/PRODUCTION_CONTRACT.md`; `docs/RULES.md`, `docs/TASKS.md`, `docs/RELEASE_CHECKLIST.md`; `GET /health` adds `effective_limits` and `response_cache_stats`; tool outcomes log at `INFO`; memory retrieval logs FTS fallback at `INFO` after Chroma failure.
- **Production-oriented defaults** (`runtime_safety` static defaults + example template): `max_tool_calls` **2**, `max_runtime_seconds` **30**, `performance_mode` **auto**, `tool_loop_detection_enabled` **true**, `completion_cache_enabled` / `response_cache_enabled` **true**, `anti_drift_prompt_enabled` **true**. CI `runtime_config.json` aligned. Key name for runtime cap remains **`max_runtime_seconds`** (not `max_run_time_seconds`).
- **Supported Python**: 3.11 and 3.12 only (`pyproject.toml` `requires-python >=3.11,<3.13`); `.python-version`; `INSTALL.bat` / `install.sh` reject 3.13+; `diagnose_startup.py` warns on unsupported versions; docs updated.
- **`GET /health`**: `knowledge_index_ready`, `knowledge_index_status`, and optional `knowledge_index_error` reflect startup knowledge indexing (observability only).
- **Dependency recovery**: `auto_pip_install_optional` defaults to **false** (safer deployments); set `true` for allowlisted auto `pip` on trusted machines. Structured `recovery` payloads unchanged for missing GGUF, voice endpoints, and `llama_cpp`.
- **Dual-model (boss/minion) routing**: `resolve_dual_model_basenames()`, `classify_task_for_routing()` + `route_default_to_chat_model`; `is_routing_enabled()` honors `chat_model_path` / `agent_model_path` and `force_dual_models` + resolvable pair; `force_dual_models` bypasses RAM gate in `resource_manager`; `/health` and `/platform/models` expose `model_routing`.

---

## [1.1.0] — 2026-03-19

### Full power-user upgrade pass
- **Fast chat latency path**: trivial greetings/acks now short-circuit in `routers/agent.py`; `agent_loop.py` skips history summarization when `reasoning_mode` is `none`.
- **Instant UX + cache**: streaming sends immediate `thinking` event; optional in-memory response cache (`services/response_cache.py`) via `response_cache_enabled`, `response_cache_ttl_seconds`, `response_cache_max_entries`.
- **Product endpoints**: new `agent/version.py`, `GET /version`, `GET /update/check`, and `POST /update/apply` backed by `services/auto_updater.py` (requires `allow_run` + shell approval).
- **UI product polish**: Health panel shows version and includes "Check for updates" action.
- **Smarter defaults**: added model catalog entries for Dolphin 3.0 Llama 3.3 70B, DeepSeek R1 Distill Qwen 7B, and Qwen2.5 Coder 14B.
- **Learning quality control**: `learnings.score` migration in `db.py`; `save_learning(..., score=...)`; `get_recent_learnings(..., min_score=...)`; prompt injection path reads only learnings above `learning_min_score`.

### Safety & hygiene (agent loop)
- **Tool output validation**: `services/tool_output_validator.py`; wired after real tool execution in `agent_loop.py` (skips policy / approval / loop pseudo-results)
- **Exact duplicate tool calls**: per-run `_recent_exact_calls` + `exact_call_key()`; `push_and_evaluate(..., reasoning_mode=)` lowers default repeat stop threshold (20→5) for `none`/`light` unless `tool_loop_stop_threshold` is overridden
- **Sandbox Python**: `python_runner` uses isolated `mkdtemp` + cleanup; optional `sandbox_python_memory_limit_mb` + `preexec_fn` RLIMIT_AS on POSIX
- **Knowledge ingest**: content-hash dedup via `.hash` sidecars; optional injection guard (`doc_injection_guard_enabled`) with data framing + redaction
- **Retrieval context**: `max_chars_per_source`, `retrieval_line_overlap_threshold` (Jaccard on words) in `_build_retrieved_context_impl`
- **Writes / patches**: `write_file_max_bytes`, `write_file_explosion_factor`; `max_patch_lines` for `apply_patch`
- **Decisions**: `action: "none"` in `decision_schema` + no-op step in loop
- **Telemetry**: skip `reasoning_mode=none` events unless `telemetry_log_trivial`
- **Routing**: `model_router` warns when selected GGUF path missing; clearer `llm_gateway` fallback warning

### Power-user phased integration
- **Sandbox runners**: `services/sandbox/shell_runner.py`, `services/sandbox/python_runner.py` — timeouts from `sandbox_runner_timeout_seconds` / `sandbox_python_timeout_seconds`; optional `shell_restrict_to_allowlist` + `shell_allowlist_extra`; `shell` / `run_python` tools delegate with subprocess fallback
- **Tool args validation**: `services/tool_args.py` + `tool_args_validation_enabled`; structured errors before dispatch when LLM supplies `args`
- **Code intelligence**: `services/code_intelligence.py`, tool `search_codebase` (graph + semantic); `coding_model_large_context` + `coding_large_context_threshold` in `select_model()`
- **Retrieval**: weighted hybrid fusion (`retrieval_hybrid_*`); `coding_boost` for `reasoning_mode` deep; optional BGE reranker (`use_bge_reranker`, `bge_reranker_model`)
- **Doc ingestion**: `services/doc_ingestion.py`; `GET /knowledge/ingest/sources`, `POST /knowledge/ingest`; Knowledge Manager UI in platform Knowledge panel
- **Learning quality**: `distill.score_learning_content` / `passes_learning_quality_gate`; `save_learning` rejects when `learning_quality_gate_enabled`
- **Multi-agent hints**: `services/agent_roles.py`; `multi_agent_orchestration_enabled` injects coordination snippet for `reasoning_mode` deep (prompt-only, single LLM)

### Final polish (Phase 3)
- **Completion cache metrics**: hit/miss counters, `get_cache_stats()`; exposed on `GET /health` as `cache_stats`; optional UI badge when `localStorage.layla_show_cache_stats === '1'`
- **Reasoning stability**: `stabilize_reasoning_mode()` (deep→light smoothing); `last_reasoning_mode` on agent state; streaming path uses same global smoothing
- **Retrieval**: `build_retrieved_context(..., reasoning_mode=)` skips fused retrieval for `light` + query length &lt; 20
- **Telemetry → routing**: `get_user_profile()` (simple/coding ratios); soft bias in `select_model()` toward chat/default when `simple_ratio` &gt; 0.7 (telemetry disabled → no bias)
- **Setup status**: `resolved_model`, `model_route_hint` (`code` / `chat` / `reasoning`); header shows resolved filename + hint

### Phase 3 — Performance & adaptive reasoning
- **Reasoning classifier** (`services/reasoning_classifier.py`): per-turn `none` / `light` / `deep`; `deep` capped to `light` when `performance_mode` is `low`; `none` skips planner; `light`/`none` skip streaming self-reflection
- **`reasoning_mode`** on agent state; forwarded in `POST /agent` JSON, stream `done` events, and `/research` responses; Web UI `#reasoning-mode-badge`
- **Completion cache**: key includes model + temperature + max_tokens; `completion_cache_max_entries` config (default 500)
- **Local telemetry**: `telemetry_events` table + `services/telemetry.py` (`telemetry_enabled`, default on); logged at end of `autonomous_run` (including `system_busy` / `plan_completed` paths)
- **Fix**: `effective_history` initialized before `_build_system_head` in the non-stream reason path (was `UnboundLocalError`)

### Hardening
- `GET /setup_status` adds `model_valid`; UI re-opens setup when config points at a missing file
- `POST /agent` returns `error: no_model` and `action: open_setup` when the model is not ready
- `llm_gateway`: routing prompt ContextVar + `_effective_model_filename` uses `select_model` for all completions (skips internal decision/critic prompts)
- Optional `completion_cache_enabled` + TTL for non-stream completions
- `get_best_llm_filename_for_task` (capability-aware) wired into `select_model`
- Context: `pinned_context` (last user message, last tool result, session summary), memory chunk dedup
- `output_polish`: skip tool-style JSON (`"ok":` / `"error":` leaders)
- Plugins: stricter YAML/capability validation; `/platform/plugins` includes `capabilities_by_type`
- Setup UI: recommended model highlight, download retry, catalog `recommended` from hardware tier

---

## [1.0.0] — 2026-02-22

### Major — The Character Update

#### Aspects
- Renamed Neuro → **Cassandra** (unfiltered oracle; no filter between perception and output)
- All six aspects rewritten with 300–600-word `systemPromptAddition` character definitions
- Fixed critical bug: `systemPromptAddition` was silently truncated to 80 chars — now fully injected
- Added per-aspect symbols: ⚔ Morrigan, ✦ Nyx, ◎ Echo, ⚡ Eris, ⌖ Cassandra, ⊛ Lilith
- Deliberation prompt rewritten with per-aspect voice cues so the model knows the register
- `build_standard_prompt` now includes a character anchor line
- `system_identity.txt` rewritten as a deep foundational Layla identity document
- `.identity/self_model.md` created — Lilith's self-model, injected only when Lilith is active

#### Capabilities
- Added 8 new tools: `json_query`, `diff_files`, `env_info`, `regex_test`, `git_add`, `git_commit`, `save_note`, `search_memories`
- Echo now accumulates session-pattern summaries every 5 turns across all aspects
- Memory bundle export/import: `/memory/export` (ZIP), `/memory/import` (merge)
- Model download wizard in `first_run.py`: interactive picker, progress bar, 5 recommended models
- `Download-Model.ps1` rewritten: interactive model picker with real HuggingFace open model links

#### Knowledge Base
- Added 6 aspect-specific knowledge docs: `morrigan-engineering.md`, `nyx-research.md`,
  `echo-behavioral-patterns.md`, `eris-creative-thinking.md`,
  `lilith-ethics-autonomy.md`, `cassandra-pattern-perception.md`

#### UI
- Aspect buttons now show symbols (⚔ ✦ ◎ ⚡ ⌖ ⊛) instead of raw HTML codes
- Header aspect badge updates symbol on aspect switch
- Improved aspect descriptions for all six

#### Infrastructure
- Fixed `start-layla.ps1`: `cursor-jinx-mcp` → `cursor-layla-mcp`
- Fixed `IMPLEMENTATION_STATUS.md`: stale `agent/jinx/` path → `agent/layla/`
- `SETUP-AND-TEST.ps1` and `PASTE-AND-RUN.ps1` rewritten: no stale refs, cleaner output
- `/memory/stats` endpoint for memory state inspection
- Memory router wired into `main.py`

---

## [0.1.0] - 2024-01-01

### Added
- Initial public release
- FastAPI agent server with GGUF/llama-cpp-python backend
- Multi-aspect personality system (Morrigan, Nyx, Echo, Eris, Lilith, Cassandra)
- Tool loop: read_file, write_file, list_dir, grep_code, glob_files, git_*, shell, run_python, apply_patch, fetch_url
- Approval-gate for dangerous tools
- SQLite memory (learnings, study plans, audit, aspect memories, capability tracking)
- FAISS/ChromaDB vector search over learnings and knowledge docs
- Research lab with staged pipeline (mapping, investigation, verification, distillation, synthesis)
- Study plans with autonomous study steps and wakeup greeting
- Cursor MCP server
- Web UI (dark occult aesthetic, streaming, aspects panel, approvals, study plans)
- OpenAI-compatible `/v1/chat/completions` endpoint
