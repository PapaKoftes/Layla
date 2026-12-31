"""Engine measured WITHOUT Layla: raw streamed /v1/chat/completions, engine-reported token counts.
Compare with engine_worker (Layla's inference path) to see what Layla's layer costs."""
from __future__ import annotations

import json
import sys
import time
import urllib.request

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from engine_worker import PROMPTS, _ntok  # noqa: E402


def stream(url: str, model: str, prompt: str, max_tokens: int) -> dict:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens,
            "temperature": 0.2, "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    first = last = None
    text, usage = [], {}
    with urllib.request.urlopen(req, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            d = json.loads(line[5:])
            if d.get("usage"):
                usage = d["usage"]
            for ch in d.get("choices") or []:
                s = (ch.get("delta") or {}).get("content") or ""
                if s:
                    now = time.perf_counter()
                    first = first or now
                    last = now
                    text.append(s)
    full = "".join(text)
    gen_s = (last - first) if first and last and last > first else None
    ct = usage.get("completion_tokens")
    return {"ttft_s": round(first - t0, 3) if first else None, "engine_completion_tokens": ct,
            "engine_prompt_tokens": usage.get("prompt_tokens"),
            "gen_tps_engine_count": round((ct - 1) / gen_s, 1) if ct and gen_s else None,
            "gen_tps_o200k": round((_ntok(full) - _ntok(text[0])) / gen_s, 1) if gen_s and text else None,
            "chunks": len(text), "text": full[:100]}


if __name__ == "__main__":
    url, model = sys.argv[1], sys.argv[2]
    stream(url, model, "Say OK.", 8)
    out = {name: stream(url, model, p, mt) for name, (p, mt) in PROMPTS.items()}
    out["code_512"] = stream(url, model, PROMPTS["code"][0] + " Include docstrings and 5 unit tests.", 512)
    print(json.dumps(out, indent=1))
