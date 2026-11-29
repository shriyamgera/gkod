"""Our fine-tuned model, behind the API.

POST /make sends the site's own words (its system prompt and the request text) to the model server and returns the
answer. The model server is mlx-lm's HTTP server (`mlx_lm.server`), started on the Mac itself, outside Docker, with
the base model and the picked LoRA adapter (ml/scripts/serve-model.sh); it speaks the OpenAI chat format.

What the API adds: one answer at a time, a time limit, size limits and plain errors. The decoding is fixed the way
the benchmark measured it (greedy, at most 1,024 new tokens), so the site gets the model that was scored.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request

# the benchmark's limit for the local model (ml/bench/gkod_bench/engines/local.py MAX_TOKENS)
MAX_TOKENS = 1024
MAX_REPLY_BYTES = 2_000_000


class ModelError(Exception):
    """The model server could not give an answer. status is the HTTP status the API answers with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


NOT_RUNNING = "Our model is not running on this machine. Start it with ml/scripts/serve-model.sh."
TOO_SLOW = "Our model took too long to answer. Try again."
BAD_REPLY = "Our model's server sent an answer the API could not read."


def body(system: str, user: str) -> dict:
    return {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.0,
        "max_tokens": MAX_TOKENS,
        "stream": False,
    }


def ask(url: str, system: str, user: str, timeout: float) -> dict:
    """One answer from the model server. Blocking: the API runs it in a thread."""
    request = urllib.request.Request(
        url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body(system, user)).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_REPLY_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise ModelError(502, f"Our model's server answered {error.code}.") from None
    except (TimeoutError, socket.timeout):
        raise ModelError(504, TOO_SLOW) from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, (TimeoutError, socket.timeout)):
            raise ModelError(504, TOO_SLOW) from None
        raise ModelError(503, NOT_RUNNING) from None
    except (ConnectionError, OSError):
        raise ModelError(503, NOT_RUNNING) from None
    if len(raw) > MAX_REPLY_BYTES:
        raise ModelError(502, BAD_REPLY)
    try:
        reply = json.loads(raw)
        choice = reply["choices"][0]
        text = choice["message"]["content"]
        if not isinstance(text, str):
            raise TypeError
    except (ValueError, KeyError, IndexError, TypeError):
        raise ModelError(502, BAD_REPLY) from None
    usage = reply.get("usage") if isinstance(reply.get("usage"), dict) else {}
    number = lambda v: v if isinstance(v, int) and not isinstance(v, bool) else None  # noqa: E731
    return {
        "text": text,
        "ms": round((time.monotonic() - start) * 1000, 1),
        "prompt_tokens": number(usage.get("prompt_tokens")),
        "generation_tokens": number(usage.get("completion_tokens")),
        "finish": choice.get("finish_reason") if isinstance(choice.get("finish_reason"), str) else None,
    }


def ready(url: str, timeout: float = 1.5) -> bool:
    """Whether the model server answers its model list. Blocking: the API runs it in a thread."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/v1/models", timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError, ValueError):
        return False
