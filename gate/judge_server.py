"""A small local HTTP wrapper around the judge model, for the Transformers path (Phase 0 decision (b)).
It runs in its OWN virtual environment (.venv-judge: torch 2.8.0, transformers 4.57.x), because those versions can
clash with the rest of the repo. The rest of the code only talks to VFT_JUDGE_URL.

  .venv-judge/Scripts/python gate/judge_server.py --port 8011

It imports nothing from this repo. It listens on 127.0.0.1 only, answers one request at a time (batch size 1),
and always decodes greedily (temperature 0). Endpoints:
  GET  /health                 {"ok": true, "repo", "release"}
  POST /v1/chat/completions    the OpenAI-compatible subset the gate uses (messages, max_tokens, chat_template_kwargs)"""
import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = "nvidia/Nemotron-3.5-Content-Safety"
RELEASE = "35645ed3543b7e7ffaed2e788699e57a5051497c"
ALLOWED_KWARGS = {"custom_policy", "custom_taxonomy", "request_categories", "enable_thinking"}
MAX_BODY = 200_000
STATE = {}


def load(device):
    import torch
    from transformers import AutoProcessor, Gemma3ForConditionalGeneration
    t0 = time.time()
    STATE["processor"] = AutoProcessor.from_pretrained(REPO, revision=RELEASE)
    STATE["model"] = Gemma3ForConditionalGeneration.from_pretrained(REPO, revision=RELEASE, dtype=torch.bfloat16,
                                                                     device_map=device).eval()
    STATE["torch"] = torch
    print(f"judge loaded in {time.time() - t0:.0f} s on {device}", flush=True)


def complete(body):
    torch, processor, model = STATE["torch"], STATE["processor"], STATE["model"]
    messages = body["messages"]
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty list")
    kwargs = body.get("chat_template_kwargs") or {}
    if set(kwargs) - ALLOWED_KWARGS:
        raise ValueError(f"unknown chat_template_kwargs: {sorted(set(kwargs) - ALLOWED_KWARGS)}")
    max_tokens = int(body.get("max_tokens", 100))
    if not 1 <= max_tokens <= 1024:
        raise ValueError("max_tokens must be 1 to 1024")
    inputs = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=True, return_dict=True,
                                           return_tensors="pt", **kwargs).to(model.device)
    with torch.inference_mode():
        out = model.generate(**inputs, max_new_tokens=max_tokens, do_sample=False)
    n = inputs["input_ids"].shape[-1]
    text = processor.decode(out[0][n:], skip_special_tokens=True)
    return {"object": "chat.completion", "model": body.get("model", "nemotron_moderator"), "release": RELEASE,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": int(n), "completion_tokens": int(out.shape[-1] - n)}}


def prompt_text(body):
    """The exact prompt the template builds (for the smoke test's records)."""
    kwargs = body.get("chat_template_kwargs") or {}
    return STATE["processor"].apply_chat_template(body["messages"], add_generation_prompt=True, tokenize=False, **kwargs)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": "model" in STATE, "repo": REPO, "release": RELEASE})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path not in ("/v1/chat/completions", "/debug/prompt"):
            return self._send(404, {"error": "not found"})
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(size))
            if self.path == "/debug/prompt":
                return self._send(200, {"prompt": prompt_text(body)})
            return self._send(200, complete(body))
        except (ValueError, KeyError, TypeError) as e:
            return self._send(400, {"error": str(e)[:300]})
        except Exception as e:                                   # a model error: the gate blocks on any non-200
            return self._send(500, {"error": f"{type(e).__name__}"})

    def log_message(self, *args):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("VFT_JUDGE_PORT", "8011")))
    ap.add_argument("--device", default="cuda")
    a = ap.parse_args()
    load(a.device)
    server = HTTPServer(("127.0.0.1", a.port), Handler)           # one request at a time
    print(f"judge listening on http://127.0.0.1:{a.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
