"""The classic model's server for the API's /make: typed edits on this machine, no language model.

  python -m tree.serve --model ../data/ml/ml4 [--port 8091]

POST /edit {"instruction", "code"} answers {"ok": true, "text": a code block, "model", "op", "ms"} when the sentence is in
scope (scope.py) and the edited part compiles and passes the print checks, else {"ok": false, "reason"}; the API then asks
the language model. It listens on 127.0.0.1 only, takes JSON only and sends no CORS header, so no web page can use it."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import joblib

from tree.cli import edit_answers, sha256_file, site_checks
from tree.scope import MIN_SCORE, known_words, out_of_scope

MAX_BODY = 64_000
HOSTS = {"127.0.0.1", "localhost", "host.docker.internal"}


class Editor:
    """One loaded model, answering one edit at a time."""

    def __init__(self, model, label: str, gkod=None):
        self.model, self.label, self.gkod = model, label, gkod
        self.words = known_words(model.edits)
        self.lock = threading.Lock()

    def edit(self, instruction: str, code: str) -> dict:
        if reason := out_of_scope(instruction, code, self.words):
            return {"ok": False, "reason": reason}
        started = time.perf_counter()
        with self.lock:
            item = SimpleNamespace(id="x", task="edit", row={"a": {"code": code}, "instruction": instruction})
            made = edit_answers(self.model, [item])["x"]
            if not made["ok"]:
                return {"ok": False, "reason": made["reason"]}
            if made["score"] is None or made["score"] <= MIN_SCORE:
                return {"ok": False, "reason": "it is not sure what is asked"}
            line = {"id": "x", "text": f"```openscad\n{made['code']}```\n", "meta": {}}
            site_checks([line], workers=1, gkod=self.gkod)
        if not (line["meta"]["site"]["compiles"] and line["meta"]["site"]["checks_pass"]):
            return {"ok": False, "reason": "the edited part does not compile or fails a print check"}
        return {"ok": True, "text": line["text"], "model": self.label, "op": made["op"], "ms": round((time.perf_counter() - started) * 1000, 1)}


class Handler(BaseHTTPRequestHandler):
    server_version = "gkod-edits"

    def log_message(self, *args) -> None:
        pass

    def reply(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def refused(self) -> bool:
        # a web page that points its own name at this machine (DNS rebinding) sends that name as the host
        if (self.headers.get("Host") or "").rsplit(":", 1)[0] not in HOSTS:
            self.reply(403, {"ok": False, "reason": "this server answers this machine only"})
            return True
        return False

    def do_GET(self) -> None:
        if not self.refused():
            self.reply(200, {"ok": True, "model": self.server.editor.label}) if self.path == "/health" else self.reply(404, {"ok": False, "reason": "try /health or /edit"})

    def do_POST(self) -> None:
        if self.refused():
            return
        if self.path != "/edit":
            return self.reply(404, {"ok": False, "reason": "try /health or /edit"})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self.reply(415, {"ok": False, "reason": "send JSON"})
        length = self.headers.get("Content-Length") or ""
        if not length.isdigit() or int(length) > MAX_BODY:
            return self.reply(413, {"ok": False, "reason": "the request is too long"})
        try:
            body = json.loads(self.rfile.read(int(length)))
            instruction, code = body["instruction"], body["code"]
            if not isinstance(instruction, str) or not isinstance(code, str):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return self.reply(422, {"ok": False, "reason": "send {\"instruction\": text, \"code\": text}"})
        try:
            self.reply(200, self.server.editor.edit(instruction, code))
        except Exception as error:  # noqa: BLE001  one bad edit must not stop the server; the API asks the language model
            print(f"edit failed: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
            self.reply(200, {"ok": False, "reason": "the classic model could not make this edit"})


def make_server(editor: Editor, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.editor = editor
    return server


def main(argv: list[str] | None = None) -> int:
    from gkod_bench.gkod import Gkod

    p = argparse.ArgumentParser(prog="tree.serve")
    p.add_argument("--model", default="../data/ml/ml4")
    p.add_argument("--port", type=int, default=8091)
    args = p.parse_args(argv)
    folder = Path(args.model)
    meta = json.loads((folder / "meta.json").read_text())
    if sha256_file(folder / "model.joblib") != meta["model_sha256"]:
        raise SystemExit("model.joblib is not the file its meta.json describes")
    with Gkod(workers=1) as gkod:
        server = make_server(Editor(joblib.load(folder / "model.joblib"), f"classic-{meta['model']}", gkod), args.port)
        print(f"classic model {meta['model']} (sha256 {meta['model_sha256'][:12]}) on http://127.0.0.1:{args.port}/edit", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
