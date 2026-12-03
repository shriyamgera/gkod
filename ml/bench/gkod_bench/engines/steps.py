"""Step-by-step creates (runs 5a and 5b): an engine that answers a create in several turns, as its model was trained to. Every
turn's answer goes back word for word as the model's own earlier turn, then the next step's words are asked. The last
answer is the one that is scored; the earlier ones are kept in the record (`engine_meta.steps`). Edits have one turn,
and are answered as ever. No step is tried again and nothing is picked: one answer per prompt, like every row."""

from __future__ import annotations

from dataclasses import replace

from gkod_bench.engines.base import Answer, Engine
from gkod_bench.prompts import Messages

STEP_PLANS = ("sketch", "body")


class StepsEngine:
    with_tools = False

    def __init__(self, inner: Engine, steps: str):
        if steps not in STEP_PLANS:
            raise ValueError(f"There is no step plan called {steps}; there is {', '.join(STEP_PLANS)}.")
        if getattr(inner, "batch_size", 1) > 1:
            raise ValueError("A step-by-step row answers one prompt at a time.")
        self.inner = inner
        self.kind = inner.kind
        # the runner words the creates for this plan
        self.steps = steps

    def settings(self) -> dict:
        return {**self.inner.settings(), "steps": self.steps}

    def answer(self, messages: Messages) -> Answer:
        turns, later, earlier, seconds = list(messages.turns), list(messages.next), [], 0.0
        while True:
            got = self.inner.answer(replace(messages, turns=turns, next=()))
            seconds += got.seconds
            # no answer, or a prompt turned down, ends the part there
            if got.text is None or got.error or not later:
                meta = {**got.meta, "steps": earlier} if earlier else got.meta
                return Answer(got.text, seconds, error=got.error, meta=meta)
            earlier.append({"text": got.text, "seconds": round(got.seconds, 3), "meta": got.meta})
            turns = [*turns, {"role": "assistant", "content": got.text}, {"role": "user", "content": later.pop(0)}]

    def close(self) -> None:
        self.inner.close()
