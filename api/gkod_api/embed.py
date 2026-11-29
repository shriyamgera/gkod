"""Embeddings of the parts' requests, for search by meaning (GET /search).

    python -m gkod_api.embed [--run NAME] [--batch 256]

Fills the `embedding` column of every part that has none (only one run's parts with --run), with the request text
embedded by BAAI/bge-small-en-v1.5 (384 numbers, unit length) through fastembed, which runs the model with ONNX
Runtime on the CPU. The model's name goes in `embedding_model`. A request and a search text are embedded the same
way (no instruction prefix), since both are short requests for a part. Running it again embeds only what is new.

The model files come from the Hugging Face Hub the first time and are kept in FASTEMBED_CACHE_PATH (the Docker image
has them built in, so the API needs no network for them).
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from collections.abc import Sequence

import psycopg

from .db import connect, where
from .settings import SettingsError, get_settings

MODEL = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384
DEFAULT_BATCH = 256
MAX_TEXT_CHARS = 2_000


class EmbedError(Exception):
    """The embedding model could not be loaded or run. The message is plain enough to show."""


class Embedder:
    """The model, loaded once on first use (a few seconds), shared by the threads that ask."""

    def __init__(self, model: str = MODEL, cache_dir: str | None = None):
        self.model_name = model
        self.cache_dir = cache_dir if cache_dir is not None else os.environ.get("FASTEMBED_CACHE_PATH") or None
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                try:
                    from fastembed import TextEmbedding

                    self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
                except Exception as error:  # the library raises many kinds: missing files, no network, bad cache
                    raise EmbedError(f"The search model {self.model_name} could not be loaded ({type(error).__name__}).") from None
            return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        model = self._load()
        out = [[float(x) for x in vector] for vector in model.embed([t[:MAX_TEXT_CHARS] for t in texts])]
        if any(len(v) != DIMENSIONS for v in out):
            raise EmbedError(f"The search model gave vectors that are not {DIMENSIONS} numbers long.")
        return out


def literal(vector: Sequence[float]) -> str:
    """A vector as pgvector's text form, for a %s::vector parameter."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def fill(conn: psycopg.Connection, embedder: Embedder, run: str | None = None, batch: int = DEFAULT_BATCH) -> int:
    """Embeds every part without an embedding (of one run, with run), in batches; returns how many it filled."""
    done = 0
    while True:
        rows = conn.execute(
            "SELECT id, request FROM parts WHERE embedding IS NULL" + (" AND run_id = %s" if run else "") + " ORDER BY id LIMIT %s",
            [*([run] if run else []), batch],
        ).fetchall()
        if not rows:
            return done
        vectors = embedder.embed([r[1] for r in rows])
        with conn.transaction():
            for (part_id, _), vector in zip(rows, vectors):
                conn.execute("UPDATE parts SET embedding = %s::vector, embedding_model = %s WHERE id = %s",
                             (literal(vector), embedder.model_name, part_id))
        done += len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gkod_api.embed", description=__doc__.split("\n")[0])
    parser.add_argument("--run", help="only this run's parts")
    parser.add_argument("--batch", type=int, default=DEFAULT_BATCH, help=f"parts per batch (default {DEFAULT_BATCH})")
    args = parser.parse_args(argv)
    if not 1 <= args.batch <= 5_000:
        parser.error("--batch must be between 1 and 5000")
    settings = None
    try:
        settings = get_settings()
        with connect(settings) as conn:
            filled = fill(conn, Embedder(), args.run, args.batch)
    except (SettingsError, EmbedError) as e:
        print(f"embed: {e}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as e:
        first = str(e).strip().splitlines()[0] if str(e).strip() else "no answer"
        print(f"embed: could not reach {where(settings.database_url) if settings else 'the database'}: {first}", file=sys.stderr)
        return 1
    except psycopg.errors.UndefinedColumn:
        print("embed: the database is missing the search columns. Run python -m gkod_api.migrate first.", file=sys.stderr)
        return 1
    print(f"Embedded {filled} parts with {MODEL}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
