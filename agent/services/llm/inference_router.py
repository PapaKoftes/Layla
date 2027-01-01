"""
Inference router. Routes LLM completion requests to the appropriate backend:
- llama_cpp: local GGUF via llama-cpp-python
- openai_compatible: vLLM, LiteLLM, or any OpenAI-compatible HTTP API
- ollama: Ollama server (uses OpenAI-compatible /v1/chat/completions when available)
- cluster: offload to a paired Layla device on the LAN (Phase 9.3)

Config: inference_backend ("auto" | "llama_cpp" | "openai_compatible" | "ollama").
When "auto": no llama_server_url → llama_cpp; URL with port 11434 → ollama; else → openai_compatible.

Cluster offloading fallback chain (when cluster_offload_enabled=true):
  local GPU → local CPU → paired device (highest tier) → queue for later
"""
from __future__ import annotations

import json as _json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Generator

logger = logging.getLogger("layla")

from runtime_safety import REPO_ROOT  # noqa: E402 — one owner for the repo_root path

_BACKENDS = ("llama_cpp", "openai_compatible", "ollama", "litellm", "onnx")
_AUTO = "auto"


def ollama_http_base(cfg: dict) -> str:
    """Ollama API base URL: ollama_base_url wins, else llama_server_url (legacy)."""
    u = (cfg.get("ollama_base_url") or "").strip().rstrip("/")
    if u:
        return u
    return (cfg.get("llama_server_url") or "").strip().rstrip("/")


def _detect_backend(cfg: dict) -> str:
    """Detect backend from config. Returns one of _BACKENDS."""
    explicit = (cfg.get("inference_backend") or "").strip().lower()
    if explicit and explicit != _AUTO and explicit in _BACKENDS:
        return explicit
    # ONNX Runtime GenAI backend (BL-159): auto-selected when an ONNX model dir is set.
    if (cfg.get("onnx_model_path") or "").strip():
        return "onnx"
    if (cfg.get("ollama_base_url") or "").strip():
        return "ollama"
    url = (cfg.get("llama_server_url") or "").strip().rstrip("/")
    if not url:
        return "llama_cpp"
    # Ollama default port 11434
    if ":11434" in url or url.endswith(":11434"):
        return "ollama"
    if "ollama" in url.lower():
        return "ollama"
    return "openai_compatible"


def _get_backend(cfg: dict) -> str:
    """Return effective backend for current config."""
    return _detect_backend(cfg)


def effective_inference_backend(cfg: dict) -> str:
    """Public alias for the resolved backend: llama_cpp | openai_compatible | ollama | litellm."""
    return _get_backend(cfg)


def inference_backend_uses_local_gguf(cfg: dict) -> bool:
    """True when completions load GGUF in-process (subprocess workers would duplicate RAM)."""
    return _get_backend(cfg) == "llama_cpp"


def _auth_headers(cfg: dict) -> dict:
    """Request headers for an OpenAI-compatible call, adding `Authorization: Bearer <inference_api_key>`
    when configured (resolved from the OS keyring). This is what lets Layla reach an AUTHENTICATED cloud
    endpoint (OpenRouter / OpenAI / together.ai / a secured vLLM) — the previous path sent no auth header,
    so it only worked with unauthenticated local servers. Empty key -> no header (unchanged behavior)."""
    headers = {"Content-Type": "application/json"}
    try:
        from services.safety.secret_store import get_secret
        key = (get_secret("inference_api_key", cfg.get("inference_api_key")) or "").strip()
    except Exception:
        key = (cfg.get("inference_api_key") or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _openai_compatible_url(url: str) -> str:
    """OpenAI-compatible servers use /v1/chat/completions."""
    return url.rstrip("/")


def _openai_compatible_base_urls(cfg: dict) -> list[str]:
    u = (cfg.get("llama_server_url") or "").strip().rstrip("/")
    out: list[str] = []
    if u:
        out.append(u)
    for x in cfg.get("inference_fallback_urls") or []:
        sx = str(x).strip().rstrip("/")
        if sx and sx not in out:
            out.append(sx)
    return out


def _same_origin(a: str, b: str) -> bool:
    """True when two URLs share scheme+host+port. Used to keep the Bearer token on the host it belongs
    to and NOT leak it to cross-host failover endpoints."""
    from urllib.parse import urlsplit
    try:
        pa, pb = urlsplit(a), urlsplit(b)
        return (pa.scheme, pa.hostname, pa.port) == (pb.scheme, pb.hostname, pb.port)
    except Exception:
        return a == b


def _is_plaintext_nonlocal(url: str) -> bool:
    """True when url is http:// to a non-loopback host — sending a Bearer token there exposes it in cleartext."""
    from urllib.parse import urlsplit
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        return p.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1", "")
    except Exception:
        return False


_tls_warned: set[str] = set()

# llama.cpp's server takes llama.cpp-only request fields (a GBNF "grammar", per-request chat_template_kwargs);
# a real OpenAI-style API rejects unknown fields, so they are sent only to a server that proved it is llama.cpp.
_llama_cpp_server_cache: dict[str, bool] = {}
_reasoning_warned: set[str] = set()
# Template tokens that end a message INSIDE one assistant turn (harmony's analysis -> final), never the turn.
_SERVER_TEMPLATE_MID_TURN_TOKENS = frozenset({"<|end|>"})
# url -> most stop strings that server accepts. OpenAI's API and strict clones (Basalt) reject more than 4
# with a 400; Layla's anti-echo list is ~27, so without this every answer to such a server came back empty.
_stop_cap: dict[str, int] = {}


def _stop_limit_from_400(err: Exception) -> int | None:
    """If ``err`` is an HTTP 400 that rejects the stop list, return how many stops the server takes."""
    import re
    if not isinstance(err, urllib.error.HTTPError) or err.code != 400:
        return None
    try:
        detail = err.read().decode("utf-8", "replace")
    except Exception:
        detail = ""
    err.layla_detail = detail[:300]  # type: ignore[attr-defined]
    if "stop" not in detail.lower():
        return None
    m = re.search(r"at most (\d+)", detail)
    return max(1, int(m.group(1))) if m else 4

def _http_error_detail(err: Exception) -> str:
    """The server's own reason for an HTTP error (its JSON error.message, else the body), read once."""
    if not isinstance(err, urllib.error.HTTPError):
        return ""
    detail = getattr(err, "layla_detail", None)
    if detail is None:
        try:
            detail = err.read().decode("utf-8", "replace")[:300]
        except Exception:
            detail = ""
        err.layla_detail = detail  # type: ignore[attr-defined]
    try:
        j = _json.loads(detail)
        e = j.get("error") if isinstance(j, dict) else None
        msg = (e.get("message") if isinstance(e, dict) else e) or (j.get("message") if isinstance(j, dict) else "")
        if msg:
            return str(msg)[:300]
    except Exception:
        pass
    return detail.strip()[:300]


def _request_failed_message(err: Exception) -> str:
    """What the operator sees when the model server fails. Live: Basalt refused every request with "RAM low ...
    request stopped" and Layla showed only "HTTP Error 500 ... Is the model server running?" - the reason that says
    what to do was dropped. A failed stream used to show nothing at all."""
    detail = _http_error_detail(err)
    if isinstance(err, urllib.error.HTTPError):
        return (f"The model server refused the request (HTTP {err.code})"
                + (f": {detail}" if detail else "."))
    return f"Could not reach the model server ({err!s}). Is it running?"


# Shown when a thinking model spent its whole budget on hidden reasoning and returned no answer. Live (2026-12-10,
# jinx-20b and Qwen4 on llama-server): every reply came back empty and the operator saw a canned "Ready. What
# do you need?" instead of being told why.
REASONING_ONLY_NOTE = (
    "The model returned only hidden reasoning and no answer (it used its whole token budget thinking). "
    "Start the model server with thinking off (llama-server: --reasoning off --reasoning-budget 0) or choose a non-thinking model."
)


def is_llama_cpp_server(cfg: dict, url: str | None = None) -> bool:
    """True when ``url`` (default: llama_server_url) is a llama.cpp server: its GET /props answers with
    llama.cpp's own keys. Cached per URL; any failure means False (never send it llama.cpp-only fields)."""
    u = (url or cfg.get("llama_server_url") or "").strip().rstrip("/")
    if not u:
        return False
    if u in _llama_cpp_server_cache:
        return _llama_cpp_server_cache[u]
    if cfg.get("model_server_enabled"):
        from services.llm import model_server as _ms

        _ms.wait_until_ready(cfg, timeout=float(cfg.get("model_server_start_timeout_seconds") or 600))
    try:
        req = urllib.request.Request(u + "/props", headers=_auth_headers(cfg), method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            props = _json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as e:
        # NOT cached: a server still loading (connection refused / 503) would otherwise be marked "not llama.cpp"
        # for the whole session, silently turning off grammar-constrained decisions.
        logger.debug("is_llama_cpp_server(%s): %s", u, e)
        return False
    ok = isinstance(props, dict) and ("default_generation_settings" in props or "build_info" in props)
    _llama_cpp_server_cache[u] = ok
    return ok


def _llama_cpp_fields(cfg: dict, url: str) -> dict:
    """Per-request fields for a llama.cpp server: thinking off unless the operator turned it back on."""
    if not is_llama_cpp_server(cfg, url) or not bool(cfg.get("remote_disable_thinking", True)):
        return {}
    return {"chat_template_kwargs": {"enable_thinking": False}}


def _reasoning_only(message: dict) -> bool:
    return not str(message.get("content") or "").strip() and bool(str(message.get("reasoning_content") or "").strip())


def _warn_reasoning_only(url: str) -> None:
    if url not in _reasoning_warned:
        _reasoning_warned.add(url)
        logger.warning("openai_compatible %s returned reasoning but no answer: the model is thinking through its "
                       "whole budget (llama-server: start it with --reasoning off --reasoning-budget 0)", url)


def run_completion_openai_compatible(
    cfg: dict,
    prompt: str,
    max_tokens: int,
    temperature: float,
    top_p: float,
    repeat_penalty: float,
    top_k: int,
    stop: list[str],
    stream: bool,
    timeout: int,
    _llm_lock: threading.Lock,
    model_name: str | None = None,
    extra_body: dict | None = None,
) -> dict | Generator[str, None, None]:
    """Run completion via OpenAI-compatible HTTP API (vLLM, LiteLLM, etc.).

    ``extra_body`` adds request fields (e.g. a llama.cpp ``grammar``); callers send llama.cpp-only fields only
    after ``is_llama_cpp_server``. A reply that is reasoning with no answer becomes REASONING_ONLY_NOTE, never "".
    """
    urls = _openai_compatible_base_urls(cfg)
    if not urls:
        return {"choices": [{"message": {"content": "No llama_server_url configured."}}]}
    if cfg.get("model_server_enabled"):
        from services.llm import model_server as _ms

        if not _ms.wait_until_ready(cfg, timeout=float(cfg.get("model_server_start_timeout_seconds") or 600)):
            _st = _ms.status(cfg)
            msg = (f"The model server is not running ({_st.get('status')}: {_st.get('error') or 'no detail'}). "
                   "Check Status in the side panel or the model server log.")
            if stream:
                return iter([msg])
            return {"choices": [{"message": {"content": msg}}]}
    model_name = model_name or cfg.get("remote_model_name") or "layla"
    # The server applies the chat template itself, so the reply starts at "<|start|>assistant" and a harmony
    # (gpt-oss / jinx) model writes "<|channel|>analysis<|message|>...<|end|>" BEFORE its final answer. "<|end|>"
    # as a stop cut every such reply there. MEASURED (b13132, jinx-20b, v1's real "say hi" reply request): with
    # --reasoning-budget 0 it stopped after 4 tokens with content "<|channel|>analysis<|message|>"; without the
    # budget it came back reasoning-only, content "". Without "<|end|>": a real answer in 0.28 s. The in-process
    # path keeps it: its raw prompt already ends inside the final channel (prompt_format._HARMONY_SUFFIX).
    stop = [s for s in (stop or []) if s not in _SERVER_TEMPLATE_MID_TURN_TOKENS]
    body: dict[str, Any] = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": stream,
        "stop": stop,
        "top_p": top_p,
        "repeat_penalty": repeat_penalty,
        "top_k": top_k,
    }
    primary_url = urls[0]
    body.update(_llama_cpp_fields(cfg, primary_url))
    if extra_body:
        body.update(extra_body)

    def _data(url: str) -> bytes:
        cap = _stop_cap.get(url)
        b = dict(body, stop=list(stop or [])[:cap]) if cap is not None else body
        return _json.dumps(b).encode("utf-8")

    _headers = _auth_headers(cfg)
    _has_auth = "Authorization" in _headers
    _plain_headers = {"Content-Type": "application/json"}
    # TLS hygiene: warn once per host if a Bearer token would go over cleartext http:// to a non-loopback
    # endpoint. We still send it (the operator configured it), but flag the exposure.
    if _has_auth and _is_plaintext_nonlocal(primary_url) and primary_url not in _tls_warned:
        _tls_warned.add(primary_url)
        logger.warning("inference_api_key is being sent over plaintext http:// to a non-local host (%s) - "
                       "use https:// so the token is not exposed in transit", primary_url)

    def _one_request(url: str) -> urllib.request.Request:
        # Scope the Bearer token to the PRIMARY origin only. inference_api_key belongs to
        # llama_server_url; attaching it to cross-host failover URLs would leak a provider-scoped
        # secret to a different host. Same-origin fallbacks still get it.
        headers = _headers if (_has_auth and _same_origin(url, primary_url)) else _plain_headers
        return urllib.request.Request(
            _openai_compatible_url(url) + "/v1/chat/completions",
            data=_data(url),
            method="POST",
            headers=headers,
        )

    def _open(url: str):
        """urlopen; a 400 rejecting the stop list is remembered per server and retried once with fewer stops."""
        try:
            return urllib.request.urlopen(_one_request(url), timeout=timeout)
        except urllib.error.HTTPError as e:
            cap = _stop_limit_from_400(e)
            if cap is None or url in _stop_cap or len(stop or []) <= cap:
                _det = _http_error_detail(e)
                if _det:
                    logger.warning("model server %s rejected the request (HTTP %s): %s", url, e.code, _det)
                raise
            _stop_cap[url] = cap
            logger.warning("model server %s takes at most %d stop strings; sending the first %d of %d",
                           url, cap, cap, len(stop or []))
            return urllib.request.urlopen(_one_request(url), timeout=timeout)

    try:
        if stream:
            def gen():
                said = thought = False
                try:
                    with _open(primary_url) as resp:
                        for line in resp:
                            line = line.decode("utf-8").strip()
                            if not line or not line.startswith("data: ") or line == "data: [DONE]":
                                continue
                            try:
                                chunk = _json.loads(line[6:])
                                delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                                text = delta.get("content") or ""
                                thought = thought or bool(delta.get("reasoning_content"))
                                if text:
                                    said = True
                                    yield text
                            except Exception as e:
                                logger.debug("stream chunk parse: %s", e)
                    if thought and not said:
                        _warn_reasoning_only(primary_url)
                        yield REASONING_ONLY_NOTE
                except Exception as e:
                    logger.exception("remote completion stream failed: %s", e)
                    if not said:
                        yield _request_failed_message(e)

            return gen()
        last_exc: Exception | None = None
        for url in urls:
            try:
                with _open(url) as resp:
                    raw = resp.read().decode("utf-8")
                try:
                    out = _json.loads(raw)
                except _json.JSONDecodeError:
                    return {"choices": [{"message": {"content": "Remote server returned invalid JSON."}}]}
                try:
                    msg = (out.get("choices") or [{}])[0].get("message") or {}
                    if _reasoning_only(msg):
                        _warn_reasoning_only(url)
                        msg["content"] = REASONING_ONLY_NOTE
                except Exception as e:
                    logger.debug("reasoning-only check: %s", e)
                return out
            except urllib.error.HTTPError as e:
                last_exc = e
                if e.code >= 500 and url != urls[-1]:
                    logger.warning("openai_compatible %s HTTP %s; trying fallback", url, e.code)
                    continue
                break
            except Exception as e:
                last_exc = e
                if url != urls[-1]:
                    logger.warning("openai_compatible %s failed: %s; trying fallback", url, e)
                    continue
                break
        err = last_exc or RuntimeError("unknown")
        return {"choices": [{"message": {"content": _request_failed_message(err)}}]}
    except Exception as e:
        logger.exception("remote completion failed: %s", e)
        return {"choices": [{"message": {"content": _request_failed_message(e)}}]}


def run_completion_ollama(
    cfg: dict,
    prompt: str,
    max_tokens: int,
    temperature: float,
    top_p: float,
    repeat_penalty: float,
    top_k: int,
    stop: list[str],
    stream: bool,
    timeout: int,
    _llm_lock: threading.Lock,
    model_name: str | None = None,
) -> dict | Generator[str, None, None]:
    """Run completion via Ollama. Uses /v1/chat/completions (OpenAI-compatible)."""
    url = ollama_http_base(cfg)
    if not url:
        return {"choices": [{"message": {"content": "No ollama_base_url or llama_server_url configured."}}]}
    model_name = model_name or cfg.get("remote_model_name") or "llama3.1"
    body = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": stream,
        "stop": stop,
        "top_p": top_p,
        "repeat_penalty": repeat_penalty,
        "top_k": top_k,
    }
    data = _json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url + "/v1/chat/completions",
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        if stream:
            def gen():
                # A failure is shown, never an empty reply. MEASURED: Ollama's engine crashed on two of three
                # models (HTTP 500 "CUDA error") and the operator got a blank answer every time.
                yielded = False
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        for line in resp:
                            line = line.decode("utf-8").strip()
                            if not line or not line.startswith("data: ") or line == "data: [DONE]":
                                continue
                            try:
                                chunk = _json.loads(line[6:])
                            except Exception as e:
                                logger.debug("stream chunk parse: %s", e)
                                continue
                            err = chunk.get("error") if isinstance(chunk, dict) else None
                            if err:
                                msg = (err.get("message") if isinstance(err, dict) else str(err)) or "unknown error"
                                yield ("\n\n" if yielded else "") + f"Ollama stopped the reply: {msg}"
                                return
                            delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                            text = delta.get("content") or ""
                            if text:
                                yielded = True
                                yield text
                except Exception as e:
                    logger.warning("ollama completion stream failed: %s", e)
                    yield ("\n\n" if yielded else "") + _request_failed_message(e).replace("model server", "Ollama server")
            return gen()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        try:
            return _json.loads(raw)
        except _json.JSONDecodeError:
            return {"choices": [{"message": {"content": "Ollama returned invalid JSON."}}]}
    except Exception as e:
        logger.warning("ollama completion failed: %s", e)
        return {"choices": [{"message": {"content": _request_failed_message(e).replace("model server", "Ollama server")}}]}


def _is_kv_corruption(exc: BaseException) -> bool:
    """True for llama-cpp's corrupted-KV-cache errors ("could not broadcast ... shape ..."), which a fresh
    instance fixes. Never for running out of memory: numpy's "Unable to allocate 786. MiB for an array with
    shape (1024, 201088)" also says "shape", and treating it as corruption (live 2026-12-15, jinx-20b) dropped
    the working model and reloaded 12 GB into the same memory pressure - ~25 s with no model at all."""
    if isinstance(exc, MemoryError):  # numpy's _ArrayMemoryError subclasses MemoryError
        return False
    msg = str(exc)
    if "Unable to allocate" in msg:
        return False
    return "broadcast" in msg or "shape" in msg


def run_completion_llama_cpp(
    cfg: dict,
    prompt: str,
    max_tokens: int,
    temperature: float,
    top_p: float,
    repeat_penalty: float,
    top_k: int,
    stop: list[str],
    stream: bool,
    _get_llm: Any,
    _llm_lock: threading.Lock,
    reasoning_budget: int | None = None,
) -> dict | Generator[str, None, None]:
    """Run completion via local llama-cpp-python. reasoning_budget for thinking models."""
    llm = _get_llm()
    # Off by default: see the measurement in _call_create_completion below. Turning this on
    # costs ~22s of first-token latency on every turn after the first.
    _reset_kv_each_call = bool(cfg.get("llm_reset_kv_each_call", False))
    extra_kw = {}
    if reasoning_budget is not None:
        extra_kw["reasoning_budget"] = reasoning_budget
    # If llama-cpp-python doesn't support reasoning_budget, drop it (TypeError)
    def _call_create_completion(stream_mode: bool = False, **kwargs):
        # NO per-call KV reset. This used to unconditionally call kv_cache_clear() + reset()
        # before EVERY completion, which threw away llama.cpp's prefix reuse: it compares the
        # incoming tokens against what is already in context and evaluates only the divergent
        # suffix. reset() sets n_tokens = 0, so there was never anything to match against and
        # every turn re-prefilled the whole system head from scratch on 4 CPU threads.
        #
        # MEASURED on this box (Qwen2.5-3B-Q4_K_M, n_ctx 2048, 827-token head), four turns with
        # a stable head and a DIFFERENT goal and memory line each turn — i.e. the real shape of
        # a conversation, not an artificial identical prompt:
        #     with the reset:  22.64s  22.59s  22.84s  23.15s   (every turn pays full prefill)
        #     without:         22.40s   0.68s   0.66s   0.52s
        # Cold-turn cost is unchanged (3-sample means 23.44s with vs 22.61s without — the reset
        # was, if anything, slightly worse and much noisier). Output is BYTE-IDENTICAL at
        # temperature 0, fresh instance vs reused context, over five different prompts.
        #
        # WHY IT WAS SAFE TO REMOVE. The reset arrived in ae43ac0 as part of timeout fencing,
        # not as a fix for ordinary turns, and its own comment only argues that doing ONE of the
        # two calls is worse than doing both — not that doing NEITHER is unsafe. Doing neither is
        # the path llama-cpp maintains itself: create_completion owns n_tokens and the KV cache.
        # The abnormal case the fencing existed for is already handled a level up —
        # llm_gateway.invalidate_llm_cache() rebuilds the Llama instance after a timeout, so a
        # half-evaluated context is discarded rather than reused. _llm_lock serialises callers,
        # so there is no concurrent-eval race for this to guard either.
        #
        # If a future llama-cpp regression makes stale context bite, set llm_reset_kv_each_call
        # to restore the old behaviour rather than re-adding the lines — the cost is ~22s of
        # first-token latency on every turn after the first, so it should be a deliberate choice.
        if _reset_kv_each_call:
            try:
                llm._ctx.kv_cache_clear()
            except Exception:
                pass
            try:
                llm.reset()  # sets n_tokens = 0
            except Exception:
                pass
        kwargs.pop("reasoning_budget", None)  # not supported in 0.3.16
        from services.llm.prompt_format import format_raw_prompt

        return llm.create_completion(format_raw_prompt(llm, prompt), stream=stream_mode, **kwargs)
    if stream:
        def gen():
            yielded_any = False
            for _attempt in range(2):
                try:
                    with _llm_lock:
                        for chunk in _call_create_completion(
                            stream_mode=True,
                            max_tokens=max_tokens,
                            temperature=temperature,
                            top_p=top_p,
                            repeat_penalty=repeat_penalty,
                            top_k=top_k,
                            stop=stop,
                            **extra_kw,
                        ):
                            t = (chunk.get("choices") or [{}])[0].get("text") or ""
                            if t:
                                yielded_any = True
                                yield t
                    return  # success
                except Exception as _se:
                    _emsg = str(_se)
                    # KV-cache corruption ("broadcast"/"shape"): only retry if we have NOT
                    # emitted anything yet. Retrying AFTER partial output re-runs the whole
                    # completion and re-yields every token, concatenating a second (mangled)
                    # copy onto the consumer's buffer — the duplicated/mangled-reply bug.
                    if _is_kv_corruption(_se) and _attempt == 0 and not yielded_any:
                        try:
                            from services.llm.llm_gateway import invalidate_llm_cache
                            invalidate_llm_cache()
                        except Exception:
                            pass
                        continue
                    raise
        return gen()
    import concurrent.futures as _cf
    timeout_s = int(cfg.get("llm_local_timeout_seconds", 180) or 180)
    with _llm_lock:
        # Do NOT use the executor as a `with` block: its __exit__ (like shutdown(wait=True)) JOINS the
        # worker, so a HUNG completion would block HERE despite the timeout below — while holding
        # _llm_lock — stalling every other LLM caller (audit #13). Detach a hung worker instead of joining.
        ex = _cf.ThreadPoolExecutor(max_workers=1)
        fut = ex.submit(
            _call_create_completion,
            False,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            repeat_penalty=repeat_penalty,
            top_k=top_k,
            stop=stop,
            **extra_kw,
        )
        try:
            out = fut.result(timeout=max(10, timeout_s))
        except _cf.TimeoutError:
            # Detach the hung worker without joining so the lock releases (an effective timeout). BUT the
            # detached worker is STILL running llm.create_completion() natively on the shared Llama
            # instance — so we MUST fence that instance before releasing _llm_lock, or the next caller
            # would run kv_cache_clear()/reset()/create_completion() on the SAME instance concurrently
            # (llama-cpp drops the GIL during C inference → native heap-corruption race). Fence by
            # dropping the module cache so the next caller builds a FRESH instance; the detached worker
            # keeps its own reference to the old one until it finishes, so no two callers ever touch the
            # same native context. (Cache-drop is Python-ref-only; it does not free the worker's C object.
            # already_locked=True: we already hold _llm_lock, and the earlier claim that invalidating here
            # corrupts state was wrong — this is exactly the fence the single-in-flight invariant needs.)
            ex.shutdown(wait=False, cancel_futures=True)
            try:
                from services.llm.llm_gateway import invalidate_llm_cache
                invalidate_llm_cache(already_locked=True)
            except Exception:
                pass
            return {"choices": [{"message": {"content": "Local LLM timed out. Please retry."}}]}
        except Exception as _fe:
            # The completion FAILED (worker finished), so it is safe to recover the KV cache here.
            ex.shutdown(wait=False, cancel_futures=True)
            if _is_kv_corruption(_fe):
                try:
                    from services.llm.llm_gateway import invalidate_llm_cache
                    invalidate_llm_cache()
                except Exception:
                    pass
            raise
        else:
            ex.shutdown(wait=False)
    if isinstance(out, dict):
        return out
    text = "".join((c.get("choices") or [{}])[0].get("text") or "" for c in out)
    return {"choices": [{"message": {"content": text}}]}


def _resolve_model_override(override: str | None, cfg: dict) -> str | None:
    """Resolve model_override (task type or raw name) to model name for remote backends."""
    if not override or override == "default":
        return None
    if override in ("coding", "reasoning", "chat"):
        try:
            from services.llm.model_router import route_model
            return route_model(override)
        except Exception:
            return None
    return override  # raw model name


def apply_decoding_determinism(cfg: dict | None, temperature: float, top_p: float, top_k: int) -> "tuple[float, float, int]":
    """Release-gate determinism (BL-107 / REQ-22): when `deterministic_decoding_enabled` is set,
    force GREEDY decoding — temperature 0, top_k 1, top_p 1 — so eval / release-gate runs are
    reproducible (same prompt → same output). Greedy needs no seed plumbing (there's no sampling
    randomness to seed). Off by default, so normal chat keeps its configured sampling. Returns the
    (possibly overridden) (temperature, top_p, top_k)."""
    if cfg and cfg.get("deterministic_decoding_enabled", False):
        return 0.0, 1.0, 1
    return temperature, top_p, top_k


_onnx_cache: dict[str, Any] = {}


def _onnx_error(msg: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "error"}],
            "error": msg, "backend": "onnx"}


def _onnx_ret(d: dict, stream: bool):
    """Respect the stream contract. When stream=True the caller (llm_gateway._counting_gen) ITERATES
    the return value expecting a token generator — returning the raw dict made it iterate the dict and
    yield its KEYS ('choices', 'backend'/'error') as literal reply tokens ('choicesbackend'). So on the
    stream path wrap the assistant text in a single-chunk generator; otherwise return the dict as before."""
    if not stream:
        return d
    def _gen():
        try:
            yield (d.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""
        except Exception as _e:
            logger.debug("onnx stream chunk extract failed: %s", _e)
            yield ""
    return _gen()


def run_completion_onnx(
    cfg: dict, prompt: str, max_tokens: int, temperature: float,
    stop: list[str] | None, stream: bool, timeout: int,
) -> dict:
    """ONNX Runtime GenAI backend (BL-159) — local inference for ONNX-format models.

    Prebuilt-OSS: `onnxruntime-genai`. Degrades gracefully — a missing library or model
    dir returns an OpenAI-shaped error dict rather than raising, so callers/tests are safe.
    (Streaming falls back to a single block; the agent tolerates non-streamed completions.)
    """
    model_dir = (cfg.get("onnx_model_path") or "").strip()
    if not model_dir or not Path(model_dir).exists():
        return _onnx_ret(_onnx_error(f"onnx_model_path not found: {model_dir!r}"), stream)
    try:
        import onnxruntime_genai as og
    except Exception:
        return _onnx_ret(_onnx_error("onnxruntime-genai not installed (pip install onnxruntime-genai)"), stream)
    try:
        cached = _onnx_cache.get(model_dir)
        if cached is None:
            model = og.Model(model_dir)
            tokenizer = og.Tokenizer(model)
            cached = _onnx_cache[model_dir] = (model, tokenizer)
        model, tokenizer = cached
        input_ids = tokenizer.encode(prompt)
        params = og.GeneratorParams(model)
        params.set_search_options(
            # max_length is the TOTAL sequence budget — use the real ENCODED prompt-token count, not the
            # whitespace word count, or a multi-thousand-token system prompt undercounts and max_length
            # falls below the prompt length → zero generated tokens.
            max_length=int(max_tokens) + len(input_ids),
            temperature=float(max(0.0, temperature)),
            do_sample=temperature > 0.0,
        )
        params.input_ids = input_ids
        out_tokens = model.generate(params)
        text = tokenizer.decode(out_tokens[0]) if out_tokens else ""
        if text.startswith(prompt):
            text = text[len(prompt):]
        for s in stop or []:
            i = text.find(s)
            if i != -1:
                text = text[:i]
        return _onnx_ret({"choices": [{"message": {"role": "assistant", "content": text.strip()},
                                       "finish_reason": "stop"}], "backend": "onnx"}, stream)
    except Exception as e:  # noqa: BLE001
        logger.warning("onnx completion failed: %s", e)
        return _onnx_ret(_onnx_error(f"onnx inference error: {e}"), stream)


def run_completion(
    prompt: str,
    max_tokens: int = 256,
    temperature: float = 0.2,
    stream: bool = False,
    stop: list[str] | None = None,
    timeout_seconds: int | None = None,
    *,
    cfg_override: dict | None = None,
    _get_llm: Any = None,
    _llm_lock: threading.Lock | None = None,
    model_override: str | None = None,
    reasoning_budget: int | None = None,
) -> dict | Generator[str, None, None]:
    """
    Route completion to the configured backend.
    Returns dict or generator (when stream=True) in OpenAI-compatible format.
    model_override: "default"|"coding"|"reasoning"|"chat" or raw model name (remote only).
    """
    import runtime_safety
    cfg = cfg_override if isinstance(cfg_override, dict) else runtime_safety.load_config()
    if stop is None:
        from services.llm.llm_gateway import get_stop_sequences
        stop = get_stop_sequences()
    top_p = float(cfg.get("top_p", 0.95))
    repeat_penalty = float(cfg.get("repeat_penalty", 1.1))
    top_k = max(1, int(cfg.get("top_k", 40)))
    # Release-gate/eval determinism (BL-107): force greedy decoding when enabled.
    temperature, top_p, top_k = apply_decoding_determinism(cfg, temperature, top_p, top_k)
    timeout = timeout_seconds if timeout_seconds is not None else 120
    backend = _get_backend(cfg)
    lock = _llm_lock
    if lock is None:
        from services.llm.llm_gateway import llm_serialize_lock
        lock = llm_serialize_lock
    get_llm = _get_llm
    if get_llm is None:
        from services.llm.llm_gateway import _get_llm
        get_llm = _get_llm

    # Resolve model override for remote backends (local llama_cpp uses single model)
    effective_model = None
    # A managed engine serves exactly one model under one alias: a task route (e.g. models.code = "magicoder")
    # would name a model it does not have.
    if backend != "llama_cpp" and cfg.get("model_override_enabled", True) and not cfg.get("model_server_enabled"):
        effective_model = _resolve_model_override(model_override, cfg)
    if backend == "litellm":
        # litellm_default_model owns the LiteLLM model. remote_model_name ("llama3.1" by default) is not a
        # LiteLLM model string: sending it failed every turn with "LLM Provider NOT provided".
        effective_model = effective_model or (cfg.get("litellm_default_model") or "").strip() or None
    elif effective_model is None:
        effective_model = cfg.get("remote_model_name") or ("llama3.1" if backend == "ollama" else "layla")

    if backend == "litellm":
        try:
            from services.llm.litellm_gateway import run_completion_litellm
            return run_completion_litellm(
                cfg, prompt, max_tokens, temperature, stop, stream, timeout,
                model_name=effective_model,
            )
        except ImportError:
            logger.warning("inference_router: litellm backend selected but not installed; falling back to llama_cpp")
            # Fall through to llama_cpp
    if backend == "onnx":
        return run_completion_onnx(cfg, prompt, max_tokens, temperature, stop, stream, timeout)
    if backend == "ollama":
        return run_completion_ollama(
            cfg, prompt, max_tokens, temperature, top_p, repeat_penalty, top_k,
            stop, stream, timeout, lock,
            model_name=effective_model,
        )
    if backend == "openai_compatible":
        return run_completion_openai_compatible(
            cfg, prompt, max_tokens, temperature, top_p, repeat_penalty, top_k,
            stop, stream, timeout, lock,
            model_name=effective_model,
        )
    # llama_cpp
    return run_completion_llama_cpp(
        cfg, prompt, max_tokens, temperature, top_p, repeat_penalty, top_k,
        stop, stream, get_llm, lock,
        reasoning_budget=reasoning_budget,
    )


# ── Cluster offloading (Phase 9.3) ──────────────────────────────────────────

_TIER_RANK = {"cpu": 0, "gpu_low": 1, "gpu_mid": 2, "gpu_high": 3}


def _get_cluster_peers() -> list[dict]:
    """Return paired peers that allow inference offloading, sorted by tier (highest first)."""
    try:
        from services.cluster.mdns_discovery import get_discovered_peers
        peers = get_discovered_peers(max_age_s=60.0)
    except Exception:
        return []
    # Filter to paired devices with inference_offload permission
    try:
        from routers.pairing import _load_paired_devices
        paired = _load_paired_devices()
    except Exception:
        return []
    result = []
    for p in peers:
        iid = p.get("instance_id", "")
        dev = paired.get(iid)
        if dev and dev.get("permissions", {}).get("inference_offload", False):
            result.append(p)
    result.sort(key=lambda x: _TIER_RANK.get(x.get("hardware_tier", "cpu"), 0), reverse=True)
    return result


def run_completion_cluster(
    peer: dict,
    prompt: str,
    max_tokens: int,
    temperature: float,
    stream: bool,
    stop: list[str],
    timeout: int,
    model_name: str | None = None,
) -> dict | Generator[str, None, None]:
    """
    Route a completion request to a paired Layla peer's /agent endpoint via HTTP.
    Uses the peer's OpenAI-compatible /v1/chat/completions proxy.
    Falls back to the peer's own inference routing.
    """
    ip = peer.get("ip", "127.0.0.1")
    port = peer.get("port", 8000)
    peer_name = peer.get("name", ip)
    base_url = f"http://{ip}:{port}"

    # Try peer's OpenAI-compatible endpoint first
    body = _json.dumps({
        "model": model_name or "default",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": stream,
        "stop": stop,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )

    logger.info("cluster_offload: routing to peer %s @ %s:%s", peer_name, ip, port)

    try:
        if stream:
            def gen():
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        for line in resp:
                            line = line.decode("utf-8").strip()
                            if not line or not line.startswith("data: ") or line == "data: [DONE]":
                                continue
                            try:
                                chunk = _json.loads(line[6:])
                                delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                                text = delta.get("content") or ""
                                if text:
                                    yield text
                            except Exception as e:
                                logger.debug("cluster stream chunk: %s", e)
                except Exception as e:
                    logger.warning("cluster_offload stream from %s failed: %s", peer_name, e)
                    yield ""
            return gen()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        try:
            result = _json.loads(raw)
            logger.info("cluster_offload: success from %s", peer_name)
            return result
        except _json.JSONDecodeError:
            return {"choices": [{"message": {"content": f"Cluster peer {peer_name} returned invalid JSON."}}]}
    except Exception as e:
        logger.warning("cluster_offload to %s failed: %s", peer_name, e)
        return {"choices": [{"message": {"content": f"Cluster offload to {peer_name} failed: {e!s}"}}]}


def run_completion_with_fallback(
    prompt: str,
    max_tokens: int = 256,
    temperature: float = 0.2,
    stream: bool = False,
    stop: list[str] | None = None,
    timeout_seconds: int | None = None,
    *,
    cfg_override: dict | None = None,
    _get_llm: Any = None,
    _llm_lock: threading.Lock | None = None,
    model_override: str | None = None,
    reasoning_budget: int | None = None,
) -> dict | Generator[str, None, None]:
    """
    Enhanced run_completion with cluster offloading fallback chain:
      1. Try local inference (GPU or CPU)
      2. If local fails and cluster_offload_enabled=true, try paired peers
      3. Return error if all fail

    Same signature as run_completion() — drop-in replacement.

    NO ENTRY POINT — VERIFIED 2026-07-17 (BL-350). Despite being a "drop-in replacement", nothing in the
    live tree calls this: every caller uses run_completion() directly, so the cluster fallback below is
    unreachable and `cluster_offload_enabled` has no UI and no effect on inference. Together with
    submit_task's zero callers (cluster_network.py) this is why LAN clustering moves zero work.

    Before wiring this in, note the architecture review's verdict (CUT): distributed inference is how you
    run a model that does not FIT locally, at ~2x worse decode — it is not a speedup for a model that
    does fit, and the 3B fits here with room.
    """
    import runtime_safety
    cfg = cfg_override if isinstance(cfg_override, dict) else runtime_safety.load_config()
    cluster_enabled = bool(cfg.get("cluster_offload_enabled", False))

    # Try local first
    try:
        result = run_completion(
            prompt, max_tokens, temperature, stream, stop, timeout_seconds,
            cfg_override=cfg, _get_llm=_get_llm, _llm_lock=_llm_lock,
            model_override=model_override, reasoning_budget=reasoning_budget,
        )
        # For non-streaming, check if the result indicates failure
        if not stream and isinstance(result, dict):
            text = ""
            try:
                text = result["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                pass
            if text and ("failed" in text.lower() or "timed out" in text.lower()):
                raise RuntimeError(f"Local inference signaled failure: {text[:100]}")
        return result
    except Exception as local_err:
        if not cluster_enabled:
            raise
        logger.info("Local inference failed (%s); trying cluster offload...", local_err)
        _saved_local_err = local_err

    # Cluster fallback
    peers = _get_cluster_peers()
    if not peers:
        logger.warning("No cluster peers available for offloading")
        return {"choices": [{"message": {"content":
            f"Local inference failed and no cluster peers available. Error: {_saved_local_err!s}"}}]}

    timeout = timeout_seconds if timeout_seconds is not None else 120
    effective_model = None
    if cfg.get("model_override_enabled", True):
        effective_model = _resolve_model_override(model_override, cfg)

    if stop is None:
        try:
            from services.llm.llm_gateway import get_stop_sequences
            stop = get_stop_sequences()
        except Exception:
            stop = []

    last_err: Exception | None = None
    for peer in peers:
        try:
            result = run_completion_cluster(
                peer, prompt, max_tokens, temperature, stream, stop, timeout,
                model_name=effective_model,
            )
            return result
        except Exception as e:
            last_err = e
            logger.warning("Cluster peer %s failed: %s; trying next...", peer.get("name"), e)

    return {"choices": [{"message": {"content":
        f"All inference targets failed. Local: {_saved_local_err!s}. Last cluster: {last_err!s}"}}]}


def try_cluster_offload_first(
    prompt: str,
    max_tokens: int,
    temperature: float,
    stop: list | None,
    timeout_seconds: int | None,
    cfg: dict,
    model_override: str | None = None,
) -> dict | None:
    """Offload this completion to a BEEFIER paired peer. Returns None to fall back to local.

    WHY THIS EXISTS SEPARATELY FROM run_completion_with_cluster. That function treats the cluster as
    a FAILURE fallback: it runs local first and only reaches for a peer when local raises. On the
    machine this was built for, local never raises — it succeeds slowly — so the peer would never be
    used and the feature would be decorative. The operator's stated intent is the opposite:
    "anchor a potato to a bigger dedicated gaming PC ... to work with a compute cluster". That means
    PREFER the better machine while it is there, not limp to it after a crash.

    ON THE ARCHITECTURE REVIEW'S "CUT" VERDICT, which this deliberately does not follow. That verdict
    reads: "distributed inference is how you run a model that does not FIT locally, at ~2x worse
    decode — it is not a speedup for a model that does fit." It is correct, and it is about a
    DIFFERENT technique: sharding one model across nodes. This does not shard anything. It sends a
    prompt to a peer that runs its own model on its own GPU and returns the text. A 4-core CPU box
    handing work to a GPU box is a genuine speedup, not a 2x decode penalty.

    ONLY offloads to a peer that OUTRANKS this machine (get_best_peer_for_inference(min_tier=...)); a same-tier or
    weaker peer would be pure latency. Returns None on absolutely any problem — no peer, bad reply,
    timeout, exception — so the caller proceeds locally and an unreachable gaming PC degrades to
    "slightly slower than not trying", never to a failed turn.
    """
    if not cfg.get("cluster_offload_enabled", False):
        return None
    try:
        from services.cluster.mdns_discovery import detect_hardware_tier, get_best_peer_for_inference

        _rank = {"cpu": 0, "gpu_low": 1, "gpu_mid": 2, "gpu_high": 3}
        local_tier = (cfg.get("hardware_tier") or "").strip() or detect_hardware_tier()
        peer = get_best_peer_for_inference()
        if not peer:
            return None
        if _rank.get(peer.get("hardware_tier", "cpu"), 0) <= _rank.get(local_tier, 0):
            logger.debug("cluster_offload: best peer does not outrank local (%s); staying local", local_tier)
            return None

        effective_model = None
        if cfg.get("model_override_enabled", True):
            effective_model = _resolve_model_override(model_override, cfg)

        result = run_completion_cluster(
            peer, prompt, max_tokens, temperature, False, stop,
            timeout_seconds if timeout_seconds is not None else 120,
            model_name=effective_model,
        )
        # Only accept a reply that actually carries text; a malformed peer response must not be
        # mistaken for a successful offload and returned to the user as an empty answer.
        text = ""
        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            text = ""
        if not (text or "").strip():
            logger.warning("cluster_offload: peer %s returned no text; falling back to local", peer.get("name"))
            return None
        logger.info("cluster_offload: completion served by peer %s (%s)", peer.get("name"), peer.get("hardware_tier"))
        return result
    except Exception as e:
        logger.warning("cluster_offload failed (%s); falling back to local", e)
        return None


def get_cluster_status() -> dict:
    """Return cluster inference status for UI display."""
    import runtime_safety
    cfg = runtime_safety.load_config()
    enabled = bool(cfg.get("cluster_offload_enabled", False))
    local_tier = (cfg.get("hardware_tier") or "").strip()
    if not local_tier:
        try:
            from services.cluster.mdns_discovery import detect_hardware_tier
            local_tier = detect_hardware_tier()
        except Exception:
            local_tier = "cpu"
    peers = _get_cluster_peers() if enabled else []
    return {
        "cluster_enabled": enabled,
        "local_tier": local_tier,
        "local_backend": _get_backend(cfg),
        "available_peers": len(peers),
        "peers": [
            {
                "name": p.get("name"),
                "ip": p.get("ip"),
                "port": p.get("port"),
                "tier": p.get("hardware_tier"),
                "models": p.get("models", []),
            }
            for p in peers
        ],
        "fallback_chain": _build_fallback_chain_description(cfg, local_tier, peers),
    }


def _build_fallback_chain_description(cfg: dict, local_tier: str, peers: list) -> list[str]:
    """Build a human-readable fallback chain for diagnostics."""
    chain = []
    backend = _get_backend(cfg)
    if backend == "llama_cpp":
        chain.append(f"Local GGUF ({local_tier})")
    elif backend == "ollama":
        chain.append(f"Ollama ({local_tier})")
    elif backend == "openai_compatible":
        chain.append(f"OpenAI-compatible server ({local_tier})")
    for p in peers:
        chain.append(f"Peer: {p.get('name')} ({p.get('hardware_tier', 'cpu')}) @ {p.get('ip')}:{p.get('port')}")
    chain.append("Error: all targets exhausted")
    return chain
