"""The figurine engine: one picture in (plus up to three real views of the same subject from its left, back and
right), one print-ready mesh out. It is the command the GKod bridge runs for a figurine job (FIGURINE_COMMAND, see
docs/figurine-bridge.md):

  <ml python> ml/figurine/engine.py --input {input} --output {output} --workdir {workdir} --views {views}

The steps, each announced on standard output as `STEP <name> <pct>` for the bridge:

  cutout   the subject on a clear background, cropped and centred (a picture that is already clear is kept); every
           extra view the same way
  shape    the owner's image-to-3D generator (GKOD_FIGURINE_GENERATOR for one picture, GKOD_FIGURINE_GENERATOR_MV when
           extra views came with it); its progress bars become STEP lines
  surface  the generator's surface extraction (its decoding), then its mesh is read
  cleanup  the print-ready layer (cli.prep): largest piece, about 300,000 faces, scaled and stood upright on an oval
           plinth the way the picture shows it (GKOD_FIGURINE_UP says which way is up, GKOD_FIGURINE_FRONT which side
           faces the front view), or laid in its best print pose, or (parts) cut into pieces that each print with no
           supports, laid out on one plate, its seams kept off the face (the front quarter of the head, by
           GKOD_FIGURINE_FRONT, or GKOD_FIGURINE_FACE_BOX). With GKOD_FIGURINE_INK=engrave the picture's painted
           lines (eyes, lid lines, mouth) are first carved 0.4 mm into the mesh (ink.py); on a plinth, a figure that
           would tip gets its plinth moved under its centre of mass and widened (tipping.py)
  check    GKod's own checks: closed, fits the bed, sits flat, overhangs; on a plinth also whether it tips

The mesh goes to --output (STL, or GLB by the extension) and a JSON report beside it (the same name, .json; its
"views" says which pictures were used and by which generator).
Nothing but STEP lines goes to standard output. The generator's own output is read here; its last lines go to
standard error when it fails. The settings come from GKOD_FIGURINE_* environment variables (below), so no path of
the owner's is written in the repository.

Exit codes: 0 done (the report says if a print check failed), 1 a step failed, 2 not set up or wrong options."""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    # run as a script (the bridge runs it from the job's folder): import this package from the repository root,
    # not from this folder, so the relative imports below work (PEP 366)
    sys.path[0] = str(Path(__file__).resolve().parents[2])
    import ml.figurine  # noqa: F401

    __package__ = "ml.figurine"

import argparse
import collections
import json
import os
import re
import select
import shlex
import shutil
import struct
import subprocess
import tempfile
import threading
import time

import numpy as np

from . import cli, cutout, gkodcheck
from . import meshops as mo
from . import printprep as pp

ENV = {
    "generator": "GKOD_FIGURINE_GENERATOR",  # the image-to-3D command, with {image} and {mesh} ({workdir} optional)
    # the multi-view command, used only when extra views came: {image} (the front), {mesh} and {views}, a word on its
    # own that becomes one word per view, label=cut-out ({workdir} optional)
    "generator_mv": "GKOD_FIGURINE_GENERATOR_MV",
    "mesh_ext": "GKOD_FIGURINE_MESH_EXT",  # the file type the generator writes: stl (default), obj or 3mf
    "cutout": "GKOD_FIGURINE_CUTOUT",  # a cut-out command with {image} and {cutout}, when rembg is not here
    "mode": "GKOD_FIGURINE_MODE",  # plinth (default: upright on an oval plinth, for display), flat, or parts (no supports)
    "orient": "GKOD_FIGURINE_ORIENT",  # auto (default; flat mode only: its best print pose) or upright
    "up": "GKOD_FIGURINE_UP",  # which axis of the generator's mesh points up: auto (default), z, -z, y, -y, x, -x
    "front": "GKOD_FIGURINE_FRONT",  # the axis facing the picture's camera, turned to face the front view; keep (default)
    "height": "GKOD_FIGURINE_HEIGHT",  # mm, default 95
    "faces": "GKOD_FIGURINE_FACES",  # about how many faces the mesh keeps, default 300000; 0 keeps every face
    "expect_s": "GKOD_FIGURINE_EXPECT_S",  # seconds the generator usually takes, for a progress estimate; default 150
    # parts mode: where the face is, x0,y0,z0,x1,y1,z1 mm in the upright figure (front facing -y), kept clear of seams;
    # default: the front quarter of the head
    "face_box": "GKOD_FIGURINE_FACE_BOX",
    "ink": "GKOD_FIGURINE_INK",  # off (default) or engrave: carve the picture's painted lines into the mesh (ink.py)
    # parts mode: faces for the whole plate, shared out by piece size, default 600000 (about 30 MB), so the plate and
    # its two views stay light enough for the page's viewer and slicer
    "plate_faces": "GKOD_FIGURINE_PLATE_FACES",
}
DEFAULTS = {"mesh_ext": "stl", "mode": "plinth", "orient": "auto", "up": "auto", "front": "keep", "height": 95.0,
            "expect_s": 150.0, "faces": pp.FACE_TARGET, "ink": "off", "plate_faces": 600000}
MESH_TYPES = ("stl", "obj", "3mf")
GENERATOR_FIELDS = re.compile(r"\{(image|mesh|workdir)\}")
GENERATOR_MV_FIELDS = re.compile(r"\{(image|mesh|workdir|views)\}")
VIEWS_WORD = "{views}"
# the extra views a job may carry, in the order they are handed on (the main picture is the front). "left" shows the
# subject's own left side, so it faces image-left; "right" faces image-right (Hunyuan3D-2mv's convention)
VIEW_LABELS = ("left", "back", "right")
CUTOUT_FIELDS = re.compile(r"\{(image|cutout)\}")

# progress the generator may print itself, in the bridge's own words
OWN_STEP = re.compile(r"^STEP\s+(shape|surface)\s+(\d{1,3}(?:\.\d+)?)\s*$")
# a tqdm bar: "diffusion:  40%|####      | 20/50 [00:30<00:45, 1.5s/it]" (the description may be empty)
BAR = re.compile(r"^(?:(?P<desc>.*?):\s*)?(?P<pct>\d{1,3})%\|")
# bars with these words in their description are the surface (decoding the shape into a mesh); others are the shape
SURFACE_WORDS = re.compile(r"decod|volume|surface|extract|march|mesh|textur", re.IGNORECASE)
# seconds between progress estimates while the generator prints no progress of its own
TICK_S = 2.0
# the estimate stops short of this, since it is only a guess
ESTIMATE_CAP = 90
TAIL_LINES = 20


class StepFailed(Exception):
    """A step could not be done; the message says why, plainly. code 2 means not set up, 1 anything else."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


_print_lock = threading.Lock()


def emit(step: str, pct: float) -> None:
    """One progress line for the bridge."""
    with _print_lock:
        print(f"STEP {step} {int(max(0, min(100, pct)))}", flush=True)


def setting(name: str, given=None):
    """A setting: the option if given, else its environment variable, else the default."""
    if given is not None:
        return given
    text = os.environ.get(ENV[name], "").strip()
    if not text:
        return DEFAULTS.get(name)
    if isinstance(DEFAULTS.get(name), int):
        try:
            count = int(text)
        except ValueError:
            raise StepFailed(f"{ENV[name]} must be a whole number, not {text!r}.", 2) from None
        if count < 0:
            raise StepFailed(f"{ENV[name]} must be 0 or more.", 2)
        return count
    if isinstance(DEFAULTS.get(name), float):
        try:
            value = float(text)
        except ValueError:
            raise StepFailed(f"{ENV[name]} must be a number, not {text!r}.", 2) from None
        if value <= 0:
            raise StepFailed(f"{ENV[name]} must be more than 0.", 2)
        return value
    return text


def command_words(template: str | None, variable: str, fields: re.Pattern, needed: tuple[str, ...],
                  missing: str = "No image-to-3D generator is set up") -> list[str]:
    """A command line as words, placeholders not filled in yet; checked the way the bridge checks FIGURINE_COMMAND."""
    if not template or not template.strip():
        raise StepFailed(f"{missing}: set {variable} (see docs/figurine-bridge.md).", 2)
    try:
        words = shlex.split(template)
    except ValueError:
        raise StepFailed(f"{variable} is not a valid command line: check its quotes.", 2) from None
    for name in needed:
        if not any(f"{{{name}}}" in word for word in words):
            raise StepFailed(f"{variable} must contain {{{name}}}.", 2)
    if fields.search(words[0]):
        raise StepFailed(f"{variable} must start with a program, not a placeholder.", 2)
    if not shutil.which(words[0]):
        raise StepFailed(f"The program in {variable} was not found: {words[0]}", 2)
    return words


def fill(words: list[str], fields: re.Pattern, values: dict[str, str]) -> list[str]:
    """Placeholders filled in inside each word, in one pass, so a path never becomes more than one argument."""
    return [fields.sub(lambda found: values[found.group(1)], word) for word in words]


def multi_view_words(template: str | None) -> list[str]:
    """GKOD_FIGURINE_GENERATOR_MV as words, checked: {image}, {mesh} and {views}, which must be a word on its own."""
    variable = ENV["generator_mv"]
    words = command_words(template, variable, GENERATOR_MV_FIELDS, ("image", "mesh", "views"),
                          missing="Extra views came with the picture, but no multi-view generator is set up")
    if any(VIEWS_WORD in word and word != VIEWS_WORD for word in words):
        raise StepFailed(f"{variable}'s {VIEWS_WORD} must be a word on its own: it becomes one word per view.", 2)
    return words


def fill_generator(words: list[str], values: dict[str, str], views: dict[str, Path] | None = None) -> list[str]:
    """The generator's command: the {views} word becomes one word per extra view, label=cut-out, in VIEW_LABELS
    order (none at all without views); the other placeholders are filled in inside each word, in one pass."""
    filled: list[str] = []
    for word in words:
        if word == VIEWS_WORD and views is not None:
            filled += [f"{label}={path}" for label, path in views.items()]
        else:
            filled += fill([word], GENERATOR_FIELDS, values)
    return filled


def parse_views(items: list[str] | None) -> dict[str, Path]:
    """--views label=picture ... as {label: picture} in VIEW_LABELS order. Raises StepFailed (code 2) for an unknown
    or repeated label, more than three views or a picture that is not there."""
    items = items or []
    if len(items) > len(VIEW_LABELS):
        raise StepFailed(f"At most {len(VIEW_LABELS)} extra views ({', '.join(VIEW_LABELS)}), not {len(items)}.", 2)
    given: dict[str, Path] = {}
    for item in items:
        label, sep, path = item.partition("=")
        if not sep or not path:
            raise StepFailed(f"A view must be label=picture, not {item!r}.", 2)
        if label not in VIEW_LABELS:
            raise StepFailed(f"Unknown view {label!r}: use {', '.join(VIEW_LABELS)} (the main picture is the front).", 2)
        if label in given:
            raise StepFailed(f"The {label} view was given twice.", 2)
        given[label] = Path(path)
    for label, path in given.items():
        if not path.is_file():
            raise StepFailed(f"The {label} view's picture was not found: {path}", 2)
    return {label: given[label] for label in VIEW_LABELS if label in given}


def _tail(lines) -> str:
    return "\n".join(f"    {line}" for line in list(lines)[-TAIL_LINES:])


# ---------------------------------------------------------------- cutout


def make_cutout(picture: Path, workdir: Path, command: str | None, name: str = "cutout") -> tuple[Path, dict]:
    """The subject on a clear square, as workdir/<name>.png: kept when the picture is already clear, else cut out
    by GKOD_FIGURINE_CUTOUT or, when that is not set, by rembg in this Python."""
    try:
        image = cutout.open_picture(picture)
    except OSError as e:
        raise StepFailed(f"The picture cannot be read: {e}") from None
    info: dict = {"size": list(image.size)}
    if cutout.has_cutout(image):
        info["how"] = "kept: the picture already has a clear background"
    elif command:
        words = command_words(command, ENV["cutout"], CUTOUT_FIELDS, ("image", "cutout"))
        raw = workdir / f"{name}-raw.png"
        done = subprocess.run(fill(words, CUTOUT_FIELDS, {"image": str(picture), "cutout": str(raw)}), cwd=workdir,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        if done.returncode != 0 or not raw.is_file():
            lines = (done.stderr or done.stdout or "").strip().splitlines()
            raise StepFailed(f"The cut-out command stopped with exit code {done.returncode}.\n{_tail(lines)}".rstrip())
        try:
            image = cutout.open_picture(raw)
        except OSError as e:
            raise StepFailed(f"The cut-out command's picture cannot be read: {e}") from None
        if not cutout.has_cutout(image):
            raise StepFailed("The cut-out command's picture has no clear background.")
        info["how"] = "cut out by GKOD_FIGURINE_CUTOUT"
    elif cutout.rembg_available():
        try:
            image = cutout.remove_background(image)
        except Exception as e:  # rembg and onnxruntime raise many kinds; any of them means no cut-out
            raise StepFailed(f"rembg could not cut out the picture: {e}") from None
        info["how"] = "cut out by rembg (U2-Net)"
    else:
        raise StepFailed("The picture has no clear background and no cut-out tool is set up: set "
                         f"{ENV['cutout']} or install rembg, or send a PNG that is already cut out.", 2)
    try:
        square = cutout.centre(image)
    except ValueError as e:
        raise StepFailed(str(e)) from None
    out = workdir / f"{name}.png"
    square.save(out, format="PNG")
    info["cutout_size"] = list(square.size)
    return out, info


# ---------------------------------------------------------------- generator


class Progress:
    """Turns the generator's output into shape and surface STEP lines, and guesses the shape's progress from the
    time taken while the generator prints none of its own."""

    def __init__(self, expect_s: float) -> None:
        self.expect_s = expect_s
        self.began = time.monotonic()
        self.own = False  # the generator has printed progress of its own
        self.last = {"shape": -1, "surface": -1}
        self.lock = threading.Lock()
        self.tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)

    def send(self, step: str, pct: float) -> None:
        pct = int(max(0, min(100, pct)))
        with self.lock:
            if step == "surface":
                self.last["shape"] = 100
            if pct > self.last[step]:
                self.last[step] = pct
                emit(step, pct)

    def line(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        found = OWN_STEP.match(text)
        if found:
            self.own = True
            self.send(found.group(1), float(found.group(2)))
            return
        found = BAR.match(text)
        if found:
            self.own = True
            desc = found.group("desc") or ""
            self.send("surface" if SURFACE_WORDS.search(desc) else "shape", float(found.group("pct")))
            return
        self.tail.append(text[:500])

    def tick(self) -> None:
        if not self.own:
            took = time.monotonic() - self.began
            self.send("shape", min(ESTIMATE_CAP, 100 * took / self.expect_s))


def run_generator(words: list[str], image: Path, mesh: Path, workdir: Path, expect_s: float,
                  views: dict[str, Path] | None = None) -> dict:
    """Runs the generator in this process group (so the bridge's stop reaches it too), reading its output for
    progress. views (label: cut-out) fill the multi-view generator's {views}. Raises StepFailed when it fails or
    writes no mesh."""
    command = fill_generator(words, {"image": str(image), "mesh": str(mesh), "workdir": str(workdir)}, views)
    progress = Progress(expect_s)
    progress.send("shape", 0)
    try:
        proc = subprocess.Popen(command, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
    except OSError as e:
        raise StepFailed(f"The image-to-3D generator could not be started: {e}", 2) from None
    stop = threading.Event()

    def ticker() -> None:
        while not stop.wait(TICK_S):
            progress.tick()

    clock = threading.Thread(target=ticker, daemon=True)
    clock.start()
    assert proc.stdout
    fd = proc.stdout.fileno()
    buffer = b""
    exited: float | None = None
    try:
        while True:
            if not select.select([fd], [], [], 0.2)[0]:
                # a helper the generator left running can hold its output open: stop reading soon after it exits
                if proc.poll() is not None:
                    exited = exited or time.monotonic()
                    if time.monotonic() - exited > 2:
                        break
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            # tqdm redraws its bar with carriage returns, so both end a line
            *lines, buffer = re.split(rb"[\r\n]", buffer + chunk)
            buffer = buffer[-65536:]
            for line in lines:
                progress.line(line.decode("utf-8", "replace"))
        progress.line(buffer.decode("utf-8", "replace"))
        returncode = proc.wait()
    finally:
        stop.set()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
    took = round(time.monotonic() - progress.began, 1)
    if returncode != 0:
        how = f"was stopped by signal {-returncode}" if returncode < 0 else f"stopped with exit code {returncode}"
        raise StepFailed(f"The image-to-3D generator {how} after {took} s. Its last lines:\n{_tail(progress.tail)}".rstrip())
    if not mesh.is_file() or mesh.stat().st_size == 0:
        raise StepFailed(f"The image-to-3D generator finished but wrote no mesh to {mesh.name}. Its last lines:\n"
                         f"{_tail(progress.tail)}".rstrip())
    progress.send("surface", 100)
    return {"seconds": took, "mesh_bytes": mesh.stat().st_size, "own_progress": progress.own}


# ---------------------------------------------------------------- output


def write_glb(mesh: mo.Mesh, path: Path) -> None:
    """A binary glTF of the mesh by glTF's rules: metres, Y up (GKod works in millimetres with Z up)."""
    v = mesh.vertices[:, [0, 2, 1]] * np.array([1.0, 1.0, -1.0]) / 1000.0  # (x, y, z) -> (x, z, -y), a true turn
    positions = v.astype("<f4").tobytes()
    indices = mesh.faces.astype("<u4").tobytes()
    binary = positions + indices
    binary += b"\0" * (-len(binary) % 4)
    gltf = {
        "asset": {"version": "2.0", "generator": "GKod figurine engine"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "figurine"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(positions), "target": 34962},
            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(indices), "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3",
             "min": v.min(0).astype("<f4").tolist(), "max": v.max(0).astype("<f4").tolist()},
            {"bufferView": 1, "componentType": 5125, "count": int(mesh.faces.size), "type": "SCALAR"},
        ],
    }
    text = json.dumps(gltf, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    chunks = struct.pack("<I", len(text)) + b"JSON" + text + struct.pack("<I", len(binary)) + b"BIN\0" + binary
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks)


def parts_problem(made: dict, plate_faces: int) -> str | None:
    """Why a parts plate is not delivered, plainly, or None: a piece that is still not one closed solid as GKod reads
    it, or a plate far over its faces (a piece the rebuilds could not bring to its share), too heavy for the page."""
    if made.get("open"):
        return f"These pieces could not be made one closed solid: {', '.join(made['open'])}."
    faces = int(made.get("plate_faces") or 0)
    if faces > 1.5 * plate_faces:
        heavy = ", ".join(made.get("over_share") or []) or "its pieces"
        return (f"The plate came out at {faces:,} faces, too heavy for the page ({plate_faces:,} is the aim): {heavy} could "
                f"not be brought down to their share as one closed solid.")
    return None


def parts_summary(made: dict) -> dict:
    """What the page shows of a parts job: each piece (how it prints, its joints, whether GKod's check passes it, its
    plate), each joint as one line of the assembly (which pieces, peg, dowels or glue), what still sags. Plain values
    only: no paths."""
    plates = made.get("plates", [])
    plate_of = {name: k for k, plate in enumerate(plates, start=1) for name in plate.get("pieces", [])}
    pieces = []
    for e in made.get("parts", []):
        check = e.get("check") or {}
        pieces.append({"name": e["name"], "kind": e.get("kind"), "pose": e.get("pose"), "size_mm": e.get("size_mm"),
                       "passes": bool(check.get("overhang_ok", False) and e.get("closed")),
                       "sag_area_mm2": check.get("sag_area_mm2"), "joints": list(e.get("joints", [])),
                       "plate": plate_of.get(e["name"])})
    joints = []
    for cut in made.get("joints", []):
        for j in cut:
            entry = {"cut": int(j.get("cut", 0)) + 1, "kind": j.get("kind"), "pieces": list(j.get("pieces", []))}
            if j.get("kind") == "peg":
                entry.update(carrier=j.get("carrier"), peg_mm=round(2 * float(j.get("r", 0)), 1), key="key" in j)
            elif j.get("kind") == "dowels":
                entry.update(count=len(j.get("spots", [])), dowel_mm=round(2 * float(j.get("r", 0)), 1))
            joints.append(entry)
    return {"all_pass": bool(made.get("all_pass")), "pieces": pieces, "joints": joints, "plates": len(plates),
            "plate_faces": made.get("plate_faces"), "rebuilt": sorted(made.get("rebuilt", {})),
            "over_share": list(made.get("over_share", [])),
            "still_sagging": [{"name": e.get("name"), "sag_area_mm2": e.get("sag_area_mm2")}
                              for e in made.get("still_sagging", [])]}


def write_output(mesh: mo.Mesh, prepped: Path, output: Path) -> None:
    """The print-ready mesh at the output path, as a plain file: the STL as cli.prep wrote it, or a GLB."""
    if output.suffix.lower() == ".glb":
        write_glb(mesh, output)
    else:
        shutil.copyfile(prepped, output)


# ---------------------------------------------------------------- the job


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="engine.py", description="Picture to print-ready figurine mesh, for the GKod bridge.")
    p.add_argument("--input", type=Path, required=True, help="the picture (PNG or JPEG)")
    p.add_argument("--output", type=Path, required=True, help="the mesh to write: .stl or .glb")
    p.add_argument("--workdir", type=Path, default=None, help="scratch folder (default: a new temporary one)")
    p.add_argument("--mode", choices=["plinth", "flat", "parts"], default=None, help=f"default: {ENV['mode']}, else plinth")
    p.add_argument("--orient", choices=["auto", "upright"], default=None, help=f"default: {ENV['orient']}, else auto")
    p.add_argument("--height", type=float, default=None, help=f"mm; default: {ENV['height']}, else 95")
    p.add_argument("--faces", type=int, default=None,
                   help=f"about how many faces to keep (0: all); default: {ENV['faces']}, else {pp.FACE_TARGET}")
    p.add_argument("--views", nargs="*", default=[], metavar="LABEL=PICTURE",
                   help=f"up to 3 real pictures of the same subject from its {', '.join(VIEW_LABELS)} (the input is "
                        f"the front); they go to {ENV['generator_mv']}. None given: one picture, as before")
    return p


def run(args: argparse.Namespace, workdir: Path) -> dict:
    """The five steps. Returns the report; raises StepFailed."""
    output: Path = args.output
    if output.suffix.lower() not in (".stl", ".glb"):
        raise StepFailed("The output must end in .stl or .glb.", 2)
    if not args.input.is_file():
        raise StepFailed(f"The picture was not found: {args.input}", 2)
    mode = setting("mode", args.mode)
    orient = setting("orient", args.orient)
    up = setting("up")
    front = setting("front")
    height = setting("height", args.height)
    faces = setting("faces", args.faces)
    mesh_ext = setting("mesh_ext").lower().lstrip(".")
    expect_s = setting("expect_s")
    ink = setting("ink").lower()
    if ink not in ("off", "engrave"):
        raise StepFailed(f"{ENV['ink']} must be off or engrave, not {ink!r}.", 2)
    if mode not in ("plinth", "flat", "parts"):
        raise StepFailed(f"{ENV['mode']} must be plinth, flat or parts, not {mode!r}.", 2)
    if faces < 0:
        raise StepFailed("--faces must be 0 or more.", 2)
    if orient not in ("auto", "upright"):
        raise StepFailed(f"{ENV['orient']} must be auto or upright, not {orient!r}.", 2)
    if up not in ("auto", *pp.AXES):
        raise StepFailed(f"{ENV['up']} must be auto or one of {', '.join(pp.AXES)}, not {up!r}.", 2)
    if front not in ("keep", *pp.AXES):
        raise StepFailed(f"{ENV['front']} must be keep or one of {', '.join(pp.AXES)}, not {front!r}.", 2)
    if front != "keep" and up != "auto" and front.lstrip("-") == up.lstrip("-"):
        raise StepFailed(f"{ENV['front']} ({front}) must be square to {ENV['up']} ({up}).", 2)
    if mesh_ext not in MESH_TYPES:
        raise StepFailed(f"{ENV['mesh_ext']} must be one of {', '.join(MESH_TYPES)}, not {mesh_ext!r}.", 2)
    face_box = setting("face_box")
    try:
        cli.face_box(face_box)
    except ValueError as e:
        raise StepFailed(f"{ENV['face_box']}: {e}".replace("--face-box ", ""), 2) from None
    # checked before the slow steps start. One picture goes to the single-picture generator, as it always has; only
    # real extra views switch to the multi-view one (renders of a first guess were tried and made it worse)
    views = parse_views(args.views)
    if views:
        generator = multi_view_words(os.environ.get(ENV["generator_mv"]))
    else:
        generator = command_words(os.environ.get(ENV["generator"]), ENV["generator"], GENERATOR_FIELDS, ("image", "mesh"))
    times: dict[str, float] = {}
    settings = {"mode": mode, "orient": orient if mode == "flat" else "upright", "up": up, "front": front,
                "height_mm": height, "faces": faces, "mesh_type": mesh_ext, "ink": ink}
    plate_faces = setting("plate_faces")
    if plate_faces < 50_000:
        raise StepFailed(f"{ENV['plate_faces']} must be 50000 or more.", 2)
    if mode == "parts":
        settings["face_box"] = face_box
        settings["plate_faces"] = plate_faces
    report: dict = {"engine": "GKod figurine engine", "settings": settings,
                    "views": {"used": ["front", *views], "generator": ENV["generator_mv" if views else "generator"]}}

    began = time.monotonic()
    emit("cutout", 0)
    cutout_command = os.environ.get(ENV["cutout"], "").strip() or None
    image, report["cutout"] = make_cutout(args.input, workdir, cutout_command)
    view_cutouts: dict[str, Path] = {}
    for done, (label, picture) in enumerate(views.items(), 1):
        emit("cutout", 100 * done / (len(views) + 1))
        try:
            view_cutouts[label], info = make_cutout(picture, workdir, cutout_command, f"cutout-{label}")
        except StepFailed as e:
            raise StepFailed(f"The {label} view: {e}", e.code) from None
        report["views"].setdefault("cutouts", {})[label] = info
    emit("cutout", 100)
    times["cutout"] = time.monotonic() - began

    began = time.monotonic()
    raw = workdir / f"generated.{mesh_ext}"
    report["generator"] = run_generator(generator, image, raw, workdir, expect_s, view_cutouts or None)
    times["generator"] = time.monotonic() - began

    began = time.monotonic()
    emit("cleanup", 0)
    prepped = workdir / "print" / "figurine.stl"
    argv = ["prep", str(raw), "--height", f"{height:g}", "--mode", mode, f"--up={up}", "--faces", str(faces),
            "--out", str(prepped)]
    if front != "keep":
        argv.append(f"--front={front}")
    if mode == "flat" and orient == "auto":
        argv += ["--orient", "auto"]
    if mode == "parts":
        argv += ["--plate-faces", str(plate_faces)]
        if face_box:
            argv += ["--face-box", face_box]
    if ink != "off":  # the cut-out is what the generator saw, so its camera and its paint match the mesh
        argv += ["--ink", ink, "--ink-picture", str(image)]
    try:
        code, prep = cli.prep(cli._parser().parse_args(argv))
    except (ValueError, OSError, RuntimeError) as e:
        raise StepFailed(f"The generated mesh could not be made print-ready: {e}") from None
    if code == 2 or not prepped.is_file():
        raise StepFailed(f"The generated mesh could not be made print-ready: {prep.get('error', 'no mesh was written')}.")
    report["prep"] = prep
    if mode == "parts":  # the plate is the output; the pieces, how each prints and whether GKod's check passes it
        made = prep.get("parts_mode", {})
        problem = parts_problem(made, plate_faces)
        if problem:
            raise StepFailed(problem)
        report["parts"] = [{"name": e["name"], "pose": e.get("pose"), "size_mm": e.get("size_mm"),
                            "passes": bool((e.get("check") or {}).get("overhang_ok", False) and e.get("closed")),
                            "keel_mm3": e.get("keel_mm3", 0.0), "keel_flag": bool(e.get("keel_flag", False))}
                           for e in made.get("parts", [])]
        plan = made.get("plan", {})
        report["parts_plan"] = {"cuts": plan.get("cuts", []), "seams_through_face": plan.get("seams_through_face", 0),
                                "face": plan.get("face")}
        report["parts_summary"] = parts_summary(made)
        # the figure put together and with its cuts opened, beside the output, for the page's view switch
        for view in ("assembled", "exploded"):
            made_view = Path(made.get(f"{view}_stl", ""))
            if made_view.is_file():
                shutil.copyfile(made_view, output.with_name(f"{output.stem}-{view}.stl"))
    emit("cleanup", 100)
    times["cleanup"] = time.monotonic() - began

    began = time.monotonic()
    emit("check", 0)
    mesh = mo.weld(mo.read_triangles(prepped))
    if not mo.is_closed(mesh):
        raise StepFailed("The print-ready mesh is not a closed surface, so it would not slice.")
    check: dict
    try:
        found = gkodcheck.check(mesh)
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as e:
        check = {"error": str(e)[-500:]}
    else:
        if found is None:
            check = {"skipped": "GKod's checks need Node 22.18 or later and the repository's checks/src folder"}
        else:
            check = {k: found[0][k] for k in ("closed", "fits", "flat", "overhang_ok", "sag_area_mm2") if k in found[0]}
    tipping = prep.get("tipping")
    if tipping:  # plinth mode: does it stand on its plinth, and how far can it lean before it tips
        check["tipping"] = {k: tipping[k] for k in ("stands", "margin_mm", "needed_mm", "tipping_angle_deg",
                                                    "needed_angle_deg")}
    inked = prep.get("ink")
    if inked:
        report["ink"] = {k: inked[k] for k in ("applied", "skipped", "ink_area_mm2", "pupil_holes_mm", "faces_in",
                                               "faces_out", "depth_max_mm", "volume_change_mm3", "seconds") if k in inked}
        if "camera" in inked:
            report["ink"]["camera_iou"] = inked["camera"]["iou"]
    write_output(mesh, prepped, output)
    emit("check", 100)
    times["check"] = time.monotonic() - began
    report["check"] = check
    report["output"] = {"file": output.name, "format": output.suffix.lower().lstrip("."), "bytes": output.stat().st_size,
                        "faces": int(len(mesh.faces)), "closed": True,
                        "size_mm": [round(float(x), 1) for x in mesh.extents]}
    reduce_warning = prep.get("reduce", {}).get("warning")
    tipping = tipping or {}
    new, old = tipping.get("plinth_mm", {}), tipping.get("old_plinth_mm", {})
    report["warnings"] = [text for ok, text in (
        (prep.get("ok", False), "the print-ready layer's own checks did not all pass (see prep)"),
        (not reduce_warning, reduce_warning),
        (not inked or inked.get("applied"), f"the painted lines were not carved: {(inked or {}).get('skipped')}"),
        (not tipping.get("changed") or not tipping.get("stands"),
         f"the plinth was rebuilt under the centre of mass so the figure does not tip: {new.get('length')} x "
         f"{new.get('width')} mm, moved {tipping.get('moved_mm')} mm (it was {old.get('length')} x {old.get('width')} mm)"),
        (tipping.get("stands", True), f"it may tip over on its plinth: it tips at {tipping.get('tipping_angle_deg')} "
         f"degrees (its centre of mass {tipping.get('margin_mm')} mm inside the plinth's edge), and it needs "
         f"{tipping.get('needed_angle_deg')} degrees and {tipping.get('needed_mm')} mm"),
        (check.get("fits", True), "it does not fit the bed"),
        (check.get("flat", True), "it does not sit flat"),
        (check.get("overhang_ok", True), "some faces would sag without supports"),
    ) if not ok]
    report["ok"] = not report["warnings"]
    report["seconds"] = {k: round(v, 1) for k, v in times.items()}
    return report


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    own_workdir = args.workdir is None
    workdir = Path(tempfile.mkdtemp(prefix="gkod-figurine-")) if own_workdir else args.workdir
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        report = run(args, workdir)
    except StepFailed as e:
        print(f"figurine engine: {e}", file=sys.stderr, flush=True)
        return e.code
    finally:
        if own_workdir:
            shutil.rmtree(workdir, ignore_errors=True)
    args.output.with_suffix(".json").write_text(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
