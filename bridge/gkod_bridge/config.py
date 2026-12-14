import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO = BRIDGE_DIR.parent

HOST = "127.0.0.1"
PORT = 8765

# The only pages that may call the bridge: the public site and the local dev and preview servers.
ORIGINS = (
    "https://shriyamgera.github.io",
    "http://localhost:5173",
    "http://localhost:4173",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:4173",
)

PAIRING_HEADER = "x-gkod-pairing"
TIMEOUT_S = 300
MAX_IMAGE_BYTES = 4 * 1024 * 1024
# a 4 MB picture is about 5.6 MB as base64, plus the code and words
MAX_BODY_BYTES = 8 * 1024 * 1024
# POST /figurine may carry the main picture and up to 3 extra views, each up to 4 MB
FIGURINE_BODY_BYTES = 24 * 1024 * 1024
# job folders and their sessions are kept this long, so an edit can continue the session that made the part
KEEP_DAYS = 7

# Figurine jobs, picture to mesh (docs/figurine-bridge.md): the time limit and the memory guard, both settable
FIGURINE_TIMEOUT_S = 900
FIGURINE_MAX_MB = 10240
# a finished figurine job's folder is kept this long (or until the next job starts)
FIGURINE_KEEP_S = 3600

MCP_SERVER_NAME = "gkod"
MCP_TOOLS = ("list_examples", "compile_part", "check_part", "render_part", "preview_example")


def main_checkout(repo: Path = REPO) -> Path | None:
    """The main checkout, when this one is a linked git worktree (its .git is a file that points into the main
    checkout's .git folder). None for the main checkout itself."""
    try:
        text = (repo / ".git").read_text()
    except OSError:
        return None
    found = re.match(r"gitdir:\s*(.+)", text.strip())
    if not found:
        return None
    gitdir = (repo / found.group(1).strip()).resolve()
    try:
        common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
    except OSError:
        return None
    return common.parent if common.name == ".git" else None


def default_mcp_python() -> Path:
    """The GKod MCP server's Python: GKOD_MCP_PYTHON, else the virtualenv in this checkout's mcp/ folder, else (in a
    linked git worktree) the one in the main checkout, where the MCP server is set up."""
    chosen = os.environ.get("GKOD_MCP_PYTHON")
    if chosen:
        return Path(chosen).expanduser()
    here = REPO / "mcp" / ".venv" / "bin" / "python"
    main = main_checkout()
    if not here.is_file() and main and (main / "mcp" / ".venv" / "bin" / "python").is_file():
        return main / "mcp" / ".venv" / "bin" / "python"
    return here


def env_number(name: str, default: float) -> float:
    """A positive number from the environment, or default when it is not set."""
    text = os.environ.get(name, "").strip()
    if not text:
        return default
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name} must be a number, not {text!r}.") from None
    if value <= 0:
        raise ValueError(f"{name} must be more than 0.")
    return value


def default_pairing_file() -> Path:
    chosen = os.environ.get("GKOD_BRIDGE_PAIRING_FILE")
    return Path(chosen).expanduser() if chosen else BRIDGE_DIR / ".pairing"


def default_work_root() -> Path:
    """Job folders go in the system temp folder, never inside the repository."""
    chosen = os.environ.get("GKOD_BRIDGE_WORK")
    root = Path(chosen).expanduser() if chosen else Path(tempfile.gettempdir()) / "gkod-bridge"
    root = root.resolve()
    if root == REPO or REPO in root.parents:
        raise ValueError(f"The bridge's job folder must be outside the repository, not {root}.")
    return root


@dataclass
class Settings:
    pairing_code: str
    port: int = PORT
    origins: tuple[str, ...] = ORIGINS
    timeout_s: float = TIMEOUT_S
    # the claude command: GKOD_CLAUDE, else found on the PATH or in the usual install folders
    claude_path: str | None = field(default_factory=lambda: os.environ.get("GKOD_CLAUDE"))
    mcp_python: Path = field(default_factory=default_mcp_python)
    work_root: Path = field(default_factory=default_work_root)
    # seconds a started job waits for the page to start reading its events
    attach_timeout_s: float = 10
    # seconds between keep-alive comments on the event stream
    heartbeat_s: float = 15
    # seconds between SIGTERM and SIGKILL when a job is stopped
    kill_grace_s: float = 3
    # one line per finished job in the terminal
    log: bool = False
    # the figurine engine's command line, with {input}, {output} and {workdir} filled in for each job
    figurine_command: str | None = field(default_factory=lambda: os.environ.get("FIGURINE_COMMAND") or None)
    # the owner-only engine (Hunyuan3D-2), a second command of the same kind; FIGURINE_COMMAND is the public engine
    # (TRELLIS.2). A job asks for one by name; without this, only FIGURINE_COMMAND runs
    figurine_command_hunyuan: str | None = field(default_factory=lambda: os.environ.get("FIGURINE_COMMAND_HUNYUAN") or None)
    figurine_timeout_s: float = field(default_factory=lambda: env_number("GKOD_FIGURINE_TIMEOUT", FIGURINE_TIMEOUT_S))
    # the most memory, in MB, the engine's whole process group may hold
    figurine_max_mb: float = field(default_factory=lambda: env_number("GKOD_FIGURINE_MAX_MB", FIGURINE_MAX_MB))
    # seconds between memory readings of a running figurine job
    figurine_poll_s: float = 1
    figurine_keep_s: float = FIGURINE_KEEP_S
