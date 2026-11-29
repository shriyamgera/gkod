"""/make, our model behind the API, against a small stand-in model server on this machine (real HTTP)."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from gkod_api import model
from gkod_api.app import create_app
from gkod_api.settings import DEFAULT_ORIGINS, Settings, SettingsError, get_settings

# a database nobody answers on; /make never touches it
NO_DB = "postgresql://gkod:x@127.0.0.1:9/gkod?connect_timeout=1"
WORDS = {"system": "You write OpenSCAD code.", "user": "Make this part: a 20 mm cube"}
CODE = "```openscad\nsize = 20; // [10:1:40]\ncube(size);\n```"


class Stand_in(BaseHTTPRequestHandler):
    """Answers /v1/chat/completions the way mlx_lm.server does; behaviour set by the server's `mode`."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "default_model"}]}).encode()
        self.send_response(200 if self.path == "/v1/models" else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        server = self.server
        length = int(self.headers.get("Content-Length", 0))
        server.seen.append({"path": self.path, "body": json.loads(self.rfile.read(length))})
        if server.mode == "slow":
            time.sleep(server.delay)
        if server.mode == "error":
            self.send_response(500)
            self.end_headers()
            return
        reply = b"not json" if server.mode == "junk" else json.dumps({
            "model": "default_model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": CODE}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 412, "completion_tokens": 31, "total_tokens": 443},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


@pytest.fixture
def stand_in():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stand_in)
    server.mode, server.delay, server.seen = "ok", 0.0, []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def client(**settings) -> TestClient:
    return TestClient(create_app(Settings(database_url=NO_DB, **settings)), raise_server_exceptions=False)


def url_of(server) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_make_sends_the_words_greedy_and_returns_the_answer(stand_in):
    with client(model_url=url_of(stand_in), model_label="run1-insurance-s0000699") as c:
        r = c.post("/make", json=WORDS)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["text"] == CODE and got["model"] == "run1-insurance-s0000699"
    assert (got["prompt_tokens"], got["generation_tokens"], got["finish"]) == (412, 31, "stop") and got["ms"] >= 0
    sent = stand_in.seen[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["body"] == {
        "messages": [{"role": "system", "content": WORDS["system"]}, {"role": "user", "content": WORDS["user"]}],
        "temperature": 0.0, "max_tokens": 1024, "stream": False,
    }


def test_make_without_a_model_server_says_so():
    with client() as c:
        r = c.post("/make", json=WORDS)
    assert r.status_code == 503 and "GKOD_MODEL_URL" in r.json()["error"]
    with client(model_url=f"http://127.0.0.1:{free_port()}") as c:
        r = c.post("/make", json=WORDS)
    assert r.status_code == 503 and r.json()["error"] == model.NOT_RUNNING


@pytest.mark.parametrize("mode, status", [("error", 502), ("junk", 502)])
def test_a_bad_model_server_answer_is_a_plain_502(stand_in, mode, status):
    stand_in.mode = mode
    with client(model_url=url_of(stand_in)) as c:
        r = c.post("/make", json=WORDS)
    assert r.status_code == status and set(r.json()) == {"error"}


def test_a_slow_model_is_a_504(stand_in):
    stand_in.mode, stand_in.delay = "slow", 2.5
    s = Settings(database_url=NO_DB, model_url=url_of(stand_in), model_timeout=1.0)
    with TestClient(create_app(s), raise_server_exceptions=False) as c:
        r = c.post("/make", json=WORDS)
    assert r.status_code == 504 and r.json()["error"] == model.TOO_SLOW


def test_one_request_at_a_time(stand_in):
    stand_in.mode, stand_in.delay = "slow", 1.0
    results = {}
    with client(model_url=url_of(stand_in)) as c:
        first = threading.Thread(target=lambda: results.setdefault("first", c.post("/make", json=WORDS)))
        first.start()
        for _ in range(100):
            if stand_in.seen:
                break
            time.sleep(0.01)
        second = c.post("/make", json=WORDS)
        first.join()
    assert second.status_code == 429 and "busy" in second.json()["error"]
    assert results["first"].status_code == 200 and len(stand_in.seen) == 1


@pytest.mark.parametrize("words, where", [
    ({"user": "x"}, "system"),
    ({"system": "s", "user": ""}, "user"),
    ({"system": "s", "user": "u" * 32_001}, "user"),
    ({"system": "s", "user": "u", "temperature": 1}, "temperature"),
])
def test_missing_or_long_words_are_refused_before_the_model(stand_in, words, where):
    with client(model_url=url_of(stand_in)) as c:
        r = c.post("/make", json=words)
    assert r.status_code == 422 and r.json()["error"].startswith(f"{where}:")
    assert stand_in.seen == []


def test_the_live_site_may_call_from_a_browser_and_others_may_not(stand_in):
    site = "https://shriyamgera.github.io"
    with client(model_url=url_of(stand_in)) as c:
        pre = c.options("/make", headers={"Origin": site, "Access-Control-Request-Method": "POST",
                                          "Access-Control-Request-Private-Network": "true"})
        assert pre.status_code == 204
        assert pre.headers["access-control-allow-origin"] == site
        assert pre.headers["access-control-allow-private-network"] == "true"
        assert "POST" in pre.headers["access-control-allow-methods"]
        r = c.post("/make", json=WORDS, headers={"Origin": site})
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == site
        other = c.options("/make", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        assert other.status_code == 403 and "access-control-allow-origin" not in other.headers
        plain = c.get("/", headers={"Origin": "https://evil.example"})
        assert plain.status_code == 200 and "access-control-allow-origin" not in plain.headers
        big = c.post("/make", content=b"x" * 70_000, headers={"Origin": site, "Content-Type": "application/json"})
        assert big.status_code == 413 and big.headers["access-control-allow-origin"] == site


def test_model_settings_from_the_environment():
    s = get_settings({"DATABASE_URL": "x", "GKOD_MODEL_URL": "http://host.docker.internal:8090/", "GKOD_MODEL_LABEL": "run1-s699",
                      "GKOD_MODEL_TIMEOUT": "60", "GKOD_ALLOWED_ORIGINS": "https://a.example, http://localhost:3000/"})
    assert (s.model_url, s.model_label, s.model_timeout) == ("http://host.docker.internal:8090", "run1-s699", 60.0)
    assert s.allowed_origins == ("https://a.example", "http://localhost:3000")
    d = get_settings({"DATABASE_URL": "x"})
    assert (d.model_url, d.model_label, d.allowed_origins) == ("", "gkod", DEFAULT_ORIGINS)
    assert get_settings({"DATABASE_URL": "x", "GKOD_ALLOWED_ORIGINS": ""}).allowed_origins == ()
    for env in ({"GKOD_MODEL_URL": "ftp://x"}, {"GKOD_MODEL_LABEL": "has space"}, {"GKOD_ALLOWED_ORIGINS": "https://a/path"}):
        with pytest.raises(SettingsError):
            get_settings({"DATABASE_URL": "x", **env})


def test_make_status_says_whether_the_model_can_answer(stand_in):
    with client(model_url=url_of(stand_in), model_label="run1-s699") as c:
        assert c.get("/make").json() == {"model": "run1-s699", "on": True, "ready": True, "busy": False}
    with client(model_url=f"http://127.0.0.1:{free_port()}") as c:
        assert c.get("/make").json() == {"model": "gkod", "on": True, "ready": False, "busy": False}
    with client() as c:
        assert c.get("/make").json() == {"model": "gkod", "on": False, "ready": False, "busy": False}
