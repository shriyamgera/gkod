"""Typed edits by the classic model, before the language model is asked.

The site sends every request as words (app/src/engine/prompts.ts). An edit's words have a fixed form: the part's code and
"Change it like this: ...". Those are asked of the classic model's server first (ml/tree/serve.py, optional): it answers
only a change it is sure of, checked to compile and print, in well under a second or two. Whatever else it says, or if it
is not running, the language model answers as it always did: nothing here can make a request fail."""

from __future__ import annotations

import json
import re
import urllib.request

EDIT = re.compile(
    r"\AHere is the current OpenSCAD code for the part:\n\n```openscad\n(?P<code>.*?)\n?```\n\n"
    r"Change it like this: (?P<instruction>.*?)\n\nChange only what is asked\. .*\Z",
    re.DOTALL,
)
MAX_REPLY_BYTES = 200_000
TIMEOUT = 10.0


def parse(user: str) -> tuple[str, str] | None:
    """The instruction and the code of an edit request, or None for any other request."""
    m = EDIT.match(user)
    return (m["instruction"], m["code"]) if m else None


def ask(url: str, instruction: str, code: str, timeout: float = TIMEOUT) -> dict | None:
    """The classic model's answer, or None when it has none. Blocking: the API runs it in a thread."""
    try:
        request = urllib.request.Request(
            url.rstrip("/") + "/edit", data=json.dumps({"instruction": instruction, "code": code}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_REPLY_BYTES + 1)
        reply = json.loads(raw) if len(raw) <= MAX_REPLY_BYTES else {}
        if reply.get("ok") is not True or not isinstance(reply.get("text"), str) or not isinstance(reply.get("model"), str):
            return None
        return {"text": reply["text"], "model": reply["model"], "ms": float(reply.get("ms") or 0.0), "finish": "stop"}
    except Exception:  # noqa: BLE001  the language model is there for every case this is not
        return None
