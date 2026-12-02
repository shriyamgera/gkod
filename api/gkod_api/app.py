"""The HTTP API in front of the parts library and our model.

    uvicorn gkod_api.app:app --host 127.0.0.1 --port 8000

Health, the parts with filters, one part, counts, and /make: our fine-tuned model writes a part (gkod_api/model.py).
Every answer is JSON, and every error is {"error": "<plain words>"}. Web pages on the allowed origins may call it from
a browser (CORS, with the private-network answer Chrome asks for when a public page calls this machine).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal, TypeVar

import psycopg
from fastapi import FastAPI, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from . import edits as edit_server
from . import model as model_server
from .db import make_pool
from .embed import MODEL as EMBED_MODEL
from .embed import EmbedError, Embedder, literal
from .load import RUN_NAME
from .migrate import latest_version
from .models import (
    Generator,
    Health,
    LabelCounts,
    MakeAnswer,
    MakeRequest,
    MakeStatus,
    Part,
    PartList,
    PartSummary,
    Problem,
    RunStats,
    SearchHit,
    SearchResult,
    Stats,
)
from .settings import Settings, get_settings

log = logging.getLogger("uvicorn.error")
T = TypeVar("T")

MAX_BODY_BYTES = 64 * 1024
MAX_QUERY_BYTES = 2048
MAX_LIMIT = 200
# /health answers within this many seconds even when the database is down or has stopped answering, so
# healthchecks do not time out.
HEALTH_TIMEOUT_S = 2.0
# How long shutting down waits for database work that was given up on to finish cancelling.
STRAY_WAIT_S = 5.0

# A family filter may hold any text but control characters (the database cannot take a NUL in text).
FAMILY_PATTERN = r"^[^\x00-\x1f\x7f]*$"
# What a filter that does not match its pattern is told.
PATTERN_HINTS = {
    "family": "control characters are not allowed",
    "run": "a run name is up to 64 letters, digits, '.', '_' and '-', starting with a letter or digit",
}

SUMMARY_COLUMNS = (
    "id, run_id, part_index, family, title, request, compile_ok, checks_ok, split,"
    " generator_name, generator_version, generator_commit, generator_dirty"
)
PART_COLUMNS = SUMMARY_COLUMNS + ", seed, code, tree, facts, labels, extra, embedding IS NOT NULL AS has_embedding, created_at"


class LimitRequestSize:
    """Refuses a query string over 2 KB (414) or a body over 64 KB (413), before any route sees it."""

    def __init__(self, app: ASGIApp, max_body: int = MAX_BODY_BYTES, max_query: int = MAX_QUERY_BYTES):
        self.app, self.max_body, self.max_query = app, max_body, max_query

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if len(scope.get("query_string", b"")) > self.max_query:
            return await _plain(send, 414, "The address is too long.")
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > self.max_body):
            return await _plain(send, 413, "The request body is too large.")

        received, started = 0, False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body:
                    raise _BodyTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await _plain(send, 413, "The request body is too large.")


class _BodyTooLarge(Exception):
    pass


class Cors:
    """Lets the allowed web pages call the API from a browser. A preflight from an allowed page gets the methods and
    headers the API takes, and the private-network yes when Chrome asks for it (a public page calling this machine);
    from any other page it is refused. Answers to allowed pages carry Access-Control-Allow-Origin. Origins come from
    the settings, read when the app starts."""

    METHODS = "GET, POST"
    HEADERS = "Content-Type"

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        origin = headers.get(b"origin", b"").decode("latin-1")
        settings = getattr(scope["app"].state, "settings", None)
        allowed = bool(origin) and settings is not None and origin in settings.allowed_origins
        if scope["method"] == "OPTIONS" and b"access-control-request-method" in headers:
            if not allowed:
                return await _plain(send, 403, "This web page may not call the GKod API.")
            answer = {
                "Access-Control-Allow-Origin": origin,
                "Vary": "Origin",
                "Access-Control-Allow-Methods": self.METHODS,
                "Access-Control-Allow-Headers": self.HEADERS,
                "Access-Control-Max-Age": "600",
            }
            if headers.get(b"access-control-request-private-network") == b"true":
                answer["Access-Control-Allow-Private-Network"] = "true"
            return await Response(status_code=204, headers=answer)(scope, receive, send)
        if not allowed:
            return await self.app(scope, receive, send)

        async def send_with_origin(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["Access-Control-Allow-Origin"] = origin
                out.append("Vary", "Origin")
            await send(message)

        await self.app(scope, receive, send_with_origin)


class DatabaseTimeout(Exception):
    """The database did not answer within the time limit."""


async def _within(app: FastAPI, seconds: float, work: Coroutine[Any, Any, T]) -> T:
    """Runs `work` for at most `seconds`, then raises DatabaseTimeout.

    The limits on the server side (statement_timeout) cannot help when the server has stopped answering, for
    example when it is paused or the network path to it is gone, and the pool's own timeout only covers the
    wait for a free connection. So the work runs as a task with a limit here. When the time is up the task is
    cancelled but not waited for: psycopg may take up to ten more seconds to cancel the query and close the
    connection, and the answer should not wait for that.
    """
    task = asyncio.ensure_future(work)
    try:
        done, _ = await asyncio.wait({task}, timeout=seconds)
    except asyncio.CancelledError:
        _give_up(app, task)
        raise
    if task in done:
        return task.result()
    _give_up(app, task)
    raise DatabaseTimeout


def _give_up(app: FastAPI, task: asyncio.Task) -> None:
    task.cancel()
    strays: set[asyncio.Task] = app.state.strays
    strays.add(task)

    def finished(t: asyncio.Task) -> None:
        strays.discard(t)
        if not t.cancelled():
            t.exception()  # it finished just before it was cancelled; nobody waits for the result

    task.add_done_callback(finished)


async def _plain(send: Send, status: int, message: str) -> None:
    response = JSONResponse({"error": message}, status_code=status)
    await response({"type": "http"}, _no_receive, send)


async def _no_receive() -> Message:
    return {"type": "http.disconnect"}


def create_app(settings: Settings | None = None) -> FastAPI:
    """The app. Settings are read when it starts, not when this module is imported."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or get_settings()
        app.state.settings = s
        app.state.schema_expected = latest_version(s.migrations_dir)
        app.state.pool = make_pool(s)
        app.state.strays = set()
        # our model answers one request at a time
        app.state.model_lock = asyncio.Lock()
        # the search model, loaded on the first search
        app.state.embedder = Embedder()
        # Start even if the database is down: /health then says so, and the pool keeps trying.
        await app.state.pool.open(wait=False)
        try:
            yield
        finally:
            if app.state.strays:
                await asyncio.wait(set(app.state.strays), timeout=STRAY_WAIT_S)
            await app.state.pool.close()

    app = FastAPI(
        title="GKod API",
        version=__version__,
        summary="The parts library behind GKod: generated parts with their code, requests and print-check labels.",
        lifespan=lifespan,
    )
    app.add_middleware(LimitRequestSize)
    # outside the size limit, so its refusals carry the CORS header too
    app.add_middleware(Cors)
    _add_error_handlers(app)
    _add_routes(app)
    return app


async def _read(request: Request, work: Callable[[psycopg.AsyncConnection], Awaitable[T]]) -> T:
    """Runs work(conn) on a pooled connection. Called inside the route, so a bad request never waits for the
    database. Gives up (DatabaseTimeout, a 503) after the wait for a connection plus the statement time limit."""
    s: Settings = request.app.state.settings

    async def run() -> T:
        async with request.app.state.pool.connection() as conn:
            return await work(conn)

    return await _within(request.app, s.db_timeout + s.statement_timeout_ms / 1000, run())


ERRORS: dict[int | str, dict[str, Any]] = {
    422: {"model": Problem, "description": "A filter or id is not valid."},
    503: {"model": Problem, "description": "The database is not reachable."},
}


def _summary(row: dict) -> dict:
    return {
        **{k: row[k] for k in ("id", "run_id", "part_index", "family", "title", "request", "compile_ok",
                               "checks_ok", "split")},
        "generator": Generator(name=row["generator_name"], version=row["generator_version"],
                               commit=row["generator_commit"], dirty=row["generator_dirty"]),
    }


def _add_routes(app: FastAPI) -> None:
    @app.get("/", include_in_schema=False)
    async def root() -> dict:
        return {"name": "GKod API", "version": __version__,
                "endpoints": ["/health", "/parts", "/parts/{id}", "/stats", "/search", "/make"], "docs": "/docs"}

    @app.get("/health", response_model=Health, responses={503: {"model": Health, "description": "Not ready."}})
    async def health(request: Request, response: Response) -> Health:
        """The API is up; the database answers, has pgvector, and its schema is the one this code expects."""
        expected = request.app.state.schema_expected
        database, pgvector, version = "ok", None, None

        async def probe() -> tuple[str | None, int | None]:
            timeout = min(HEALTH_TIMEOUT_S, request.app.state.settings.db_timeout)
            async with request.app.state.pool.connection(timeout=timeout) as conn:
                row = await (await conn.execute(
                    "SELECT (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector,"
                    " to_regclass('schema_migrations') IS NOT NULL AS has_migrations"
                )).fetchone()
                if not row["has_migrations"]:
                    return row["pgvector"], None
                return row["pgvector"], (await (await conn.execute(
                    "SELECT max(version) AS v FROM schema_migrations")).fetchone())["v"]

        try:
            pgvector, version = await _within(request.app, HEALTH_TIMEOUT_S, probe())
        except (psycopg.Error, PoolTimeout, DatabaseTimeout):
            database = "unreachable"
        problems = []
        if database != "ok":
            problems.append("The database is not reachable.")
        else:
            if pgvector is None:
                problems.append("The pgvector extension is not installed in the database.")
            if version != expected:
                fix = ("This code is older than the database; update it." if (version or 0) > (expected or 0)
                       else "Run python -m gkod_api.migrate.")
                problems.append(f"The database schema is at version {version or 0}; this code expects {expected}. {fix}")
        if problems:
            response.status_code = 503
        return Health(status="error" if problems else "ok", database=database, pgvector=pgvector,
                      schema_version=version, schema_expected=expected, problems=problems)

    @app.get("/parts", response_model=PartList, responses=ERRORS)
    async def list_parts(
        request: Request,
        family: Annotated[str | None, Query(max_length=64, pattern=FAMILY_PATTERN,
                                            description="Only this family, e.g. plate.")] = None,
        split: Annotated[Literal["train", "valid", "test", "none"] | None,
                         Query(description="Only this split; none means not split yet.")] = None,
        compile_ok: Annotated[bool | None, Query(description="Only parts that did (true) or did not compile.")] = None,
        checks_ok: Annotated[bool | None, Query(description="Only parts that passed (true) or failed the checks.")] = None,
        run: Annotated[str | None, Query(max_length=64, pattern=RUN_NAME.pattern,
                                         description="Only parts from this run.")] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
        offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    ) -> PartList:
        """Parts in the order they were loaded, without their code. Filters combine with AND."""
        # Only fixed clause text goes into the SQL; every value is a parameter.
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (("family", family), ("run_id", run), ("compile_ok", compile_ok),
                              ("checks_ok", checks_ok)):
            if value is not None:
                clauses.append(f"{column} = %s")
                params.append(value)
        if split == "none":
            clauses.append("split IS NULL")
        elif split is not None:
            clauses.append("split = %s")
            params.append(split)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""

        async def fetch(conn: psycopg.AsyncConnection) -> tuple[int, list[dict]]:
            total = (await (await conn.execute(f"SELECT count(*) AS n FROM parts{where}", params)).fetchone())["n"]
            rows = await (await conn.execute(
                f"SELECT {SUMMARY_COLUMNS} FROM parts{where} ORDER BY id LIMIT %s OFFSET %s", [*params, limit, offset]
            )).fetchall()
            return total, rows

        total, rows = await _read(request, fetch)
        return PartList(items=[PartSummary(**_summary(r)) for r in rows], total=total, limit=limit, offset=offset)

    @app.get("/parts/{part_id}", response_model=Part,
             responses={404: {"model": Problem, "description": "No part has this id."}, **ERRORS})
    async def get_part(request: Request, part_id: Annotated[int, Path(ge=1, le=2**63 - 1)]) -> Part:
        """One part with its code, facts, tree and labels."""
        async def fetch(conn: psycopg.AsyncConnection) -> dict | None:
            return await (await conn.execute(f"SELECT {PART_COLUMNS} FROM parts WHERE id = %s", (part_id,))).fetchone()

        row = await _read(request, fetch)
        if row is None:
            raise HTTPException(404, f"No part has the id {part_id}.")
        return Part(**_summary(row), **{k: row[k] for k in ("seed", "code", "tree", "facts", "labels", "extra",
                                                            "has_embedding", "created_at")})

    @app.get("/search", response_model=SearchResult, responses={
        **ERRORS, 503: {"model": Problem, "description": "The database or the search model is not available."}})
    async def search(
        request: Request,
        q: Annotated[str, Query(min_length=1, max_length=500, pattern=FAMILY_PATTERN, description="What the part is, in plain words.")],
        k: Annotated[int, Query(ge=1, le=20, description="How many parts.")] = 5,
        family: Annotated[str | None, Query(max_length=64, pattern=FAMILY_PATTERN, description="Only this family.")] = None,
        code: Annotated[bool, Query(description="Also give each part's code.")] = False,
    ) -> SearchResult:
        """The train parts whose requests are closest in meaning to q, closest first: both are embedded by
        BAAI/bge-small-en-v1.5 and compared by cosine similarity (pgvector, HNSW index). Only the train split is ever
        searched, so dev and test parts never come back, and a part without an embedding is left out."""
        if not q.strip():
            raise HTTPException(422, "q: give some words to search for.")
        try:
            [vector] = await asyncio.to_thread(request.app.state.embedder.embed, [q.strip()])
        except EmbedError as error:
            log.warning("search model: %s", error)
            raise HTTPException(503, str(error)) from None
        vec = literal(vector)
        columns = SUMMARY_COLUMNS + (", code" if code else "")
        family_clause, params = (" AND family = %s", [family]) if family else ("", [])

        async def fetch(conn: psycopg.AsyncConnection) -> list[dict]:
            return await (await conn.execute(
                f"SELECT {columns}, 1 - (embedding <=> %s::vector) AS similarity FROM parts"
                f" WHERE split = 'train' AND embedding IS NOT NULL{family_clause}"
                " ORDER BY embedding <=> %s::vector, id LIMIT %s",
                [vec, *params, vec, k],
            )).fetchall()

        rows = await _read(request, fetch)
        return SearchResult(query=q.strip(), model=EMBED_MODEL, items=[
            SearchHit(**_summary(r), similarity=round(float(r["similarity"]), 6), code=r.get("code")) for r in rows])

    @app.get("/make", response_model=MakeStatus)
    async def make_status(request: Request) -> MakeStatus:
        """Whether our model can answer: switched on here, its server answering (within 1.5 s), and not busy."""
        s: Settings = request.app.state.settings
        ready = bool(s.model_url) and await asyncio.to_thread(model_server.ready, s.model_url)
        return MakeStatus(model=s.model_label, on=bool(s.model_url), ready=ready, busy=request.app.state.model_lock.locked())

    @app.post("/make", response_model=MakeAnswer, responses={
        422: {"model": Problem, "description": "The words are missing or too long."},
        429: {"model": Problem, "description": "Our model is busy with another request."},
        502: {"model": Problem, "description": "The model server's answer could not be read."},
        503: {"model": Problem, "description": "Our model is not running."},
        504: {"model": Problem, "description": "Our model took too long."},
    })
    async def make(request: Request, words: MakeRequest) -> MakeAnswer:
        """Our fine-tuned model answers the site's words with OpenSCAD code (greedy, at most 1,024 new tokens).
        One request at a time; a second one while it works is told to try again."""
        s: Settings = request.app.state.settings
        if not s.model_url:
            raise HTTPException(503, "Our model is not switched on for this API (GKOD_MODEL_URL is not set).")
        # an edit the classic model is sure of needs no language model (and does not wait for it)
        if s.edits_url and (change := edit_server.parse(words.user)):
            if quick := await asyncio.to_thread(edit_server.ask, s.edits_url, *change):
                return MakeAnswer(**quick)
        lock: asyncio.Lock = request.app.state.model_lock
        if lock.locked():
            raise HTTPException(429, "Our model is busy with another part. Try again in a moment.")
        await lock.acquire()
        work = asyncio.ensure_future(asyncio.to_thread(model_server.ask, s.model_url, words.system, words.user, s.model_timeout))

        def finished(task: asyncio.Future) -> None:
            # the lock is held until the model server is done, even if the caller went away
            lock.release()
            if not task.cancelled():
                task.exception()

        work.add_done_callback(finished)
        try:
            answer = await asyncio.shield(work)
        except model_server.ModelError as error:
            log.warning("model server: %s", error.message)
            raise HTTPException(error.status, error.message) from None
        return MakeAnswer(**answer, model=s.model_label)

    @app.get("/stats", response_model=Stats, responses={503: ERRORS[503]})
    async def stats(request: Request) -> Stats:
        """Counts of parts by family, split and label, and the runs they came from."""
        return await _read(request, _stats)


async def _stats(conn: psycopg.AsyncConnection) -> Stats:
    async def counts(sql: str) -> list[dict]:
        return await (await conn.execute(sql)).fetchall()

    totals = (await counts("SELECT count(*) AS total, count(embedding) AS embedded FROM parts"))[0]
    by_family = {r["key"] or "unknown": r["n"] for r in await counts(
        "SELECT family AS key, count(*) AS n FROM parts GROUP BY family ORDER BY family NULLS LAST")}
    by_split = {r["key"] or "none": r["n"] for r in await counts(
        "SELECT split AS key, count(*) AS n FROM parts GROUP BY split ORDER BY split NULLS LAST")}
    by_label = {}
    for column in ("compile_ok", "checks_ok"):
        label = LabelCounts()
        for r in await counts(f"SELECT {column} AS key, count(*) AS n FROM parts GROUP BY {column}"):
            setattr(label, {True: "true", False: "false", None: "unknown"}[r["key"]], r["n"])
        by_label[column] = label
    runs = await counts(
        "SELECT r.*, (SELECT count(*) FROM parts p WHERE p.run_id = r.run_id) AS parts"
        " FROM runs r ORDER BY r.first_loaded_at, r.run_id"
    )
    return Stats(
        total=totals["total"], embedded=totals["embedded"], by_family=by_family, by_split=by_split,
        by_label=by_label, runs=[RunStats(**{k: r[k] for k in RunStats.model_fields}) for r in runs],
    )


def _add_error_handlers(app: FastAPI) -> None:
    def problem(status: int, message: str, headers: dict | None = None) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status, headers=headers)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "The request failed."
        if exc.status_code == 404 and message == "Not Found":
            message = "There is nothing at this address. Try /health, /parts, /parts/{id}, /stats, /search or /make."
        elif exc.status_code == 405:
            message = "This address does not take that method."
        return problem(exc.status_code, message, getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        first = errors[0] if errors else {}
        where = str(first["loc"][-1]) if first.get("loc") else "request"
        where = "id" if where == "part_id" else where
        msg = first.get("msg") or "Is not valid"
        if first.get("type") == "string_pattern_mismatch":
            msg = PATTERN_HINTS.get(where, "Is not in the expected form")
        return problem(422, f"{where}: {msg[0].lower()}{msg[1:]}.")

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(psycopg.OperationalError)
    async def unreachable(request: Request, exc: Exception) -> JSONResponse:
        log.warning("database not reachable: %s", type(exc).__name__)
        return problem(503, "The parts database is not reachable right now.")

    @app.exception_handler(DatabaseTimeout)
    @app.exception_handler(psycopg.errors.QueryCanceled)
    async def too_slow(request: Request, exc: Exception) -> JSONResponse:
        log.warning("database too slow: %s", type(exc).__name__)
        return problem(503, "The database took too long to answer.")

    @app.exception_handler(psycopg.errors.UndefinedTable)
    async def no_tables(request: Request, exc: Exception) -> JSONResponse:
        return problem(503, "The parts tables are missing. Run python -m gkod_api.migrate.")

    @app.exception_handler(Exception)
    async def crashed(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return problem(500, "Something went wrong on the server.")


app = create_app()
