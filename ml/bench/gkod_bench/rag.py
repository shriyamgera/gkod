"""Examples found by search (RAG). For each create prompt, the k train parts whose requests are closest in meaning,
from the GKod API's /search (BAAI/bge-small-en-v1.5 embeddings in PostgreSQL with pgvector, train split only), go
before the request as earlier turns, in place of the 3 fixed create examples. Edits keep the 3 fixed edit examples,
so a RAG row differs from the 3-shot row only in its create examples.

The API must be running with the train split loaded, marked and embedded (api/README.md). What was found for each
prompt (the part, its run and index, the similarity) is saved in its record; the row's settings keep k, the API, the
embedding model and the runs searched.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from gkod_bench.data import Item

API_URL = "http://127.0.0.1:8000"


class RagError(RuntimeError):
    pass


def search(api_url: str, text: str, k: int) -> dict:
    query = urllib.parse.urlencode({"q": text, "k": k, "code": "true"})
    try:
        with urllib.request.urlopen(f"{api_url.rstrip('/')}/search?{query}", timeout=60) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise RagError(f"The GKod API answered {error.code} to a search.") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        raise RagError(f"The GKod API is not answering at {api_url}; a RAG row needs it (api/README.md).") from None


def retrieve(items: list[Item], k: int, api_url: str = API_URL, fetch: Callable[[str, str, int], dict] = search) -> tuple[dict, dict, dict]:
    """For every create item: its k examples (rows with id, request and code, as the few-shot builder takes them), the
    note saved in its record, and the settings of the search. Anything that is not a train part stops the row."""
    rows, notes, models, runs = {}, {}, set(), set()
    for item in items:
        if item.task != "create":
            continue
        found = fetch(api_url, item.row["request"], k)
        hits = found.get("items") or []
        if len(hits) != k:
            raise RagError(f"The search gave {len(hits)} parts for {item.id}, not {k}.")
        for hit in hits:
            if hit.get("split") != "train" or not hit.get("code"):
                raise RagError(f"The search gave a part that is not a train part with code ({hit.get('id')}).")
        models.add(found.get("model"))
        runs.update(hit["run_id"] for hit in hits)
        rows[item.id] = [{"id": f"{hit['run_id']}#{hit['part_index']}", "request": hit["request"], "code": hit["code"]} for hit in hits]
        notes[item.id] = [{"part": f"{hit['run_id']}#{hit['part_index']}", "family": hit.get("family"), "similarity": hit["similarity"]} for hit in hits]
    if len(models) > 1:
        raise RagError(f"The search used more than one embedding model: {sorted(models)}.")
    return rows, notes, {"k": k, "api": api_url, "model": next(iter(models), None), "runs": sorted(runs)}
