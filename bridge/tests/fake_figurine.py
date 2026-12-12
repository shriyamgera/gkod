"""A stand-in for a figurine engine, started as:
fake_figurine.py <scenario.json> <record.jsonl> <input> <output> <workdir> [label=view ...].
It records how it was started (with a hash of the picture and of each view), prints the scenario's lines (numbers
are pauses, in seconds) and writes a small mesh, or whatever the scenario asks for. No model is run."""

import hashlib
import json
import os
import signal
import struct
import subprocess
import sys
import time

STEPS = ["STEP cutout 0", "STEP cutout 100", "STEP shape 50", "STEP shape 100", "STEP surface 100", "STEP cleanup 100", "STEP check 100"]


def stl_bytes(triangles: int = 2) -> bytes:
    """A binary STL of a few flat triangles."""
    body = b""
    for n in range(triangles):
        body += struct.pack("<12fH", 0, 0, 1, n, 0, 0, n + 1, 0, 0, n, 1, 0, 0)
    return b"fake figurine".ljust(80, b" ") + struct.pack("<I", triangles) + body


def glb_bytes() -> bytes:
    """The smallest GLB: the header and one JSON chunk."""
    data = json.dumps({"asset": {"version": "2.0"}}).encode()
    data += b" " * (-len(data) % 4)
    chunk = struct.pack("<I", len(data)) + b"JSON" + data
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


def record(path: str, entry: dict) -> None:
    with open(path, "a") as file:
        file.write(json.dumps(entry) + "\n")


def main() -> int:
    scenario_path, record_path, input_path, output_path, workdir = sys.argv[1:6]
    with open(scenario_path) as file:
        scenario = json.load(file)
    with open(input_path, "rb") as file:
        picture = file.read()
    views = {}
    for word in sys.argv[6:]:
        label, path = word.split("=", 1)
        with open(path, "rb") as file:
            views[label] = {"sha": hashlib.sha256(file.read()).hexdigest(), "mode": oct(os.stat(path).st_mode & 0o777)}
    record(
        record_path,
        {
            "argv": sys.argv[3:],
            "cwd": os.getcwd(),
            "pid": os.getpid(),
            "input_sha": hashlib.sha256(picture).hexdigest(),
            "workdir_is_dir": os.path.isdir(workdir),
            "views": views,
            # the job's settings, as the bridge hands them on (unset: the engine's own)
            "settings": {name: os.environ.get(name) for name in ("GKOD_FIGURINE_MODE", "GKOD_FIGURINE_INK", "GKOD_FIGURINE_HEIGHT")},
            "engine_name": os.environ.get("FAKE_ENGINE_NAME"),
        },
    )
    if scenario.get("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    for line in scenario.get("lines", STEPS):
        if isinstance(line, (int, float)):
            time.sleep(line)
            continue
        print(line, flush=True)
    if scenario.get("stderr"):
        print(scenario["stderr"], file=sys.stderr, flush=True)
    held = b""
    if scenario.get("hold_mb"):
        # bytes that are not zero, so the memory is really taken and shows in ps
        held = b"\x01" * (scenario["hold_mb"] * 1024 * 1024)
        record(record_path, {"holding": len(held)})
    if scenario.get("hang"):
        # a grandchild, like the helper processes a real engine starts, to show the whole tree is stopped
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        record(record_path, {"grandchild": child.pid})
        time.sleep(300)
    if scenario.get("linger"):
        # a helper process left running that keeps the engine's output pipe open after the engine exits
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        record(record_path, {"grandchild": child.pid})
    if "report" in scenario:
        # the engine's report beside the mesh, and for a parts job its two views
        with open(os.path.splitext(output_path)[0] + ".json", "w") as file:
            json.dump(scenario["report"], file)
    for view, triangles in scenario.get("views_out", {}).items():
        with open(f"{os.path.splitext(output_path)[0]}-{view}.stl", "wb") as file:
            file.write(stl_bytes(triangles))
    write = scenario.get("write", "stl")
    if write == "stl":
        with open(output_path, "wb") as file:
            file.write(stl_bytes())
    elif write == "glb":
        with open(output_path, "wb") as file:
            file.write(glb_bytes())
    elif write == "garbage":
        with open(output_path, "wb") as file:
            file.write(b"this is not a mesh at all" * 10)
    elif write == "symlink":
        os.symlink(scenario["target"], output_path)
    return scenario.get("exit", 0)


if __name__ == "__main__":
    sys.exit(main())
