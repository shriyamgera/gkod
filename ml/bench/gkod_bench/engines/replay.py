"""Saved answers, scored like any engine's: the classic-ML model and the LLM + ML hybrids write their answers to a file
first (they run in their own scripts), and this engine plays them back, so every row gets the same prompts, compile,
checks and scores as the models'.

The file is JSON lines. The first line is a header, {"header": {...}}, kept in the row's settings with the file's
sha256. Every other line is {"key", "text", "seconds", "meta"}, where key is turns_key() of the prompt the benchmark
builds for that request, so an answer can only be played back for the very prompt it was made for."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from gkod_bench.engines.base import Answer
from gkod_bench.prompts import Messages


def turns_key(messages: Messages) -> str:
    """The sha256 of the prompt's system text and turns, in order."""
    return hashlib.sha256(json.dumps([messages.system, messages.turns], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class ReplayEngine:
    kind = "replay"
    with_tools = False

    def __init__(self, path: Path):
        self.path = Path(path)
        raw = self.path.read_bytes()
        self.sha256 = hashlib.sha256(raw).hexdigest()
        lines = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
        if not lines or "header" not in lines[0]:
            raise ValueError(f"{self.path.name} does not start with a header line.")
        self.header = lines[0]["header"]
        self.answers: dict[str, dict] = {}
        for line in lines[1:]:
            key = line.get("key")
            if not isinstance(key, str) or key in self.answers:
                raise ValueError(f"{self.path.name} has a missing or repeated key.")
            self.answers[key] = line

    def settings(self) -> dict:
        return {"engine": "replay", "answers_file": self.path.name, "answers_sha256": self.sha256, "answers": len(self.answers), "source": self.header}

    def answer(self, messages: Messages) -> Answer:
        line = self.answers.get(turns_key(messages))
        if line is None:
            # a prompt the file has no answer for is not done, so the row says so instead of counting it wrong
            return Answer(None, 0.0, error="the answers file has no answer for this prompt")
        return Answer(line.get("text") or "", float(line.get("seconds") or 0.0), error=line.get("error"), meta=line.get("meta") or {})

    def close(self) -> None:
        self.answers = {}
