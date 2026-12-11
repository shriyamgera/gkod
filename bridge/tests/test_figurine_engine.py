"""A figurine job end to end through the bridge with the real engine (ml/figurine/engine.py) as FIGURINE_COMMAND
and a fake image-to-3D generator behind it: the steps, a closed mesh, and a plain failure. No model is run.
Needs the ml Python (GKOD_ML_PYTHON, else ml/.venv here or in the main checkout); skipped without it."""

import base64
import json
import os
import shlex
import struct
import subprocess
import time
import zlib
from pathlib import Path

import pytest
from conftest import CODE

from gkod_bridge.config import REPO, main_checkout

PAIRED = {"X-GKod-Pairing": CODE}
ENGINE = REPO / "ml" / "figurine" / "engine.py"
FAKE = REPO / "ml" / "figurine" / "tests" / "fake_generator.py"


def ml_python() -> str | None:
    """The ml virtualenv's Python, when it has what the engine needs."""
    chosen = os.environ.get("GKOD_ML_PYTHON")
    here = REPO / "ml" / ".venv" / "bin" / "python"
    main = main_checkout()
    for path in [Path(chosen) if chosen else None, here, main / "ml" / ".venv" / "bin" / "python" if main else None]:
        if path and path.is_file():
            if subprocess.run([str(path), "-c", "import numpy, scipy, PIL"], capture_output=True).returncode == 0:
                return str(path)
    return None


PYTHON = ml_python()
pytestmark = pytest.mark.skipif(PYTHON is None, reason="no ml Python with numpy, scipy and Pillow")


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def clear_png(side: int = 96) -> bytes:
    """An RGBA PNG: a solid square in the middle of a clear background."""
    rows = b""
    for y in range(side):
        row = b"".join(b"\xc8\x3c\x3c\xff" if side // 4 <= x < 3 * side // 4 and side // 8 <= y < 7 * side // 8 else b"\0\0\0\0"
                       for x in range(side))
        rows += b"\0" + row
    ihdr = struct.pack(">IIBBBBB", side, side, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b"")


def closed_stl(data: bytes) -> bool:
    """A binary STL whose corners join up: every edge used once each way."""
    (count,) = struct.unpack("<I", data[80:84])
    assert len(data) == 84 + 50 * count
    edges: dict[tuple, int] = {}
    for i in range(count):
        corners = struct.unpack("<9f", data[84 + 50 * i + 12 : 84 + 50 * i + 48])
        points = [corners[0:3], corners[3:6], corners[6:9]]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            edges[(points[a], points[b])] = edges.get((points[a], points[b]), 0) + 1
    return all(n == 1 and edges.get((b, a)) == 1 for (a, b), n in edges.items())


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A small closed figure for the fake generator to hand back, made by the print-ready layer's own test shape."""
    path = tmp_path / "source.stl"
    code = ("import sys; from figurine import meshops as mo; from figurine.tests.test_printprep import snowman; "
            "mo.write_stl(snowman(), sys.argv[1])")
    subprocess.run([PYTHON, "-c", code, str(path)], cwd=REPO / "ml", check=True)
    return path


def use_engine(bridge, monkeypatch, source: Path, how: str, mv: str | None = None) -> None:
    """The real engine behind the bridge with the fake generator; with mv, a fake multi-view generator too and a
    place for views in FIGURINE_COMMAND."""
    for name in [k for k in os.environ if k.startswith("GKOD_FIGURINE_") and k not in ("GKOD_FIGURINE_TIMEOUT", "GKOD_FIGURINE_MAX_MB")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GKOD_FIGURINE_GENERATOR", shlex.join([PYTHON, str(FAKE), how, str(source)]) + " {image} {mesh}")
    monkeypatch.setenv("GKOD_FIGURINE_UP", "z")
    bridge.settings.figurine_command = shlex.join([PYTHON, str(ENGINE)]) + " --input {input} --output {output} --workdir {workdir}"
    if mv:
        monkeypatch.setenv("GKOD_FIGURINE_GENERATOR_MV", shlex.join([PYTHON, str(FAKE), mv, str(source)]) + " {image} {mesh} {views}")
        bridge.settings.figurine_command += " --views {views}"
    bridge.settings.figurine_timeout_s = 120


def wait_ended(client, job_id: str) -> dict:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = client.get(f"/figurine/{job_id}").json()
        if status["state"] != "running":
            return status
        time.sleep(0.1)
    raise AssertionError("the figurine job did not end")


def test_a_picture_becomes_a_closed_print_ready_mesh(bridge, monkeypatch, source):
    use_engine(bridge, monkeypatch, source, "bars")
    with bridge.client(**PAIRED) as client:
        assert client.get("/health").json()["figurine_ready"] is True
        started = client.post("/figurine", json={"image": base64.b64encode(clear_png()).decode()})
        assert started.status_code == 202, started.text
        job_id = started.json()["job_id"]
        done = wait_ended(client, job_id)
        assert done["state"] == "done", done
        assert done["pct"] == 100 and [s["pct"] for s in done["steps"]] == [100] * 5
        mesh = client.get(f"/figurine/{job_id}/result")
    assert mesh.status_code == 200 and mesh.headers["content-type"] == "model/stl"
    assert closed_stl(mesh.content)
    # the engine's report sits beside the mesh in the job folder
    assert (bridge.settings.work_root / f"figurine-{job_id}" / "result.json").is_file()


def test_a_failing_generator_fails_the_job_plainly(bridge, monkeypatch, source, capsys):
    use_engine(bridge, monkeypatch, source, "fail")
    bridge.settings.log = True
    with bridge.client(**PAIRED) as client:
        started = client.post("/figurine", json={"image": base64.b64encode(clear_png()).decode()})
        job_id = started.json()["job_id"]
        failed = wait_ended(client, job_id)
    assert failed["state"] == "failed" and failed["error"]["problem"] == "engine-failed"
    assert failed["steps"][0]["pct"] == 100 and failed["pct"] < 100
    # the owner sees why in the bridge's terminal; the page does not
    printed = capsys.readouterr().out
    assert "exit code 3" in printed and "MPS backend out of memory" in printed
    assert "MPS" not in failed["error"]["message"]
    assert not (bridge.settings.work_root / f"figurine-{job_id}").exists()


def test_extra_views_go_through_the_engine_to_the_multi_view_generator(bridge, monkeypatch, source):
    # one picture still goes to the single-picture generator ("bars"); views go to the multi-view one ("own")
    use_engine(bridge, monkeypatch, source, "bars", mv="own")
    b64 = lambda raw: base64.b64encode(raw).decode()  # noqa: E731
    with bridge.client(**PAIRED) as client:
        assert client.get("/health").json()["figurine_views"] is True
        alone = client.post("/figurine", json={"image": b64(clear_png())}).json()["job_id"]
        assert wait_ended(client, alone)["state"] == "done"
        folder = bridge.settings.work_root / f"figurine-{alone}"
        report = json.loads((folder / "result.json").read_text())
        assert report["views"] == {"used": ["front"], "generator": "GKOD_FIGURINE_GENERATOR"}
        call = json.loads((folder / "work" / "generated.call.json").read_text())
        assert call["argv"] == [str(folder / "work" / "cutout.png"), str(folder / "work" / "generated.stl")]

        views = [{"label": "right", "image": b64(clear_png(80))}, {"label": "back", "image": b64(clear_png(120))}]
        started = client.post("/figurine", json={"image": b64(clear_png()), "views": views})
        assert started.status_code == 202, started.text
        job_id = started.json()["job_id"]
        done = wait_ended(client, job_id)
        assert done["state"] == "done", done
        assert done["pct"] == 100 and [s["pct"] for s in done["steps"]] == [100] * 5
        mesh = client.get(f"/figurine/{job_id}/result")
    assert closed_stl(mesh.content)
    folder = bridge.settings.work_root / f"figurine-{job_id}"
    report = json.loads((folder / "result.json").read_text())
    assert report["views"]["used"] == ["front", "back", "right"]
    assert report["views"]["generator"] == "GKOD_FIGURINE_GENERATOR_MV"
    assert {label: info["cutout_size"][0] == info["cutout_size"][1] for label, info in report["views"]["cutouts"].items()} == {
        "back": True,
        "right": True,
    }
    work = folder / "work"
    call = json.loads((work / "generated.call.json").read_text())
    assert call["argv"] == [str(work / "cutout.png"), str(work / "generated.stl"), f"back={work / 'cutout-back.png'}", f"right={work / 'cutout-right.png'}"]
