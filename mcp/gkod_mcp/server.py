"""GKod's MCP server: compile, check and look at 3D-printable parts written as OpenSCAD with named sizes, and ask
GKod's own fine-tuned model to write one (make_part, through the GKod API on this machine)."""

import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import Image, MCPServer
from pydantic import Field, WithJsonSchema

from gkod_mcp.examples import example_source, examples
from gkod_mcp.node import GkodError, run_gkod, site_words
from gkod_mcp.paths import REPO, out_dir

VIEWS = ("iso", "front", "side", "top")
# the printers gkod check knows (tools/src/printers.ts); the Kobra 2 Neo is the owner's
PRINTERS = ("kobra2neo", "p1s", "a1", "ender3v2", "mk4")
# The schema lists the choices, but the tools check the values themselves, so a wrong one gets a plain message.
View = Annotated[str, Field(json_schema_extra={"enum": list(VIEWS)})]
Printer = Annotated[str, Field(json_schema_extra={"enum": list(PRINTERS)})]
Sizes = Annotated[
    dict[str, Any] | None,
    WithJsonSchema({"anyOf": [{"type": "object", "additionalProperties": {"type": "number"}}, {"type": "null"}]}),
]

# A compile stops itself after 10 s; these limits also cover starting Node and loading the compiler.
COMPILE_SECONDS = 40
CHECK_SECONDS = 30
RENDER_SECONDS = 60
PICTURE_PX = 900
# The GKod API with our model behind POST /make (api/README.md); the API itself waits up to 180 s for the model.
API_URL = os.environ.get("GKOD_API_URL", "http://127.0.0.1:8000").rstrip("/")
MAKE_SECONDS = 200
MAX_REQUEST = 2000
FENCE = re.compile(r"^[ \t]*```[ \t]*(openscad|scad)?[ \t]*\n(.*?)(?:^[ \t]*```[ \t]*$|\Z)", re.S | re.M | re.I)
NAME = re.compile(r"^[A-Za-z_]\w*$")

server = MCPServer(
    "gkod",
    instructions=(
        "GKod makes 3D-printable parts as OpenSCAD code with named sizes: top-level numbers with a range, "
        "such as `width = 80; // [50:1:160]`. preview_example shows a built-in part; compile_part, check_part "
        "and render_part work on any code. The checks test that the part is closed, fits the printer bed, sits "
        "flat and has no overhang steeper than 45 degrees that would sag. Pictures show the part on a 10 mm bed "
        "grid (coarser for a part far too big to print) with its size in mm; faces that would sag are orange. minkowski() and text() are not supported: "
        "round corners with hull(). The default printer is an Anycubic Kobra 2 Neo (220 x 220 x 250 mm). "
        "make_part asks GKod's own fine-tuned model for a part; it needs the GKod API and its model server running. "
        "search_parts finds training parts like a request in the GKod API's parts library, with their code."
    ),
)


def _pick(value: str, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise GkodError(f"There is no {what} called {value!r}. {what.capitalize()}s: {', '.join(allowed)}.")
    return value


def _finite(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _defines(sizes: dict[str, Any] | None) -> list[str]:
    args = []
    for name, value in (sizes or {}).items():
        if not NAME.match(name) or not _finite(value):
            shown = repr(value) if len(repr(value)) <= 40 else repr(value)[:37] + "..."
            raise GkodError(f'Sizes take a name and a number, like {{"width": 80}}; "{name}": {shown} is not one.')
        args += ["-D", f"{name}={value!r}"]
    return args


def _compile(code: str, sizes: dict[str, Any] | None, stem: str = "part") -> dict[str, Any]:
    defines = _defines(sizes)
    key = hashlib.sha256(json.dumps([code, sizes or {}], sort_keys=True).encode()).hexdigest()[:12]
    folder = out_dir()
    scad, stl = folder / f"{stem}-{key}.scad", folder / f"{stem}-{key}.stl"
    scad.write_text(code)
    result = run_gkod(["compile", str(scad), "-o", str(stl), *defines], COMPILE_SECONDS)
    return {
        "ok": result["ok"],
        "stl_path": str(stl) if result["ok"] else None,
        "params": result["params"],
        "error": result["error"],
        "log_tail": result["log"][-10:],
        "ms": result["ms"],
        "triangles": result["triangles"],
    }


def _mm(values: list[float]) -> str:
    return " x ".join(f"{round(v, 1):g}" for v in values)


def _stl_file(stl_path: str) -> Path:
    """The STL to read: relative paths start at the repo, symlinks are followed, and it must be inside the repo or the output folder."""
    path = (REPO / Path(stl_path).expanduser()).resolve()
    folder = out_dir()
    if path.suffix.lower() != ".stl" or not (path.is_relative_to(REPO) or path.is_relative_to(folder)):
        raise GkodError(f"Give an STL file inside the GKod repo or its output folder ({folder}); {stl_path} is not one.")
    if not path.is_file():
        raise GkodError(f"There is no STL file at {stl_path}.")
    return path


def _check(stl_path: str, printer: str) -> dict[str, Any]:
    path = _stl_file(stl_path)
    report = run_gkod(["check", str(path), "--printer", printer], CHECK_SECONDS)
    size = [round(v, 1) for v in report["stats"]["size"]]
    checks = []
    for result in report["results"]:
        kept = {k: v for k, v in result.items() if k != "triangles"}
        if "at" in kept:
            kept["at"] = [round(v, 1) for v in kept["at"]]
        checks.append(kept)
    lines = [
        f"{'Ready to print' if report['ok'] else 'Needs changes'} on the {report['printerName']}: "
        f"{_mm(size)} mm, {report['stats']['triangles']} triangles."
    ]
    for result in checks:
        if result["ok"]:
            lines.append(f"- pass: {result['title']}")
        else:
            fix = f" Fix: {result['fix']}" if result.get("fix") else ""
            lines.append(f"- FAIL: {result['title']}. {result['detail']}{fix}")
    bed = report["bed"]
    return {
        "ready": report["ok"],
        "summary": "\n".join(lines),
        "printer": report["printerName"],
        "bed_mm": [bed["x"], bed["y"], bed["z"]],
        "size_mm": size,
        "triangles": report["stats"]["triangles"],
        "checks": checks,
        "stl_path": str(path),
    }


def _render(stl_path: str, view: str, mark_overhangs: bool) -> tuple[Path, dict[str, Any]]:
    png = out_dir() / f"{Path(stl_path).stem}-{view}.png"
    args = ["render", stl_path, "-o", str(png), "--view", view, "--size", str(PICTURE_PX)]
    if mark_overhangs:
        args.append("--mark-overhangs")
    result = run_gkod(args, RENDER_SECONDS)
    if not result.get("ok") or not png.is_file():
        raise GkodError(f"The picture could not be drawn: {result.get('error') or 'gkod render wrote no PNG'}")
    return png, result


def _one_line(report: dict[str, Any], view: str, mark_overhangs: bool, grid: float = 10) -> str:
    failed = [check for check in report["checks"] if not check["ok"]]
    if failed:
        verdict = "needs changes: " + " ".join(f"{check['title']}: {check['detail']}" for check in failed)
    else:
        verdict = f"ready to print on the {report['printer']}."
    marked = mark_overhangs and any(check["id"] == "overhang" for check in failed)
    return (
        f"{view} view, {_mm(report['size_mm'])} mm, {report['triangles']} triangles, {verdict}"
        f"{' Orange shows where it would sag.' if marked else ''}"
        f"{f' The grid lines are {grid:g} mm apart.' if grid != 10 else ''}"
    )


@server.tool()
def list_examples() -> list[dict[str, Any]]:
    """The built-in example parts, each with its named sizes (value, range and caption) and the path of its code."""
    return list(examples().values())


@server.tool()
def compile_part(code: str, sizes: Sizes = None) -> dict[str, Any]:
    """Compiles OpenSCAD code to an STL file with the same compiler, flags and 10 second limit as the GKod site.

    sizes overrides named sizes without editing the code, e.g. {"width": 100}. Returns ok, stl_path, the part's
    named sizes (params), a plain error with its line number when it fails, the last log lines and the time in ms.
    """
    return _compile(code, sizes)


@server.tool()
def check_part(stl_path: str, printer: Printer = "kobra2neo") -> dict[str, Any]:
    """Runs GKod's print checks on an STL file: closed, fits the printer, sits flat, no steep overhangs.

    stl_path is an STL file inside the GKod repo (relative paths start there) or its output folder, such as one
    from compile_part. Returns the report in plain words (summary) and as JSON (checks), with a fix for each failed check.
    """
    return _check(stl_path, _pick(printer, PRINTERS, "printer"))


@server.tool(structured_output=False)
def render_part(
    code: str | None = None,
    stl_path: str | None = None,
    view: View = "iso",
    mark_overhangs: bool = True,
    sizes: Sizes = None,
    printer: Printer = "kobra2neo",
) -> list[Image | str]:
    """Draws a part as a PNG picture to look at, from OpenSCAD code (compiled first, with optional sizes) or an STL file.

    stl_path, like check_part's, is an STL inside the GKod repo or its output folder.

    The part sits on a 10 mm bed grid with its size in mm in the corner. With mark_overhangs, faces that would sag
    are orange (seen through the part when they are underneath). Also returns a one-line summary: size, triangles,
    and ready to print or what to fix.
    """
    _pick(view, VIEWS, "view")
    _pick(printer, PRINTERS, "printer")
    if (code is None) == (stl_path is None):
        raise GkodError("Give either code or stl_path, not both or neither.")
    if code is not None:
        compiled = _compile(code, sizes)
        if not compiled["ok"]:
            raise GkodError(f"The code did not compile: {compiled['error']}")
        stl_path = compiled["stl_path"]
    elif sizes:
        raise GkodError("sizes only work with code; an STL file has its sizes fixed.")
    report = _check(stl_path, printer)
    png, drawn = _render(report["stl_path"], view, mark_overhangs)
    text = f"{_one_line(report, view, mark_overhangs, drawn.get('grid', 10))}\nSTL: {report['stl_path']}\nPicture: {png}"
    return [Image(data=png.read_bytes(), format="png"), text]


def _ask_model(request: str) -> dict[str, Any]:
    """Our model's answer for a request, through the GKod API's /make, with the site's own words."""
    words = site_words(request)
    body = json.dumps(words).encode()
    call = urllib.request.Request(f"{API_URL}/make", data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(call, timeout=MAKE_SECONDS) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            said = json.loads(error.read()).get("error")
        except (ValueError, AttributeError):
            said = None
        raise GkodError(f"The GKod API answered {error.code}: {said or 'no message'}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        raise GkodError(f"The GKod API is not answering at {API_URL}. Start it, and our model's server with "
                        "ml/scripts/serve-model.sh (see api/README.md).") from None
    except ValueError:
        raise GkodError("The GKod API sent an answer that is not JSON.") from None


def _code_in(text: str) -> str | None:
    """The first OpenSCAD block in an answer (or the first block with no language), like the site reads it."""
    blocks = [(m.group(1) or "", m.group(2)) for m in FENCE.finditer(text)]
    picked = next((code for tag, code in blocks if tag), None) or next((code for tag, code in blocks if not tag), None)
    return picked.strip() + "\n" if picked and picked.strip() else None


@server.tool(structured_output=False)
def make_part(request: str, view: View = "iso", printer: Printer = "kobra2neo") -> list[Image | str]:
    """Asks GKod's own fine-tuned model (Qwen2.5-Coder-1.5B with GKod's LoRA adapter) for a part, then compiles,
    checks and draws what it wrote.

    request is the part in plain words, like "a wall hook for a 20 mm towel rail". It goes to the GKod API's /make on
    this machine with the site's own prompt, so the model gets what it was trained and scored on. Needs the API and
    its model server running (see api/README.md). The answer is checked, never trusted: the picture and the report say
    whether it compiled and is ready to print. Returns the picture (when it compiled), the report, which model wrote
    it and how long it took, and the code.
    """
    _pick(view, VIEWS, "view")
    _pick(printer, PRINTERS, "printer")
    request = request.strip()
    if not request or len(request) > MAX_REQUEST:
        raise GkodError(f"Describe the part in 1 to {MAX_REQUEST} characters.")
    answer = _ask_model(request)
    text, model = answer.get("text"), answer.get("model", "gkod")
    code = _code_in(text) if isinstance(text, str) else None
    took = f"{model} answered in {answer.get('ms', 0) / 1000:.1f} s."
    if code is None:
        return [f"{took} Its answer had no OpenSCAD code:\n{(text or '')[:2000]}"]
    compiled = _compile(code, None, stem="made")
    if not compiled["ok"]:
        return [f"{took} Its code did not compile: {compiled['error']}\n\nCode:\n{code}"]
    report = _check(compiled["stl_path"], printer)
    png, drawn = _render(compiled["stl_path"], view, mark_overhangs=True)
    sizes = "\n".join(f"- {p['name']} = {p['value']:g} ({p.get('caption', 'no caption')}; {p['min']:g} to {p['max']:g})"
                      for p in compiled["params"]) or "none"
    text_out = (
        f"{took} Compiled in {compiled['ms']} ms.\n{_one_line(report, view, True, drawn.get('grid', 10))}\n\n"
        f"Named sizes:\n{sizes}\n\n{report['summary']}\n\nSTL: {compiled['stl_path']}\nPicture: {png}\n\nCode:\n{code}"
    )
    return [Image(data=png.read_bytes(), format="png"), text_out]


@server.tool()
def search_parts(request: str, k: int = 3, family: str | None = None, with_code: bool = True) -> dict[str, Any]:
    """Finds the parts in GKod's training library whose requests are closest in meaning to a request, closest first.

    Uses the GKod API's /search on this machine (BAAI/bge-small-en-v1.5 embeddings in PostgreSQL with pgvector). Only
    training parts are searched. k is 1 to 20; family limits it to one family (for example "hook"); with_code also
    gives each part's OpenSCAD code, a worked example to start from. Returns each part's id, family, request,
    similarity (cosine, -1 to 1) and, with with_code, its code.
    """
    request = request.strip()
    if not request or len(request) > 500:
        raise GkodError("Describe the part in 1 to 500 characters.")
    if not 1 <= k <= 20:
        raise GkodError("k is 1 to 20.")
    query = urllib.parse.urlencode({"q": request, "k": k, "code": "true" if with_code else "false", **({"family": family} if family else {})})
    try:
        with urllib.request.urlopen(f"{API_URL}/search?{query}", timeout=60) as response:
            found = json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            said = json.loads(error.read()).get("error")
        except (ValueError, AttributeError):
            said = None
        raise GkodError(f"The GKod API answered {error.code}: {said or 'no message'}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        raise GkodError(f"The GKod API is not answering at {API_URL}. Start it (see api/README.md).") from None
    keep = ("id", "family", "request", "similarity") + (("code",) if with_code else ())
    return {"query": found.get("query"), "model": found.get("model"), "parts": [{k2: item.get(k2) for k2 in keep} for item in found.get("items", [])]}


@server.tool(structured_output=False)
def preview_example(name: str, view: View = "iso", printer: Printer = "kobra2neo") -> list[Image | str]:
    """Compiles, checks and draws one of the built-in examples (see list_examples) in one call.

    Returns the picture, the named sizes, the check report in plain words, the file paths and the code.
    """
    _pick(view, VIEWS, "view")
    _pick(printer, PRINTERS, "printer")
    try:
        source = example_source(name)
    except KeyError:
        raise GkodError(f"There is no example called {name!r}. Examples: {', '.join(examples())}.") from None
    compiled = _compile(source, None, stem=name)
    if not compiled["ok"]:
        raise GkodError(f"The example did not compile: {compiled['error']}")
    report = _check(compiled["stl_path"], printer)
    png, _ = _render(compiled["stl_path"], view, mark_overhangs=True)
    info = examples()[name]
    sizes = "\n".join(
        f"- {p['name']} = {p['value']:g} ({p.get('caption', 'no caption')}; {p['min']:g} to {p['max']:g})"
        for p in compiled["params"]
    )
    text = (
        f"{info['title']}: {info['about']}\n"
        f"Compiled in {compiled['ms']} ms.\n\nNamed sizes:\n{sizes}\n\n{report['summary']}\n\n"
        f"STL: {compiled['stl_path']}\nPicture: {png}\n\nCode ({info['path']}):\n{source}"
    )
    return [Image(data=png.read_bytes(), format="png"), text]
