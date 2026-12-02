"""Typed edits: the classic model is asked first, and the language model answers whenever it has nothing."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gkod_api import edits
from gkod_api.app import create_app
from gkod_api.settings import Settings, SettingsError, get_settings

NO_DB = "postgresql://gkod:x@127.0.0.1:9/gkod?connect_timeout=1"
PROMPTS = Path(__file__).resolve().parents[2] / "app" / "src" / "engine" / "prompts.ts"
PART = "// Plate\n\nwidth = 48; // [30:1:70]\ncube([width, 20, 4]);"
EDIT = "\n\n".join([
    "Here is the current OpenSCAD code for the part:", f"```openscad\n{PART}\n```", "Change it like this: make it 10 mm wider",
    "Change only what is asked. Keep every other size, its name, its value and its comment line the same.", "Answer with the whole updated code in one code block.",
])
NEW = "```openscad\n// Plate\n\nwidth = 58; // [30:1:70]\ncube([width, 20, 4]);\n```\n"
LLM = "```openscad\ncube(1);\n```"


class Both(BaseHTTPRequestHandler):
    """The classic model's /edit and the language model's /v1/chat/completions, one stand-in each."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.path, body))
        if self.path == "/edit":
            raw = self.server.edit_reply
        else:
            raw = json.dumps({"choices": [{"message": {"content": LLM}, "finish_reason": "stop"}], "usage": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def both():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Both)
    server.seen, server.edit_reply = [], json.dumps({"ok": True, "text": NEW, "model": "classic-ml4", "ms": 420.0}).encode()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield server
    server.shutdown()


def make(server, user, edits_url=None):
    app = create_app(Settings(database_url=NO_DB, model_url=server.url, model_label="run1", edits_url=server.url if edits_url is None else edits_url))
    with TestClient(app) as c:
        return c.post("/make", json={"system": "You write OpenSCAD code.", "user": user})


def test_an_edit_it_is_sure_of_is_the_classic_models(both):
    r = make(both, EDIT)
    assert r.status_code == 200 and r.json()["text"] == NEW and r.json()["model"] == "classic-ml4" and r.json()["ms"] == 420.0
    assert both.seen == [("/edit", {"instruction": "make it 10 mm wider", "code": PART})]


@pytest.mark.parametrize("reply", [b'{"ok": false, "reason": "it is not sure what is asked"}', b"not json", b'{"ok": true}', b"[]"])
def test_anything_else_is_the_language_models(both, reply):
    both.edit_reply = reply
    r = make(both, EDIT)
    assert r.status_code == 200 and r.json()["text"] == LLM and r.json()["model"] == "run1"
    assert [path for path, _ in both.seen] == ["/edit", "/v1/chat/completions"]


def test_a_new_part_and_a_server_that_is_off_never_touch_it(both):
    assert make(both, "Make this part: a 20 mm cube").json()["model"] == "run1"
    assert make(both, EDIT, edits_url="").json()["model"] == "run1"
    assert make(both, EDIT, edits_url="http://127.0.0.1:9").json()["model"] == "run1"
    assert all(path != "/edit" for path, _ in both.seen)


def test_the_edit_words_are_the_sites():
    # the fixed sentences the parser leans on, read from the site's own prompt code
    text = PROMPTS.read_text()
    for words in ("'Here is the current OpenSCAD code for the part:'", "`Change it like this: ${instruction.trim()}`", "'Change only what is asked. "):
        assert words in text
    assert edits.parse(EDIT) == ("make it 10 mm wider", PART)
    assert edits.parse("Make this part: a cube") is None


def test_the_setting_is_an_address():
    env = {"DATABASE_URL": NO_DB}
    assert get_settings(env).edits_url == "" and get_settings({**env, "GKOD_EDITS_URL": "http://127.0.0.1:8091/"}).edits_url == "http://127.0.0.1:8091"
    with pytest.raises(SettingsError, match="GKOD_EDITS_URL"):
        get_settings({**env, "GKOD_EDITS_URL": "8091"})
