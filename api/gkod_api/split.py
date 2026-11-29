"""Fills the split column of a loaded run from each row's own split field.

    python -m gkod_api.split --run NAME

The frozen sets' rows carry their split ("train", "dev" or "test"); the loader keeps it in `extra`. This copies it
to the `split` column, with "dev" stored as "valid" (the names mlx-lm uses). Rows without a split field stay empty.
GET /search returns train parts only, so loading and marking only the train split keeps dev and test out of every
search and every RAG prompt.
"""

from __future__ import annotations

import argparse
import sys

import psycopg

from .db import connect, where
from .settings import SettingsError, get_settings

NAMES = {"train": "train", "dev": "valid", "valid": "valid", "test": "test"}


def mark(conn: psycopg.Connection, run: str) -> dict[str, int]:
    """Copies each row's split field to the column for one run; returns counts by split. Refuses unknown names."""
    found = conn.execute("SELECT extra->>'split' AS s, count(*) AS n FROM parts WHERE run_id = %s GROUP BY 1", (run,)).fetchall()
    unknown = [s for s, _ in found if s is not None and s not in NAMES]
    if unknown:
        raise ValueError(f"run {run} has rows with an unknown split: {', '.join(sorted(unknown))}")
    counts = {}
    with conn.transaction():
        for given, column in NAMES.items():
            n = conn.execute("UPDATE parts SET split = %s WHERE run_id = %s AND extra->>'split' = %s", (column, run, given)).rowcount
            if n:
                counts[column] = counts.get(column, 0) + n
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gkod_api.split", description=__doc__.split("\n")[0])
    parser.add_argument("--run", required=True, help="the run whose rows carry a split field")
    args = parser.parse_args(argv)
    settings = None
    try:
        settings = get_settings()
        with connect(settings) as conn:
            counts = mark(conn, args.run)
    except (SettingsError, ValueError) as e:
        print(f"split: {e}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as e:
        first = str(e).strip().splitlines()[0] if str(e).strip() else "no answer"
        print(f"split: could not reach {where(settings.database_url) if settings else 'the database'}: {first}", file=sys.stderr)
        return 1
    print(f"Run {args.run}: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no rows with a split field"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
