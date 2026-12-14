"""The HTTP side: /health, /run (Server-Sent Events), /stop and the figurine jobs, for the GKod site only, on this Mac
only."""

import base64
import binascii
import json
import re
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__, pairing
from .claude import MODEL, ClaudeInfo
from .config import FIGURINE_BODY_BYTES, MAX_BODY_BYTES, MAX_IMAGE_BYTES, PAIRING_HEADER, Settings
from .figurine import JOB_SETTINGS, MEDIA_TYPES, VIEW_LABELS, FigurineRunner, NotConfigured, ViewsNotTaken, check_picture
from .jobs import Busy, JobRequest, Runner

OPEN_PATHS = {"/health"}
SESSION_ID = r"^[0-9a-fA-F-]{36}$"

ALLOW_HEADERS = "content-type, x-gkod-pairing"
ALLOW_METHODS = "GET, POST, OPTIONS"


def _plain(status: int, error: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": error, "message": message}, status_code=status, headers=headers)


class Guard:
    """Every request: the Host must be this Mac's address (no DNS rebinding), an Origin must be on the allow-list,
    preflights are answered (with Chrome's Private Network Access header), and every path but /health needs the
    pairing code."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.hosts = {f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        origin = headers.get("origin")
        if headers.get("host", "").lower() not in self.hosts:
            await _plain(403, "host", "The bridge only answers on 127.0.0.1.")(scope, receive, send)
            return
        if origin is not None and origin not in self.settings.origins:
            await _plain(403, "origin", "This page may not use the bridge.")(scope, receive, send)
            return
        cors = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"} if origin else {}

        if scope["method"] == "OPTIONS":
            preflight = {
                **cors,
                "Access-Control-Allow-Methods": ALLOW_METHODS,
                "Access-Control-Allow-Headers": ALLOW_HEADERS,
                "Access-Control-Max-Age": "600",
            }
            if headers.get("access-control-request-private-network") == "true":
                preflight["Access-Control-Allow-Private-Network"] = "true"
            await Response(status_code=204, headers=preflight)(scope, receive, send)
            return

        if scope["path"] not in OPEN_PATHS and not pairing.matches(headers.get(PAIRING_HEADER), self.settings.pairing_code):
            await _plain(401, "pairing", "The pairing code is missing or wrong.", cors)(scope, receive, send)
            return

        # the connection is closed after a 413, so the rest of a big body is not even taken in
        too_big = _plain(413, "too-big", "The request is too big.", {**cors, "Connection": "close"})
        # a figurine job may carry four pictures; everything else keeps the smaller cap
        limit = FIGURINE_BODY_BYTES if scope["path"] == "/figurine" else MAX_BODY_BYTES
        length = headers.get("content-length")
        if length and (not length.isdigit() or int(length) > limit):
            await too_big(scope, receive, send)
            return
        # The body is read here, counting bytes, so the cap also holds for a chunked body with no Content-Length.
        body = await _read_body(receive, limit)
        if body is None:
            await too_big(scope, receive, send)
            return
        if body is _GONE:
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start" and cors:
                raw = list(message.get("headers", []))
                raw += [(k.lower().encode(), v.encode()) for k, v in cors.items()]
                message = {**message, "headers": raw}
            await send(message)

        await self.app(scope, _replay(body, receive), send_with_cors)


_GONE = b"\0gone"


async def _read_body(receive: Receive, limit: int) -> bytes | None:
    """The whole request body, None once it passes limit, or _GONE when the page went away while sending."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return _GONE
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay(body: bytes, receive: Receive) -> Receive:
    """Gives the app the body already read, then the real messages (so a closed page is still noticed)."""
    given = False

    async def replay() -> Message:
        nonlocal given
        if not given:
            given = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


# The longest request or change the site sends (it checks this itself before sending, with the same number)
MAX_WORDS = 4000


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["create", "edit", "repair"]
    prompt: str | None = Field(None, max_length=MAX_WORDS)
    instruction: str | None = Field(None, max_length=MAX_WORDS)
    code: str | None = Field(None, max_length=60_000)
    error: str | None = Field(None, max_length=8000)
    # repair: what the code was written for. For a change the site sends "change the part: " and the change, so
    # this has room for a change of the longest length plus those words.
    request: str | None = Field(None, max_length=MAX_WORDS + 100)
    # base64 JPEG or PNG, or a data: URL of one
    image: str | None = Field(None, max_length=MAX_BODY_BYTES)
    session_id: str | None = Field(None, pattern=SESSION_ID)
    model: str | None = Field(None, max_length=80)


class ViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # left, back or right (checked in figurine_views, for a plain message)
    label: str = Field(..., max_length=40)
    # base64 JPEG or PNG, or a data: URL of one
    image: str = Field(..., max_length=MAX_BODY_BYTES)


class FigurineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # base64 JPEG or PNG, or a data: URL of one: the subject from the front
    image: str = Field(..., max_length=MAX_BODY_BYTES)
    format: Literal["stl", "glb"] = "stl"
    # optional: up to 3 real pictures of the same subject from its left, back or right
    views: list[ViewBody] | None = None
    # optional: which engine (FIGURINE_COMMAND is TRELLIS.2, FIGURINE_COMMAND_HUNYUAN the owner-only one), how the
    # figurine stands and whether its painted lines are carved; left out, the engine's own settings apply
    # left out: hunyuan when FIGURINE_COMMAND_HUNYUAN is set (the owner's demos), else trellis
    engine: Literal["trellis", "hunyuan"] | None = None
    mode: Literal["plinth", "flat", "parts"] | None = None
    ink: Literal["off", "engrave"] | None = None
    # mm, the plinth included; for a parts job it is chosen before making, since rescaling the plate would spoil the
    # pegs' clearances
    height: float | None = Field(None, ge=40, le=200)


NO_JOB = "There is no such figurine job. It may have been cleaned up: start a new one."


def decode_image(value: str) -> tuple[bytes, str]:
    """The picture's bytes and type. Raises ValueError with a plain message."""
    data = re.sub(r"^data:image/[a-z+]+;base64,", "", value.strip())
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The picture is not valid base64.") from None
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("The picture is over 4 MB.")
    if raw.startswith(b"\xff\xd8\xff"):
        return raw, "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return raw, "image/png"
    raise ValueError("The picture must be a JPEG or PNG.")


def figurine_views(views: list[ViewBody] | None) -> dict[str, tuple[bytes, str]]:
    """The extra views as {label: (bytes, type)}, each checked like the main picture. Raises ValueError with a plain
    message."""
    views = views or []
    if len(views) > len(VIEW_LABELS):
        raise ValueError(f"At most {len(VIEW_LABELS)} extra views: one each for {', '.join(VIEW_LABELS)}.")
    checked: dict[str, tuple[bytes, str]] = {}
    for view in views:
        if view.label not in VIEW_LABELS:
            raise ValueError(f"Unknown view {view.label!r}: use {', '.join(VIEW_LABELS)} (the main picture is the front).")
        if view.label in checked:
            raise ValueError(f"There are two {view.label} views: send one of each at most.")
        try:
            raw, media_type = decode_image(view.image)
            check_picture(raw, media_type)
        except ValueError as problem:
            message = str(problem)
            raise ValueError(f"The {view.label} view: {message[0].lower()}{message[1:]}") from None
        checked[view.label] = (raw, media_type)
    return checked


def to_job(body: RunBody) -> JobRequest:
    """Checks that each kind has what it needs. Raises ValueError with a plain message."""
    image = decode_image(body.image) if body.image else None
    if body.model and not MODEL.match(body.model):
        raise ValueError("Unknown model.")
    if body.kind == "create" and not (body.prompt or "").strip() and not image:
        raise ValueError("A new part needs words or a picture.")
    if body.kind == "edit" and not ((body.instruction or "").strip() and (body.code or "").strip()):
        raise ValueError("A change needs the instruction and the current code.")
    if body.kind == "repair" and not ((body.code or "").strip() and (body.error or "").strip()):
        raise ValueError("A repair needs the code and the error.")
    if image and body.kind != "create":
        raise ValueError("Only a new part can have a picture.")
    return JobRequest(
        kind=body.kind,
        prompt=body.prompt or "",
        instruction=body.instruction or "",
        code=body.code or "",
        error=body.error or "",
        request=body.request or "",
        image=image,
        session_id=body.session_id,
        model=body.model,
    )


def sse(item: dict[str, Any] | None) -> bytes:
    if item is None:
        return b": still working\n\n"
    return f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n".encode()


def create_app(settings: Settings) -> FastAPI:
    runner = Runner(settings)
    figurines = FigurineRunner(settings)
    info = ClaudeInfo(settings.claude_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        settings.work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        runner.sessions.clean()
        figurines.clean_folders()
        yield
        await runner.shutdown()
        await figurines.shutdown()

    app = FastAPI(title="GKod bridge", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runner = runner
    app.state.figurines = figurines

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(part) for part in first.get("loc", []) if part != "body")
        limit = (first.get("ctx") or {}).get("max_length")
        if first.get("type") == "string_too_long" and where and limit:
            return _plain(400, "too-long", f"The {where} is too long for Claude Code: at most {limit} characters.")
        return _plain(400, "bad-request", f"The request is not right{f' ({where})' if where else ''}.")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        tools_found = settings.mcp_python.is_file()
        return {
            "ok": True,
            "bridge": __version__,
            **(await info.get()),
            "tools_found": tools_found,
            "busy": runner.busy,
            "figurine_ready": figurines.ready(),
            "figurine_views": figurines.views_ready(),
            "figurine_busy": figurines.busy,
            "figurine_engines": figurines.engines(),
        }

    @app.post("/run", response_model=None)
    async def run(body: RunBody) -> StreamingResponse | JSONResponse:
        try:
            req = to_job(body)
        except ValueError as problem:
            status = 413 if "over 4 MB" in str(problem) else 400
            return _plain(status, "bad-request", str(problem))
        try:
            job = runner.start(req)
        except Busy:
            return _plain(409, "busy", "Claude Code is already working on another part. Wait for it, or stop it.")

        async def stream():
            async for item in job.events():
                yield sse(item)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/stop")
    async def stop() -> dict[str, bool]:
        return {"stopped": runner.stop()}

    @app.post("/figurine", response_model=None)
    async def figurine_start(body: FigurineBody) -> JSONResponse:
        try:
            raw, media_type = decode_image(body.image)
            check_picture(raw, media_type)
            views = figurine_views(body.views)
        except ValueError as problem:
            status = 413 if "over 4 MB" in str(problem) else 400
            return _plain(status, "bad-request", str(problem))
        try:
            given = (("mode", body.mode), ("ink", body.ink), ("height", f"{body.height:g}" if body.height else None))
            env = {JOB_SETTINGS[name]: value for name, value in given if value}
            job = figurines.start(raw, media_type, body.format, views, engine=body.engine or figurines.default_engine(), env=env)
        except Busy:
            return _plain(409, "busy", "The figurine engine is already working on another picture. Wait for it, or cancel it.")
        except NotConfigured as problem:
            return _plain(503, "not-configured", str(problem))
        except ViewsNotTaken:
            return _plain(
                503, "no-views", "The figurine engine on this Mac takes one picture only. Send the picture without views, or set {views} in FIGURINE_COMMAND (see docs/figurine-bridge.md)."
            )
        return JSONResponse(
            {"job_id": job.id, "state": job.state, "status_url": f"/figurine/{job.id}", "result_url": f"/figurine/{job.id}/result"},
            status_code=202,
        )

    @app.get("/figurine/{job_id}", response_model=None)
    async def figurine_status(job_id: str) -> dict[str, Any] | JSONResponse:
        job = figurines.get(job_id)
        if not job:
            return _plain(404, "no-job", NO_JOB)
        return job.status()

    @app.get("/figurine/{job_id}/result", response_model=None)
    async def figurine_result(job_id: str) -> FileResponse | JSONResponse:
        job = figurines.get(job_id)
        if not job:
            return _plain(404, "no-job", NO_JOB)
        if job.state != "done":
            return _plain(409, "not-ready", "The figurine is not done." if job.state == "running" else "This figurine job did not make a mesh.")
        path = job.result_path()
        if not path:
            return _plain(404, "no-job", NO_JOB)
        return FileResponse(
            path,
            media_type=MEDIA_TYPES[job.format],
            filename=f"figurine-{job.id[:8]}.{job.format}",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/figurine/{job_id}/result/{view}", response_model=None)
    async def figurine_view(job_id: str, view: str) -> FileResponse | JSONResponse:
        """A parts job's figure put together (assembled) or with its cuts opened (exploded)."""
        job = figurines.get(job_id)
        if not job:
            return _plain(404, "no-job", NO_JOB)
        if job.state != "done":
            return _plain(409, "not-ready", "The figurine is not done." if job.state == "running" else "This figurine job did not make a mesh.")
        path = job.view_path(view)
        if not path:
            return _plain(404, "no-view", "This figurine has no such view: only a parts job has the assembled and exploded views.")
        return FileResponse(path, media_type=MEDIA_TYPES["stl"], filename=f"figurine-{job.id[:8]}-{view}.stl", headers={"Cache-Control": "no-store"})

    @app.post("/figurine/{job_id}/cancel", response_model=None)
    async def figurine_cancel(job_id: str) -> dict[str, bool] | JSONResponse:
        job = figurines.get(job_id)
        if not job:
            return _plain(404, "no-job", NO_JOB)
        return {"cancelled": await figurines.cancel(job)}

    app.add_middleware(Guard, settings=settings)
    return app
