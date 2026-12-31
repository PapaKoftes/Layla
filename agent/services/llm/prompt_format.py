"""Put a raw completion prompt into the loaded model's own turn format when raw text breaks it.

Layla builds plain-text prompts and sends them through ``Llama.create_completion`` (no chat template). That
works for ChatML-era instruct models, but gpt-oss (OpenAI "harmony" format: Jinx, gpt-oss-20b) treats raw
text as the middle of its analysis channel. MEASURED on jinx-20b, real production decision prompts under the
real GBNF grammar: raw prompts picked the right tool in 2/6 goals (answered "I have enough context" instead
of reading a named file, copied the few-shot path ``agent/main.py``); wrapped in harmony with the final
channel open, 5/6 with the correct path. The live symptom was an agent that never ran a tool and printed
``read_file("x")`` as text.

Every other model with a chat template in its GGUF gets the prompt as ONE user turn rendered by that template,
with the assistant turn opened: exactly what llama-server does with ``--jinja`` for the same prompt. MEASURED
(D:/Coding/layla-bench, Qwen2.5-Coder-7B Q4_K_M, 17 cases x 3 interleaved rounds): raw text in-process scored
51% (read_file loops until tool_loop_detected); the same GGUF through llama-server's template scored 88%.
A model without a template, or a template that fails to render, gets its prompt back unchanged.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger("layla")

# Open the FINAL channel directly: the grammar / reply goes straight into the answer, and skipping the
# analysis channel avoids hundreds of hidden reasoning tokens per call on CPU. Exactly the A/B variant.
_HARMONY_PREFIX = "<|start|>system<|message|>You are a helpful assistant.\nReasoning: low<|end|><|start|>user<|message|>"
_HARMONY_SUFFIX = "<|end|><|start|>assistant<|channel|>final<|message|>"


def uses_harmony(llm: Any) -> bool:
    """True when the loaded GGUF is a harmony-format model (gpt-oss architecture or a harmony template)."""
    try:
        md = getattr(llm, "metadata", None) or {}
        return md.get("general.architecture") == "gpt-oss" or "<|channel|>" in str(md.get("tokenizer.chat_template") or "")
    except Exception:
        return False


_SENTINEL = "\x00LAYLA_PROMPT\x00"
_wrap_cache: dict[str, tuple[str, str] | None] = {}


def _template_wrap(template: str, eos: str) -> tuple[str, str] | None:
    """(prefix, suffix) around one user message for this Jinja chat template; None if it cannot render."""
    if template in _wrap_cache:
        return _wrap_cache[template]
    wrap = None
    try:
        from jinja2.exceptions import TemplateError
        from jinja2.sandbox import ImmutableSandboxedEnvironment

        def _raise(msg):
            raise TemplateError(msg)

        env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
        env.globals.update(raise_exception=_raise, strftime_now=lambda f: datetime.now().strftime(f))
        # bos_token is empty on purpose: create_completion adds BOS itself, and a second one hurts some models.
        out = env.from_string(template).render(
            messages=[{"role": "user", "content": _SENTINEL}], add_generation_prompt=True,
            bos_token="", eos_token=eos, enable_thinking=False, tools=None,
        )
        if out.count(_SENTINEL) == 1:
            pre, suf = out.split(_SENTINEL)
            wrap = (pre, suf) if suf.strip() else None  # no assistant opener = nothing to gain
    except Exception as e:  # a template this renderer can't run must not break completion
        logger.warning("prompt_format: GGUF chat template did not render (%s); sending the raw prompt", e)
    _wrap_cache[template] = wrap
    return wrap


def _gguf_template(llm: Any) -> tuple[str, str]:
    try:
        md = getattr(llm, "metadata", None) or {}
        tpl = str(md.get("tokenizer.chat_template") or "")
        eos = ""
        try:
            eos = llm.detokenize([llm.token_eos()]).decode("utf-8", "ignore") if tpl else ""
        except Exception:
            pass
        return tpl, eos
    except Exception:
        return "", ""


def format_raw_prompt(llm: Any, prompt: str) -> str:
    """Return ``prompt`` as one user turn in the model's own format; identity if there is none or it's already wrapped."""
    if not prompt:
        return prompt
    if uses_harmony(llm):
        if prompt.lstrip().startswith("<|start|>"):
            return prompt
        return _HARMONY_PREFIX + prompt + _HARMONY_SUFFIX
    tpl, eos = _gguf_template(llm)
    if not tpl:
        return prompt
    wrap = _template_wrap(tpl, eos)
    if wrap is None:
        return prompt
    pre, suf = wrap
    head = pre.strip()
    if head and prompt.lstrip().startswith(head[: min(len(head), 24)]):
        return prompt
    return pre + prompt + suf
