"""Figurine jobs: one picture-to-mesh job at a time, run by the owner's own engine command in its own folder.
The page starts a job (one picture, plus up to three real views of the same subject from its left, back and right),
polls its progress and fetches the mesh (see docs/figurine-bridge.md)."""

import asyncio
import contextlib
import json
import os
import re
import shlex
import shutil
import stat
import struct
import time
import uuid
from pathlib import Path
from typing import Any

from .config import Settings
from .jobs import Busy, _tail, kill_tree

# The engine's steps in order: name, the words the page shows, and its share of the whole job.
STEPS = (
    ("cutout", "Cutting out the picture", 5),
    ("shape", "Making the 3D shape", 60),
    ("surface", "Adding the surface", 20),
    ("cleanup", "Cleaning up the mesh", 10),
    ("check", "Checking it will print", 5),
)
STEP_NAMES = tuple(name for name, _, _ in STEPS)
# one progress line on the engine's standard output: STEP <name> <pct>
PROGRESS = re.compile(r"^STEP\s+([a-z]+)\s+(\d{1,3}(?:\.\d+)?)\s*$")
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
PLACEHOLDER = re.compile(r"\{(input|output|workdir|views)\}")
# a word on its own in FIGURINE_COMMAND that becomes one word per extra view, label=picture (none without views)
VIEWS_WORD = "{views}"
# the extra views a job may carry besides its main picture (the front), in the order they are handed on. "left" shows
# the subject's own left side, so it faces image-left; "right" faces image-right
VIEW_LABELS = ("left", "back", "right")
# the engines a job may ask for by name: FIGURINE_COMMAND (the public engine, TRELLIS.2) and FIGURINE_COMMAND_HUNYUAN
# (owner-only)
ENGINES = ("trellis", "hunyuan")
# settings a job may bring, handed to the engine as these environment variables (ml/figurine/engine.py reads them)
JOB_SETTINGS = {"mode": "GKOD_FIGURINE_MODE", "ink": "GKOD_FIGURINE_INK", "height": "GKOD_FIGURINE_HEIGHT"}
# a parts job cuts the figure into pieces after the generator: 6 to 13 minutes more, so it gets this much longer
PARTS_EXTRA_S = 1800
# the views a parts job leaves beside its plate (engine.py: <output>-assembled.stl, <output>-exploded.stl)
PARTS_VIEWS = ("assembled", "exploded")
MAX_REPORT_BYTES = 2 * 1024 * 1024

MIN_SIDE = 64
MAX_SIDE = 4096
MAX_RESULT_BYTES = 256 * 1024 * 1024
# longer progress lines are skipped
LINE_LIMIT = 1024 * 1024
# seconds between looks at whether the engine has exited
EXIT_POLL_S = 0.1
MEDIA_TYPES = {"stl": "model/stl", "glb": "model/gltf-binary"}

MESSAGES = {
    "not-configured": "No figurine engine is set up on this Mac. Start the bridge with FIGURINE_COMMAND set (see docs/figurine-bridge.md).",
    "engine-missing": "The figurine engine's command was not found on this Mac. Check FIGURINE_COMMAND.",
    "engine-failed": "The figurine engine stopped with an error. Try again, or try another picture.",
    "no-output": "The figurine engine finished without making a mesh. Try again, or try another picture.",
    "bad-output": "The figurine engine's file is not a usable STL or GLB mesh, so it was not used.",
    "cancelled": "Stopped.",
    "no-hunyuan": "Hunyuan is not set up on this Mac. Start the bridge with FIGURINE_COMMAND_HUNYUAN set, or use TRELLIS.2.",
}


class NotConfigured(Exception):
    """No usable engine command; the message says why, plainly."""


class ViewsNotTaken(Exception):
    """The job has extra views, but the engine's command has no {views} for them."""


def engine_words(template: str | None) -> list[str]:
    """The engine's command line as words, placeholders not filled in yet. Raises NotConfigured."""
    if not template or not template.strip():
        raise NotConfigured(MESSAGES["not-configured"])
    try:
        words = shlex.split(template)
    except ValueError:
        raise NotConfigured("FIGURINE_COMMAND is not a valid command line: check its quotes.") from None
    for needed in ("input", "output"):
        if not any(f"{{{needed}}}" in word for word in words):
            raise NotConfigured(f"FIGURINE_COMMAND must contain {{{needed}}}, where the bridge puts the {'picture' if needed == 'input' else 'mesh'}.")
    if PLACEHOLDER.search(words[0]):
        raise NotConfigured("FIGURINE_COMMAND must start with the engine's program, not a placeholder.")
    if any(VIEWS_WORD in word and word != VIEWS_WORD for word in words):
        raise NotConfigured("FIGURINE_COMMAND's {views} must be a word on its own: the bridge puts one word per extra view there.")
    if not shutil.which(words[0]):
        raise NotConfigured(MESSAGES["engine-missing"])
    return words


def fill(words: list[str], values: dict[str, str], views: dict[str, str] | None = None) -> list[str]:
    """The placeholders filled in inside each word, in one pass, so a path never becomes more than one argument. The
    {views} word becomes one word per extra view, label=path, in VIEW_LABELS order, or no word at all."""
    views = views or {}
    filled: list[str] = []
    for word in words:
        if word == VIEWS_WORD:
            filled += [f"{label}={views[label]}" for label in VIEW_LABELS if label in views]
        else:
            filled.append(PLACEHOLDER.sub(lambda found: values[found.group(1)], word))
    return filled


def takes_views(words: list[str]) -> bool:
    """True when the engine's command has a place for extra views."""
    return VIEWS_WORD in words


def picture_size(raw: bytes, media_type: str) -> tuple[int, int] | None:
    """Width and height from a PNG's or JPEG's header, or None when the header is not there or cut short."""
    if media_type == "image/png":
        if len(raw) >= 24 and raw[12:16] == b"IHDR":
            width, height = struct.unpack(">II", raw[16:24])
            return width, height
        return None
    i = 2
    while i + 4 <= len(raw):
        if raw[i] != 0xFF:
            return None
        marker = raw[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # markers with no length
            i += 2
            continue
        length = struct.unpack(">H", raw[i + 2 : i + 4])[0]
        # a start of frame (not DHT C4, JPG C8 or DAC CC): precision, then height and width
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > len(raw):
                return None
            height, width = struct.unpack(">HH", raw[i + 5 : i + 9])
            return width, height
        if length < 2:
            return None
        i += 2 + length
    return None


def check_picture(raw: bytes, media_type: str) -> None:
    """Raises ValueError with a plain message when the picture's size cannot be read or is out of range."""
    size = picture_size(raw, media_type)
    if not size:
        raise ValueError("The picture's size cannot be read: the file may be cut short.")
    if min(size) < MIN_SIDE:
        raise ValueError(f"The picture is too small: each side must be at least {MIN_SIDE} pixels.")
    if max(size) > MAX_SIDE:
        raise ValueError(f"The picture is too big: each side must be at most {MAX_SIDE} pixels.")


def _is_stl(head: bytes, tail: bytes, size: int) -> bool:
    if size >= 84:
        (count,) = struct.unpack("<I", head[80:84])
        if count > 0 and 84 + 50 * count == size:
            return True
    return head.lstrip().startswith(b"solid") and b"facet" in head and b"endsolid" in tail


def _is_glb(head: bytes, size: int) -> bool:
    if size < 12 or head[:4] != b"glTF":
        return False
    version, length = struct.unpack("<II", head[4:12])
    return version == 2 and length == size


def output_problem(path: Path, folder: Path, fmt: str) -> str | None:
    """None when path is a usable mesh: a plain file (not a link) in folder, not too big, a real STL or GLB.
    Otherwise "no-output" or "bad-output"."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "no-output"
    except OSError:
        return "bad-output"
    if not stat.S_ISREG(info.st_mode) or path.resolve().parent != folder.resolve():
        return "bad-output"
    size = info.st_size
    if size == 0 or size > MAX_RESULT_BYTES:
        return "bad-output"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return "bad-output"
    with os.fdopen(fd, "rb") as file:
        head = file.read(64 * 1024)
        file.seek(max(0, size - 1024))
        tail = file.read()
    ok = _is_glb(head, size) if fmt == "glb" else _is_stl(head, tail, size)
    return None if ok else "bad-output"


async def group_memory_mb(pgid: int) -> float:
    """The resident memory of every process in the group, in MB, as ps reports it."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ps", "-A", "-o", "pgid=,rss=", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
    except OSError:
        return 0
    out, _ = await proc.communicate()
    total = 0
    for line in out.decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == str(pgid) and parts[1].isdigit():
            total += int(parts[1])
    return total / 1024


def _duration(seconds: float) -> str:
    return f"{seconds / 60:g} minutes" if seconds >= 120 else f"{seconds:g} seconds"


def _memory(mb: float) -> str:
    return f"{mb / 1024:g} GB" if mb >= 1024 else f"{mb:g} MB"


_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
# words the engine writes about a piece or a joint: letters, digits and a little punctuation, never a path
_WORDS = re.compile(r"^[A-Za-z0-9 .,;:()+=x-]{1,120}$")


def _name(value: Any) -> str | None:
    return value if isinstance(value, str) and _NAME.match(value) else None


def _words(value: Any) -> str | None:
    return value if isinstance(value, str) and _WORDS.match(value) else None


def _number(value: Any) -> float | None:
    return round(float(value), 2) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def parts_summary(report: Any) -> dict[str, Any] | None:
    """The page's share of a parts job's report (engine.py's parts_summary): only known fields, plain names and words,
    so nothing else the engine wrote (paths, its settings) reaches the page. None when there is no summary."""
    data = report.get("parts_summary") if isinstance(report, dict) else None
    if not isinstance(data, dict):
        return None
    pieces = []
    for e in data.get("pieces", [])[:64] if isinstance(data.get("pieces"), list) else []:
        if not isinstance(e, dict) or not _name(e.get("name")):
            continue
        size = e.get("size_mm")
        pieces.append({
            "name": e["name"],
            "kind": e.get("kind") if e.get("kind") in ("slab", "loose", "dowel") else None,
            "pose": _words(e.get("pose")),
            "size_mm": [_number(x) for x in size] if isinstance(size, list) and len(size) == 3 else None,
            "passes": e.get("passes") is True,
            "sag_area_mm2": _number(e.get("sag_area_mm2")),
            "joints": [w for w in map(_words, e.get("joints", [])[:8] if isinstance(e.get("joints"), list) else []) if w],
            "plate": e.get("plate") if isinstance(e.get("plate"), int) and not isinstance(e.get("plate"), bool) else None,
        })
    joints = []
    for j in data.get("joints", [])[:64] if isinstance(data.get("joints"), list) else []:
        if not isinstance(j, dict) or j.get("kind") not in ("peg", "dowels", "glue"):
            continue
        cut = j.get("cut")
        entry: dict[str, Any] = {
            "cut": cut if isinstance(cut, int) and not isinstance(cut, bool) and 0 < cut < 100 else None,
            "kind": j["kind"],
            "pieces": [n for n in map(_name, j.get("pieces", [])[:4] if isinstance(j.get("pieces"), list) else []) if n],
        }
        if j["kind"] == "peg":
            entry.update(carrier=_name(j.get("carrier")), peg_mm=_number(j.get("peg_mm")), key=j.get("key") is True)
        elif j["kind"] == "dowels":
            count = j.get("count")
            entry.update(count=count if isinstance(count, int) and not isinstance(count, bool) and 0 <= count < 20 else None,
                         dowel_mm=_number(j.get("dowel_mm")))
        joints.append(entry)
    sagging = data.get("still_sagging") if isinstance(data.get("still_sagging"), list) else []
    plates = data.get("plates")
    return {
        "all_pass": data.get("all_pass") is True,
        "pieces": pieces,
        "joints": joints,
        "plates": plates if isinstance(plates, int) and not isinstance(plates, bool) else None,
        "still_sagging": [{"name": e["name"], "sag_area_mm2": _number(e.get("sag_area_mm2"))}
                          for e in sagging[:64] if isinstance(e, dict) and _name(e.get("name"))],
    }


def _extension(media_type: str) -> str:
    return "png" if media_type == "image/png" else "jpg"


class FigurineJob:
    def __init__(self, runner: "FigurineRunner", words: list[str], picture: bytes, media_type: str, fmt: str,
                 views: dict[str, tuple[bytes, str]] | None = None, env: dict[str, str] | None = None) -> None:
        self.runner = runner
        self.settings: Settings = runner.settings
        self.words = words
        # the job's own settings for the engine, on top of the bridge's environment (none: exactly as before)
        self.env = dict(env or {})
        self.picture = picture
        self.format = fmt
        self.id = uuid.uuid4().hex
        self.folder = runner.root / f"figurine-{self.id}"
        self.input = self.folder / f"input.{_extension(media_type)}"
        # the extra views: label -> (bytes, type) until they are saved as view-<label>.png or .jpg
        self.view_pictures = dict(views or {})
        self.views = {label: self.folder / f"view-{label}.{_extension(kind)}" for label, (_, kind) in self.view_pictures.items()}
        self.output = self.folder / f"result.{fmt}"
        self.workdir = self.folder / "work"
        self.state = "running"
        # how the job ended (state and error), shown only once its processes are gone and its folder is tidied
        self.outcome: tuple[str, dict[str, str] | None] | None = None
        self.step: str | None = None
        self.step_pct = dict.fromkeys(STEP_NAMES, 0.0)
        self.pct = 0.0
        self.error: dict[str, str] | None = None
        self.result_bytes: int | None = None
        # a parts job's summary, read from the engine's report once the job is done
        self.parts: dict[str, Any] | None = None
        self.began = time.monotonic()
        self.ended: float | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task[None] | None = None
        self.over_memory = False
        self.stderr = ""

    def prepare(self) -> None:
        """The job's folder (owner-only), its work folder, the picture and any extra views."""
        self.runner.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.folder.mkdir(mode=0o700)
        self.workdir.mkdir(mode=0o700)
        pictures = {self.input: self.picture}
        pictures.update({self.views[label]: raw for label, (raw, _) in self.view_pictures.items()})
        for path, raw in pictures.items():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as file:
                file.write(raw)
        self.picture = b""
        self.view_pictures = {}

    def remove(self) -> None:
        if self.folder.parent == self.runner.root:
            shutil.rmtree(self.folder, ignore_errors=True)

    def status(self) -> dict[str, Any]:
        took = (self.ended or time.monotonic()) - self.began
        return {
            "job_id": self.id,
            "state": self.state,
            "step": self.step,
            "pct": int(self.pct),
            "steps": [{"name": name, "label": label, "pct": int(self.step_pct[name])} for name, label, _ in STEPS],
            "ms": round(took * 1000),
            "result": {"format": self.format, "bytes": self.result_bytes} if self.state == "done" else None,
            "error": self.error,
            # only a parts job has this
            **({"parts": self.parts} if self.state == "done" and self.parts is not None else {}),
        }

    @property
    def parts_mode(self) -> bool:
        """The job cuts the figure into pieces: by its own setting, else the engine's setting in the bridge's shell."""
        return (self.env.get(JOB_SETTINGS["mode"]) or os.environ.get(JOB_SETTINGS["mode"], "")).strip() == "parts"

    @property
    def time_limit_s(self) -> float:
        return self.settings.figurine_timeout_s + (PARTS_EXTRA_S if self.parts_mode else 0)

    def view_path(self, view: str) -> Path | None:
        """A parts job's assembled or exploded view, checked as the result is: a plain STL in the job's own folder."""
        if view not in PARTS_VIEWS or self.state != "done" or not self.parts_mode:
            return None
        path = self.folder / f"{self.output.stem}-{view}.stl"
        return None if output_problem(path, self.folder, "stl") else path

    def read_parts(self) -> None:
        """The parts summary from the engine's report beside the mesh (a plain file in the job's folder, not too big)."""
        report = self.output.with_suffix(".json")
        try:
            info = os.lstat(report)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REPORT_BYTES or report.resolve().parent != self.folder.resolve():
                return
            self.parts = parts_summary(json.loads(report.read_text()))
        except (OSError, ValueError):
            self.parts = None

    def result_path(self) -> Path | None:
        """The mesh, checked again as it is handed out: still a plain file in the job's own folder."""
        if self.state != "done" or output_problem(self.output, self.folder, self.format):
            return None
        return self.output

    def feed(self, line: str) -> None:
        """One line of the engine's output; only STEP lines with a known step count."""
        found = PROGRESS.match(line.strip())
        if not found or found.group(1) not in STEP_NAMES:
            return
        name, pct = found.group(1), min(100.0, float(found.group(2)))
        index = STEP_NAMES.index(name)
        # a later step means the earlier ones are done
        for earlier in STEP_NAMES[:index]:
            self.step_pct[earlier] = 100.0
        self.step_pct[name] = max(self.step_pct[name], pct)
        self.step = name
        whole = sum(weight * self.step_pct[step] / 100 for step, _, weight in STEPS)
        self.pct = max(self.pct, whole)

    def fail(self, problem: str, message: str | None = None) -> None:
        self.outcome = ("failed", {"problem": problem, "message": message or MESSAGES[problem]})

    async def main(self) -> None:
        try:
            try:
                async with asyncio.timeout(self.time_limit_s):
                    await self._run()
            except TimeoutError:
                limit = _duration(self.time_limit_s)
                self.fail("timeout", f"The figurine took longer than {limit}, so it was stopped. Try again, or try a simpler picture.")
        except asyncio.CancelledError:
            self.outcome = None
        finally:
            if self.proc:
                await asyncio.shield(kill_tree(self.proc, self.settings.kill_grace_s))

    async def _run(self) -> None:
        command = fill(
            self.words,
            {"input": str(self.input), "output": str(self.output), "workdir": str(self.workdir)},
            {label: str(path) for label, path in self.views.items()},
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                *command,
                cwd=self.workdir,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                limit=LINE_LIMIT,
                env={**os.environ, **self.env} if self.env else None,
            )
        except OSError:
            self.fail("engine-missing")
            return
        self.proc = proc
        assert proc.stdout and proc.stderr
        reader = asyncio.create_task(self._read(proc.stdout))
        stderr = asyncio.create_task(_tail(proc.stderr))
        watch = asyncio.create_task(self._watch_memory(proc))
        try:
            # proc.wait() would also wait for the pipes to close, which a helper process the engine left running
            # can hold open, so the exit itself is watched
            while proc.returncode is None:
                await asyncio.sleep(EXIT_POLL_S)
            returncode = proc.returncode
            # anything the engine left running goes too, so nothing can change the mesh after this; then the rest of
            # its output is read
            await kill_tree(proc, self.settings.kill_grace_s)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(reader, 2)
            with contextlib.suppress(TimeoutError):
                self.stderr = await asyncio.wait_for(stderr, 2)
        finally:
            for task in (reader, stderr, watch):
                task.cancel()
        if self.over_memory:
            limit = _memory(self.settings.figurine_max_mb)
            self.fail("out-of-memory", f"The figurine engine used more than {limit} of memory, so it was stopped. Try a smaller picture.")
            return
        if returncode != 0:
            self.fail("engine-failed")
            return
        problem = output_problem(self.output, self.folder, self.format)
        if problem:
            self.fail(problem)
            return
        self.result_bytes = self.output.stat().st_size
        if self.parts_mode:
            self.read_parts()
        self.outcome = ("done", None)

    async def _read(self, stdout: asyncio.StreamReader) -> None:
        while True:
            try:
                line = await stdout.readline()
            except ValueError:
                continue
            if not line:
                return
            self.feed(line.decode(errors="replace"))

    async def _watch_memory(self, proc: asyncio.subprocess.Process) -> None:
        while proc.returncode is None:
            if await group_memory_mb(proc.pid) > self.settings.figurine_max_mb:
                self.over_memory = True
                await kill_tree(proc, self.settings.kill_grace_s)
                return
            await asyncio.sleep(self.settings.figurine_poll_s)

    def ended_now(self, _: asyncio.Task[None]) -> None:
        """Runs when the job's task ends, however it ends, after its processes are gone: tidies up, frees the slot,
        then shows the outcome, so a page that sees the job ended may start the next one at once."""
        # no outcome: cancelled, maybe before it even started
        state, error = self.outcome or ("cancelled", {"problem": "cancelled", "message": MESSAGES["cancelled"]})
        if state != "done":
            self.remove()
        self.runner.release(self)
        self.ended = time.monotonic()
        self.state, self.error = state, error
        self.log()

    def log(self) -> None:
        """One line in the bridge's terminal, plus the end of the engine's error output when it failed."""
        if not self.settings.log:
            return
        took = f"{(self.ended or time.monotonic()) - self.began:.1f} s"
        if self.state == "done":
            print(f"{time.strftime('%H:%M:%S')}  figurine: done in {took} ({self.result_bytes} bytes)", flush=True)
            return
        print(f"{time.strftime('%H:%M:%S')}  figurine: {(self.error or {}).get('problem')} after {took}", flush=True)
        if self.state == "failed" and self.stderr.strip():
            for line in self.stderr.strip().splitlines()[-20:]:
                print(f"    {line}", flush=True)


class FigurineRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.jobs: dict[str, FigurineJob] = {}
        self.current: FigurineJob | None = None

    @property
    def root(self) -> Path:
        return self.settings.work_root

    @property
    def busy(self) -> bool:
        return self.current is not None

    def default_engine(self) -> str:
        """The engine for a job that names none: Hunyuan when its command is set (the owner's Mac, for demos), else
        TRELLIS.2."""
        return "hunyuan" if (self.settings.figurine_command_hunyuan or "").strip() else "trellis"

    def command(self, engine: str = "trellis") -> str | None:
        return self.settings.figurine_command_hunyuan if engine == "hunyuan" else self.settings.figurine_command

    def ready(self) -> bool:
        """True when the public engine is set up and found (or, on the owner's Mac, only the owner-only one)."""
        return bool(self.engines())

    def views_ready(self) -> bool:
        """True when the public engine is ready and its command takes extra views."""
        try:
            return takes_views(engine_words(self.command()))
        except NotConfigured:
            return False

    def engines(self) -> list[dict[str, Any]]:
        """The engines set up and found, by name, each with whether it takes extra views."""
        found = []
        for name in ENGINES:
            try:
                words = engine_words(self.command(name))
            except NotConfigured:
                continue
            found.append({"name": name, "views": takes_views(words)})
        return found

    def start(self, picture: bytes, media_type: str, fmt: str, views: dict[str, tuple[bytes, str]] | None = None,
              engine: str = "trellis", env: dict[str, str] | None = None) -> FigurineJob:
        """Raises Busy while a job runs, NotConfigured without a usable engine of that name, ViewsNotTaken for extra
        views the engine has no place for."""
        if self.current is not None:
            raise Busy
        command = self.command(engine)
        if engine == "hunyuan" and not (command or "").strip():
            raise NotConfigured(MESSAGES["no-hunyuan"])
        words = engine_words(command)
        if views and not takes_views(words):
            raise ViewsNotTaken
        # one result is kept at a time: the earlier jobs' folders go now
        self.prune(everything=True)
        job = FigurineJob(self, words, picture, media_type, fmt, views, env)
        job.prepare()
        self.jobs[job.id] = job
        self.current = job
        job.task = asyncio.create_task(job.main())
        job.task.add_done_callback(job.ended_now)
        return job

    def get(self, job_id: str) -> FigurineJob | None:
        """The job, or None for an unknown, cleaned-up or malformed id (checked before anything else)."""
        if not JOB_ID.match(job_id):
            return None
        self.prune()
        return self.jobs.get(job_id)

    def prune(self, everything: bool = False) -> None:
        """Forgets finished jobs, and deletes their folders, after figurine_keep_s (or all of them)."""
        now = time.monotonic()
        for job in list(self.jobs.values()):
            if job.state == "running" or job.ended is None:
                continue
            if everything or now - job.ended > self.settings.figurine_keep_s:
                job.remove()
                del self.jobs[job.id]

    def release(self, job: FigurineJob) -> None:
        if self.current is job:
            self.current = None

    async def cancel(self, job: FigurineJob) -> bool:
        """Stops a running job and waits until its processes are gone. False when it had already ended."""
        if job.state != "running" or job.task is None or job.task.done():
            return False
        job.task.cancel()
        await asyncio.wait({job.task})
        return True

    def clean_folders(self) -> None:
        """Deletes every figurine folder: jobs from before a restart can no longer be asked for."""
        for path in self.root.glob("figurine-*"):
            if path.is_dir() and path.parent == self.root:
                shutil.rmtree(path, ignore_errors=True)

    async def shutdown(self) -> None:
        if self.current:
            await self.cancel(self.current)
        self.jobs.clear()
        self.clean_folders()
