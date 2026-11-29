"""Search by meaning: the embed and split commands and GET /search. The database tests need DATABASE_URL (see
conftest.py); a stand-in embedder gives fixed vectors, so the tests do not download the model."""

import math

import psycopg
import pytest
from fastapi.testclient import TestClient

from gkod_api import embed as embed_mod
from gkod_api.app import create_app
from gkod_api.embed import DIMENSIONS, EmbedError, Embedder, fill, literal
from gkod_api.settings import Settings
from gkod_api.split import mark

NO_DB = "postgresql://gkod:x@127.0.0.1:9/gkod?connect_timeout=1"
COMMIT = "c7c41862887873fb5007a2affeb9cde086042753"


def unit(*weights: float) -> list[float]:
    """A 384-number unit vector with the given first numbers."""
    v = list(weights) + [0.0] * (DIMENSIONS - len(weights))
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


# each request is placed on its own direction; similar words share most of one
PLACES = {
    "a wall hook for a towel": unit(1, 0.1),
    "a hook to hang things on the wall": unit(1, 0.3),
    "a battery holder for AAA cells": unit(0, 1),
    "a tray for screws": unit(0, 0, 1),
    "hang my towel": unit(1, 0.12),
}


class Places:
    model_name = "stand-in"

    def __init__(self):
        self.asked = []

    def embed(self, texts):
        self.asked.append(list(texts))
        return [PLACES[t] for t in texts]


class Broken:
    model_name = "broken"

    def embed(self, texts):
        raise EmbedError("The search model BAAI/bge-small-en-v1.5 could not be loaded (OSError).")


def test_literal_is_pgvector_text():
    assert literal([0.5, -1, 2.25]) == "[0.5,-1.0,2.25]"


def test_the_embedder_reports_a_model_that_cannot_load(monkeypatch, tmp_path):
    import fastembed

    def fail(*args, **kwargs):
        raise OSError("no files")

    monkeypatch.setattr(fastembed, "TextEmbedding", fail)
    with pytest.raises(EmbedError, match="could not be loaded"):
        Embedder(cache_dir=str(tmp_path)).embed(["x"])


def test_search_says_so_when_the_model_is_missing_and_checks_its_words():
    with TestClient(create_app(Settings(database_url=NO_DB)), raise_server_exceptions=False) as c:
        c.app.state.embedder = Broken()
        r = c.get("/search", params={"q": "a hook"})
        assert r.status_code == 503 and "could not be loaded" in r.json()["error"]
        assert c.get("/search").status_code == 422
        assert c.get("/search", params={"q": "x", "k": 21}).status_code == 422
        assert c.get("/search", params={"q": " "}).json() == {"error": "q: give some words to search for."}


def add_run(conn, run="v1-train"):
    conn.execute("INSERT INTO runs (run_id, source_file, file_sha256) VALUES (%s, 'x.jsonl', %s)", (run, "a" * 64))


def add_part(conn, index, request, split_field, family="hook", run="v1-train"):
    conn.execute(
        "INSERT INTO parts (run_id, generator_name, generator_version, generator_commit, seed, part_index, family, request, code, extra)"
        " VALUES (%s, 'gkod-datagen', '0.1.0', %s, 1, %s, %s, %s, %s, %s)",
        (run, COMMIT, index, family, request, f"cube({index + 1});\n", psycopg.types.json.Jsonb({"split": split_field})),
    )


@pytest.fixture
def library(migrated_url):
    with psycopg.connect(migrated_url, autocommit=True) as conn:
        add_run(conn)
        add_part(conn, 0, "a wall hook for a towel", "train")
        add_part(conn, 1, "a hook to hang things on the wall", "train")
        add_part(conn, 2, "a battery holder for AAA cells", "train", family="battery_holder")
        # a dev part with a request just as close: it must never come back
        add_part(conn, 3, "hang my towel", "dev")
        add_part(conn, 4, "a tray for screws", None, family="tray")
        assert mark(conn, "v1-train") == {"train": 3, "valid": 1}
        assert fill(conn, Places(), batch=2) == 5
        assert fill(conn, Places()) == 0
    return migrated_url


def test_split_refuses_unknown_names(migrated_url):
    with psycopg.connect(migrated_url, autocommit=True) as conn:
        add_run(conn)
        add_part(conn, 0, "a wall hook for a towel", "holdout")
        with pytest.raises(ValueError, match="unknown split: holdout"):
            mark(conn, "v1-train")


def test_fill_records_the_model_and_the_column_rule_holds(library):
    with psycopg.connect(library) as conn:
        rows = conn.execute("SELECT embedding_model, vector_dims(embedding) FROM parts ORDER BY id").fetchall()
        assert rows == [("stand-in", DIMENSIONS)] * 5
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE parts SET embedding_model = NULL WHERE part_index = 0")


def test_search_returns_train_parts_closest_first(library):
    with TestClient(create_app(Settings(database_url=library)), raise_server_exceptions=False) as c:
        c.app.state.embedder = Places()
        r = c.get("/search", params={"q": "hang my towel", "k": 5})
        assert r.status_code == 200, r.text
        got = r.json()
        assert got["query"] == "hang my towel" and got["model"] == embed_mod.MODEL
        requests = [i["request"] for i in got["items"]]
        assert requests == ["a wall hook for a towel", "a hook to hang things on the wall", "a battery holder for AAA cells"]
        assert all(i["split"] == "train" for i in got["items"]) and got["items"][0]["similarity"] > 0.99
        assert got["items"][0]["code"] is None
        one = c.get("/search", params={"q": "hang my towel", "k": 1, "family": "battery_holder", "code": "true"}).json()
        assert [i["request"] for i in one["items"]] == ["a battery holder for AAA cells"] and one["items"][0]["code"] == "cube(3);\n"
