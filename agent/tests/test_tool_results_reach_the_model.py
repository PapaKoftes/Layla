"""A successful tool result shows its data to the model, whatever its keys are called.

Live sweep (Qwen4 on Basalt): read_docx returned {"ok": true, "text": ...}; the model was shown only
"read_docx: ok", said "I don't see its actual content", retried into the loop guard, and wrote a fake
```tool``` call in its reply. Same for read_excel rows, hash_file's hash, file_info, scipy results...
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from services.infrastructure.agent_loop_formatting import format_tool_steps_for_prompt as fmt  # noqa: E402


def test_a_result_without_content_keys_shows_its_data():
    out = fmt([{"action": "read_docx", "result": {"ok": True, "text": "Revenue up 12 percent.", "_meta": {"x": 1}}},
               {"action": "hash_file", "result": {"ok": True, "sha256": "ab12cd"}}], cfg={})
    assert "Revenue up 12 percent." in out and "ab12cd" in out, out
    assert "_meta" not in out, "internal keys stay out of the prompt"


def test_failures_and_bare_ok_unchanged():
    out = fmt([{"action": "a", "result": {"ok": True}},
               {"action": "b", "result": {"ok": False, "error": "tool_args_validation_failed", "message": "need x"}}], cfg={})
    assert out.splitlines() == ["a: ok", "b: tool_args_validation_failed: need x"], out


def test_a_tool_call_written_into_the_reply_is_removed():
    from services.agent.response_builder import _strip_reasoning_traces

    r = ("Two files.\n\n```tool\nread_file: proj/calc.py\n```\n\nThe class is Shape.\n"
         '<tool_use>\n{"name": "fetch_url"}\n</tool_use>\n```bash\ngit status\n```')
    out = _strip_reasoning_traces(r)
    assert "read_file:" not in out and "fetch_url" not in out, out
    assert "Two files." in out and "The class is Shape." in out and "```bash\ngit status\n```" in out, out


def test_a_whole_folder_listing_reaches_the_model():
    entries = [{"name": f"file_{i:02d}.txt", "type": "file"} for i in range(30)] + [{"name": "repo", "type": "dir"}]
    out = fmt([{"action": "list_dir", "result": {"ok": True, "path": "/ws", "entries": entries}}], cfg={})
    assert "file_29.txt" in out and "repo/" in out, out


def test_git_on_a_parent_folder_names_the_repositories_inside(tmp_path, monkeypatch):
    import subprocess

    import layla.tools.impl.git as g

    monkeypatch.setattr(g, "inside_sandbox", lambda p: True)
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    (tmp_path / "notes").mkdir()
    out = g.git_status(str(tmp_path))
    assert out["ok"] is False and str(tmp_path / "repo") in out.get("hint", ""), out
    assert "notes" not in out["hint"]
    assert "hint" not in g.git_status(str(tmp_path / "repo")), "a real repository needs no hint"


def test_a_failure_with_an_empty_output_still_shows_its_error_and_hint():
    # Live (Qwen4): git_log failed as {"ok": false, "output": "", "error": ..., "hint": ...}; the empty output
    # won and the model saw "git_log: " - no error, no hint - so it stopped with "let me check repo/".
    from services.infrastructure.agent_loop_formatting import format_tool_steps_for_prompt

    step = {"action": "git_log", "result": {"ok": False, "output": "", "error": "fatal: not a git repository",
                                            "hint": "Git repositories inside it: C:/ws/repo - pass one as repo."}}
    line = format_tool_steps_for_prompt([step], cfg={})
    assert "not a git repository" in line and "C:/ws/repo" in line, line
    # a failure that did produce output keeps it beside the error
    step2 = {"action": "run_python", "result": {"ok": False, "error": "exit 1", "output": "NameError: x"}}
    line2 = format_tool_steps_for_prompt([step2], cfg={})
    assert "exit 1" in line2 and "NameError: x" in line2, line2


def test_a_hint_survives_a_long_error():
    # Live: git diff outside a repository returns its whole usage text as the error; the trailing hint was cut.
    from services.infrastructure.agent_loop_formatting import format_tool_steps_for_prompt

    step = {"action": "git_diff", "result": {"ok": False, "output": "", "error": "usage: git diff " + "x " * 3000,
                                             "hint": "Git repositories inside it: C:/ws/repo - pass one as repo."}}
    line = format_tool_steps_for_prompt([step], cfg={"tool_step_context_max_tokens": 200})
    assert "C:/ws/repo" in line, line[-300:]
