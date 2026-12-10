"""The figurine engine with a fake generator: picture to closed print-ready mesh and report, progress the bridge's own
parser reads, a GLB the bridge accepts, and plain failures. No model is run."""

import json
import os
import shlex
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from .. import cutout
from .. import meshops as mo
from ..engine import Progress, write_glb
from .test_printprep import fine_sphere, lean_of_top, leaning, snowman

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "engine.py"
FAKE = HERE / "fake_generator.py"
BRIDGE = HERE.parents[2] / "bridge"
sys.path.insert(0, str(BRIDGE))

from gkod_bridge.config import Settings  # noqa: E402
from gkod_bridge.figurine import STEP_NAMES, FigurineJob, FigurineRunner, output_problem  # noqa: E402


def picture(path: Path, clear: bool = True) -> Path:
    """A red figure on a clear (or white) background."""
    image = Image.new("RGBA", (160, 160), (0, 0, 0, 0) if clear else (255, 255, 255, 255))
    ImageDraw.Draw(image).ellipse((40, 20, 120, 150), fill=(200, 60, 60, 255))
    image.save(path) if clear else image.convert("RGB").save(path)
    return path


def lying_snowman(path: Path, shape: mo.Mesh | None = None) -> Path:
    """The snowman (or another shape) with Y up, as Hunyuan3D-2 writes its meshes."""
    m = snowman() if shape is None else shape
    v = m.vertices[:, [0, 2, 1]] * [1, 1, -1]
    mo.write_stl(mo.Mesh(v, m.faces), path)
    return path


def run_engine(tmp_path: Path, how: str = "bars", output: str = "result.stl", clear: bool = True,
               env: dict | None = None, args: tuple = (), shape: mo.Mesh | None = None) -> tuple[subprocess.CompletedProcess, Path]:
    """The engine as the bridge starts it: its own script, a job folder with a space in its path, a work folder."""
    job = tmp_path / "figurine job"
    (job / "work").mkdir(parents=True, exist_ok=True)
    source = lying_snowman(tmp_path / "source.stl", shape)
    image = picture(job / ("input.png" if clear else "input.jpg"), clear)
    settings = {k: v for k, v in os.environ.items() if not k.startswith("GKOD_FIGURINE_")}
    settings["GKOD_FIGURINE_GENERATOR"] = shlex.join([sys.executable, str(FAKE), how, str(source)]) + " {image} {mesh}"
    settings["GKOD_FIGURINE_UP"] = "y"
    settings.update(env or {})
    settings = {k: v for k, v in settings.items() if v is not None}
    done = subprocess.run([sys.executable, str(ENGINE), "--input", str(image), "--output", str(job / output),
                           "--workdir", str(job / "work"), *args],
                          cwd=job / "work", env=settings, capture_output=True, text=True, timeout=300)
    return done, job / output


def bridge_job(tmp_path: Path, lines: list[str]) -> FigurineJob:
    """A bridge job fed the engine's output lines, through the bridge's own parser."""
    runner = FigurineRunner(Settings(pairing_code="test", work_root=tmp_path / "bridge-work"))
    job = FigurineJob(runner, ["engine"], b"", "image/png", "stl")
    for line in lines:
        job.feed(line + "\n")
    return job


def com_height(mesh: mo.Mesh) -> float:
    """How high the centre of mass is, as a share of the height: the snowman's big body keeps it low when upright."""
    return float((mesh.center_mass()[2] - mesh.vertices[:, 2].min()) / mesh.extents[2])


def test_picture_to_closed_mesh_and_report(tmp_path):
    done, out = run_engine(tmp_path)
    assert done.returncode == 0, done.stderr
    mesh = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(mesh)
    assert mesh.extents[2] == pytest.approx(95, abs=0.01)
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["ok"] and report["warnings"] == []
    assert report["cutout"]["how"].startswith("kept")
    assert report["generator"]["own_progress"] is True
    # by default it stands upright on a plinth, for display: the Y-up mesh turned Z up, never laid down
    assert report["settings"]["mode"] == "plinth" and report["settings"]["orient"] == "upright"
    assert report["prep"]["stand_up"]["mode"] == "plinth" and report["prep"]["stand_up"]["up"] == "y"
    assert report["settings"]["front"] == "keep" and "front" not in report["prep"]["stand_up"]
    assert "orient" not in report["prep"] and report["prep"]["stand_up"]["plinth_mm"]["thickness"] == 3.0
    assert com_height(mesh) < 0.45
    # a light mesh is kept as it is
    assert report["settings"]["faces"] == 300000 and not report["prep"]["reduce"]["reduced"]
    assert report["output"]["closed"] and report["output"]["format"] == "stl"
    if report["check"].get("skipped") is None:
        assert report["check"]["closed"] and report["check"]["fits"]
    # the bridge accepts the file as it is
    assert output_problem(out, out.parent, "stl") is None


def test_every_output_line_is_progress_the_bridge_reads(tmp_path):
    done, _ = run_engine(tmp_path)
    lines = done.stdout.splitlines()
    assert lines and all(line.startswith("STEP ") for line in lines)
    names = [line.split()[1] for line in lines]
    # each step appears, in order
    assert [n for i, n in enumerate(names) if n not in names[:i]] == list(STEP_NAMES)
    job = bridge_job(tmp_path, lines)
    assert job.pct == 100 and all(pct == 100 for pct in job.step_pct.values())
    # the generator's bars came through as shape and surface progress along the way
    assert "STEP shape 40" in lines and "STEP surface 50" in lines


def test_the_plinth_stands_it_the_way_the_up_axis_says(tmp_path):
    # the same mesh with GKOD_FIGURINE_UP=-y stands on its head: the plinth never turns it on its own
    done, out = run_engine(tmp_path, env={"GKOD_FIGURINE_UP": "-y"})
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["prep"]["stand_up"]["up"] == "-y"
    assert com_height(mo.weld(mo.read_triangles(out))) > 0.5


def test_the_front_axis_is_turned_to_face_the_front_view(tmp_path):
    # the generator's mesh is Y up with its top leaning towards +x, the side the picture shows (as the TRELLIS.2
    # wrapper writes it, facing +x); the plinth turns that side to -y, which the front view and the site's viewer face
    done, out = run_engine(tmp_path, env={"GKOD_FIGURINE_FRONT": "x"}, shape=leaning(mo.capsule(5, 30), 0.3))
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["settings"]["front"] == "x" and report["prep"]["stand_up"]["front"] == "x"
    lean = lean_of_top(mo.weld(mo.read_triangles(out)), above=3.0)  # above the 3 mm plinth
    assert lean[1] < -10 and abs(lean[0]) < 0.5


def test_flat_mode_still_lays_it_in_its_best_print_pose(tmp_path):
    done, out = run_engine(tmp_path, env={"GKOD_FIGURINE_MODE": "flat"})
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["settings"]["mode"] == "flat" and report["settings"]["orient"] == "auto"
    assert report["prep"]["stand_up"]["mode"] == "flat" and "orient" in report["prep"]
    assert "plinth_mm" not in report["prep"]["stand_up"]
    assert mo.is_closed(mo.weld(mo.read_triangles(out)))


def test_a_heavy_mesh_is_delivered_lighter(tmp_path):
    pytest.importorskip("fast_simplification")
    done, out = run_engine(tmp_path, env={"GKOD_FIGURINE_FACES": "3000"}, shape=fine_sphere())
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["settings"]["faces"] == 3000
    reduced = report["prep"]["reduce"]
    assert reduced["reduced"] and reduced["faces_before"] > 30000 and reduced["faces_after"] == pytest.approx(3000, abs=30)
    # the checks ran on the file that is delivered
    mesh = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(mesh) and len(mesh.faces) == report["output"]["faces"] < 3000 + 600
    assert report["warnings"] == [] or report["warnings"] == ["some faces would sag without supports"]


def test_plinth_and_glb(tmp_path):
    done, out = run_engine(tmp_path, output="result.glb", args=("--mode", "plinth"))
    assert done.returncode == 0, done.stderr
    assert output_problem(out, out.parent, "glb") is None
    data = out.read_bytes()
    length = struct.unpack("<I", data[12:16])[0]
    gltf = json.loads(data[20 : 20 + length])
    position = gltf["accessors"][0]
    # metres with Y up: the 95 mm figurine stands 0.095 tall
    assert position["max"][1] - position["min"][1] == pytest.approx(0.095, abs=0.001)
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["settings"]["mode"] == "plinth" and report["settings"]["orient"] == "upright"
    assert report["prep"]["stand_up"]["mode"] == "plinth" and "orient" not in report["prep"]


def test_glb_writer_keeps_the_mesh_closed_and_turned_right(tmp_path):
    m = mo.box((10, 20, 30), (0, 0, 15))
    path = tmp_path / "box.glb"
    write_glb(m, path)
    data = path.read_bytes()
    json_len = struct.unpack("<I", data[12:16])[0]
    gltf = json.loads(data[20 : 20 + json_len])
    binary = data[20 + json_len + 8 :]
    count = gltf["accessors"][0]["count"]
    v = mo.np.frombuffer(binary[: 12 * count], dtype="<f4").reshape(-1, 3)
    f = mo.np.frombuffer(binary[12 * count : 12 * count + 4 * gltf["accessors"][1]["count"]], dtype="<u4").reshape(-1, 3)
    back = mo.Mesh(v, f)
    assert mo.is_closed(back) and back.volume > 0  # still wound outward
    assert back.extents.tolist() == pytest.approx([0.010, 0.030, 0.020])


def test_a_failing_generator_gives_a_plain_message(tmp_path):
    done, out = run_engine(tmp_path, how="fail")
    assert done.returncode == 1
    assert "exit code 3" in done.stderr and "MPS backend out of memory" in done.stderr
    assert not out.exists() and not out.with_suffix(".json").exists()
    # the bridge sees the steps up to the shape, never a finished job
    job = bridge_job(tmp_path, done.stdout.splitlines())
    assert job.step == "shape" and job.pct < 100


def test_a_generator_that_writes_no_mesh(tmp_path):
    done, out = run_engine(tmp_path, how="nomesh")
    assert done.returncode == 1 and "wrote no mesh" in done.stderr
    assert not out.exists()


def test_a_silent_generator_gets_a_time_estimate(tmp_path):
    done, out = run_engine(tmp_path, how="silent", env={"GKOD_FIGURINE_EXPECT_S": "0.01", "GKOD_FIGURINE_MESH_EXT": "stl"})
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["generator"]["own_progress"] is False
    assert "STEP surface 100" in done.stdout.splitlines()


def test_settings_that_are_missing_or_wrong(tmp_path):
    done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_GENERATOR": None})
    assert done.returncode == 2 and "GKOD_FIGURINE_GENERATOR" in done.stderr and done.stdout == ""
    done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_GENERATOR": "no-such-generator-gkod {image} {mesh}"})
    assert done.returncode == 2 and "not found" in done.stderr
    done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_GENERATOR": f"{shlex.quote(sys.executable)} {{image}}"})
    assert done.returncode == 2 and "{mesh}" in done.stderr
    done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_MODE": "tilt"})
    assert done.returncode == 2 and "GKOD_FIGURINE_MODE" in done.stderr
    done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_FRONT": "-y"})  # the up axis is y
    assert done.returncode == 2 and "square to GKOD_FIGURINE_UP" in done.stderr
    done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_FRONT": "sideways"})
    assert done.returncode == 2 and "GKOD_FIGURINE_FRONT" in done.stderr
    for faces in ("lots", "-5", "1.5"):
        done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_FACES": faces})
        assert done.returncode == 2 and "GKOD_FIGURINE_FACES" in done.stderr and done.stdout == ""
    done, _ = run_engine(tmp_path, output="result.obj")
    assert done.returncode == 2 and ".stl or .glb" in done.stderr


@pytest.mark.skipif(cutout.rembg_available(), reason="rembg is installed here, so an opaque picture is cut out")
def test_an_opaque_picture_needs_a_cutout_tool(tmp_path):
    done, _ = run_engine(tmp_path, clear=False)
    assert done.returncode == 2 and "GKOD_FIGURINE_CUTOUT" in done.stderr


def test_an_opaque_picture_with_a_cutout_command(tmp_path):
    # a stand-in cut-out tool: white becomes clear
    tool = tmp_path / "white-out.py"
    tool.write_text(
        "import sys\nfrom PIL import Image\n"
        "im = Image.open(sys.argv[1]).convert('RGBA')\n"
        "im.putdata([(r, g, b, 0) if min(r, g, b) > 240 else (r, g, b, 255) for r, g, b, a in im.getdata()])\n"
        "im.save(sys.argv[2])\n"
    )
    command = shlex.join([sys.executable, str(tool)]) + " {image} {cutout}"
    done, out = run_engine(tmp_path, clear=False, env={"GKOD_FIGURINE_CUTOUT": command})
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["cutout"]["how"] == "cut out by GKOD_FIGURINE_CUTOUT"
    # the subject (about 80 x 130 px, a little more where the JPEG blurs its edge) was cropped and centred on a
    # square 1.15 times its height
    side = report["cutout"]["cutout_size"]
    assert side[0] == side[1] and 150 <= side[0] <= 165


def test_progress_from_bars_and_own_lines(capsys):
    p = Progress(expect_s=100)
    for line in ["[start] system free memory 60%", "diffusion:   0%|          | 0/50", "diffusion:  40%|####      | 20/50",
                 "diffusion:  30%|###       | 15/50", "decode r385:  50%|#####     | 1/2", "Volume Decoding: 100%|##########|",
                 "STEP surface 100", "  12%|#         | 6/50"]:
        p.line(line)
    out = capsys.readouterr().out.splitlines()
    assert out == ["STEP shape 0", "STEP shape 40", "STEP surface 50", "STEP surface 100"]
    assert list(p.tail) == ["[start] system free memory 60%"]


def test_progress_estimate_stops_short_and_gives_way(capsys):
    p = Progress(expect_s=1)
    p.began -= 5
    p.tick()
    assert capsys.readouterr().out.splitlines() == ["STEP shape 90"]
    p.line("STEP shape 95")
    p.tick()
    assert capsys.readouterr().out.splitlines() == ["STEP shape 95"]
