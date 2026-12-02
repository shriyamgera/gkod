"""Which typed edits the classic model answers on the site, and its small server's manners."""

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_edits import made  # noqa: E402
from test_tree import plate  # noqa: E402
from tree.edits import EditModel  # noqa: E402
from tree.scope import known_words, out_of_scope  # noqa: E402
from tree.serve import make_server  # noqa: E402

CODE = plate(1, 80, 50, 4, holes=2)["code"]


def test_only_a_sentence_that_asks_for_one_known_thing_is_in_scope():
    words = known_words(EditModel().fit(made()))
    assert {"wider", "holes", "narrower"} <= words and not any(" " in w for w in words)
    assert out_of_scope("make it 10 mm wider", CODE, words) is None
    for text, why in (("make it 10 mm wider and add another hole", "more than one thing"), ("don't make it wider", "leave alone"),
                      ("make it 80 mm wide. add a slot", "more than one sentence"), ("make it cooler", "'cooler'"), ("", "no words")):
        assert why in out_of_scope(text, CODE, words)


class FakeEditor:
    label = "classic-test"

    def edit(self, instruction, code):
        if instruction == "break":
            raise RuntimeError("boom")
        return {"ok": True, "text": code, "model": self.label, "ms": 1.0}


@pytest.fixture
def url():
    server = make_server(FakeEditor(), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def post(url, body, **headers):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    request = urllib.request.Request(url + "/edit", data=raw, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), dict(e.headers)


def test_the_server_takes_json_from_this_machine_only_and_survives_a_bad_edit(url):
    status, reply, headers = post(url, {"instruction": "make it wider", "code": "cube(1);"})
    assert status == 200 and reply["ok"] and not any(h.lower().startswith("access-control") for h in headers)
    assert post(url, {"instruction": "break", "code": "x"})[1] == {"ok": False, "reason": "the classic model could not make this edit"}
    assert post(url, b"not json")[0] == 422 and post(url, {"instruction": 3, "code": "x"})[0] == 422
    assert post(url, {"instruction": "a", "code": "x"}, **{"Content-Type": "text/plain"})[0] == 415
    assert post(url, {"instruction": "a", "code": "x"}, Host="evil.example")[0] == 403
    assert post(url, {"instruction": "a", "code": "x" * 70_000})[0] == 413
