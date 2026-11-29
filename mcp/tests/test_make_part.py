"""make_part against a small stand-in GKod API on this machine (real HTTP; the compile, checks and picture are real)."""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from gkod_mcp import server
from gkod_mcp.node import GkodError, site_words

GOOD = "```openscad\n// Block width (mm)\nwidth = 30; // [10:1:60]\ncube([width, 20, 10]);\n```"


class StandIn(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.seen.append((self.path, None))
        status, body = self.server.search
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.server.seen.append((self.path, json.loads(self.rfile.read(length))))
        status, body = self.server.reply
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def api(monkeypatch):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    httpd.seen, httpd.reply = [], (200, {"text": GOOD, "model": "run1-insurance-s0000699", "ms": 2300.0})
    httpd.search = (200, {"query": "a hook", "model": "BAAI/bge-small-en-v1.5", "items": [
        {"id": 7, "family": "hook", "request": "A wall hook, 30 mm wide", "similarity": 0.81, "code": "cube(1);\n", "split": "train"}]})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(server, "API_URL", f"http://127.0.0.1:{httpd.server_address[1]}")
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def test_site_words_come_from_the_site_code():
    words = site_words("a 30 mm block")
    assert words["user"] == "Make this part: a 30 mm block"
    assert words["system"].startswith("You write OpenSCAD code for parts")


def test_make_part_asks_our_model_with_the_site_words_and_checks_the_answer(api, out_folder):
    image, text = server.make_part("a 30 mm block")
    assert image.data.startswith(b"\x89PNG\r\n\x1a\n")
    assert text.startswith("run1-insurance-s0000699 answered in 2.3 s.")
    assert "ready to print on the Anycubic Kobra 2 Neo" in text and "- width = 30 (Block width (mm); 10 to 60)" in text
    path, sent = api.seen[0]
    assert path == "/make" and sent == site_words("a 30 mm block")
    assert list(out_folder.glob("made-*-iso.png"))


def test_make_part_reports_an_answer_without_code_or_that_does_not_compile(api, out_folder):
    api.reply = (200, {"text": "I can't do that.", "model": "m", "ms": 10.0})
    assert server.make_part("a block") == ["m answered in 0.0 s. Its answer had no OpenSCAD code:\nI can't do that."]
    api.reply = (200, {"text": "```openscad\ncube([10, 10, size]);\n```", "model": "m", "ms": 10.0})
    (text,) = server.make_part("a block")
    assert "Its code did not compile" in text and "cube([10, 10, size]);" in text


def test_make_part_says_when_the_api_or_the_model_is_not_there(api, monkeypatch):
    api.reply = (503, {"error": "Our model is not running on this machine."})
    with pytest.raises(GkodError, match="answered 503: Our model is not running"):
        server.make_part("a block")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(server, "API_URL", f"http://127.0.0.1:{port}")
    with pytest.raises(GkodError, match="not answering"):
        server.make_part("a block")
    with pytest.raises(GkodError, match="1 to 2000 characters"):
        server.make_part("   ")


def test_search_parts_asks_the_api_and_keeps_what_a_client_needs(api):
    found = server.search_parts("a hook for my towel", k=2, family="hook")
    assert found == {"query": "a hook", "model": "BAAI/bge-small-en-v1.5",
                     "parts": [{"id": 7, "family": "hook", "request": "A wall hook, 30 mm wide", "similarity": 0.81, "code": "cube(1);\n"}]}
    path, _ = api.seen[-1]
    assert path.startswith("/search?") and "k=2" in path and "family=hook" in path and "code=true" in path
    assert "code" not in server.search_parts("a hook", with_code=False)["parts"][0]
    api.search = (503, {"error": "The search model could not be loaded."})
    with pytest.raises(GkodError, match="answered 503"):
        server.search_parts("a hook")
    with pytest.raises(GkodError, match="k is 1 to 20"):
        server.search_parts("a hook", k=0)
