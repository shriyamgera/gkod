"""The figurine engine with a fake generator: picture to closed print-ready mesh and report, progress the bridge's own
parser reads, a GLB the bridge accepts, and plain failures. No model is run."""

import json
import os
import shlex
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from .. import cutout
from .. import meshops as mo
from ..engine import Progress, StepFailed, fill_generator, parse_views, parts_problem, write_glb
from .test_printprep import fine_sphere, lean_of_top, leaning, mushroom, snowman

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
               env: dict | None = None, args: tuple = (), shape: mo.Mesh | None = None, mv: str | None = None,
               views: dict[str, bool] | None = None) -> tuple[subprocess.CompletedProcess, Path]:
    """The engine as the bridge starts it: its own script, a job folder with a space in its path, a work folder.
    mv: how a fake multi-view generator behaves (none is set up without it); views: extra pictures by label, clear
    PNGs (True) or opaque JPEGs (False), passed with --views."""
    job = tmp_path / "figurine job"
    (job / "work").mkdir(parents=True, exist_ok=True)
    source = lying_snowman(tmp_path / "source.stl", shape)
    image = picture(job / ("input.png" if clear else "input.jpg"), clear)
    settings = {k: v for k, v in os.environ.items() if not k.startswith("GKOD_FIGURINE_")}
    settings["GKOD_FIGURINE_GENERATOR"] = shlex.join([sys.executable, str(FAKE), how, str(source)]) + " {image} {mesh}"
    if mv:
        settings["GKOD_FIGURINE_GENERATOR_MV"] = shlex.join([sys.executable, str(FAKE), mv, str(source)]) + " {image} {mesh} {views}"
    if views:
        words = []
        for label, clear_view in views.items():
            view = picture(job / (f"view-{label}.png" if clear_view else f"view-{label}.jpg"), clear_view)
            words.append(f"{label}={view}")
        args = ("--views", *words, *args)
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


def test_parts_mode_delivers_a_plate_of_pieces_that_need_no_support(tmp_path):
    # a mushroom: its cap would need a big fill, so it comes as a stem and a cap on a peg
    done, out = run_engine(tmp_path, env={"GKOD_FIGURINE_MODE": "parts", "GKOD_FIGURINE_HEIGHT": "40"}, shape=mushroom())
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["settings"]["mode"] == "parts" and report["settings"]["orient"] == "upright"
    assert report["prep"]["stand_up"]["mode"] == "flat" and "plinth_mm" not in report["prep"]["stand_up"]
    names = [p["name"] for p in report["parts"]]
    assert names[:2] == ["part1-bottom", "part2-top"] and all(n.startswith("dowel") for n in names[2:])
    assert all(p["passes"] for p in report["parts"]), report["parts"]
    assert all(p["keel_flag"] is False for p in report["parts"])
    assert report["parts_plan"]["seams_through_face"] == 0 and len(report["parts_plan"]["cuts"]) == 1
    assert report["ok"] and report["warnings"] == []
    plate = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(plate) and len(mo.split_pieces(plate)) == len(report["parts"])
    if report["check"].get("skipped") is None:
        assert report["check"]["overhang_ok"] and report["check"]["flat"]
    assert output_problem(out, out.parent, "stl") is None
    # the figure put together and opened up, beside the plate, for the page's view switch
    views = {}
    for view in ("assembled", "exploded"):
        extra = out.with_name(f"result-{view}.stl")
        assert output_problem(extra, out.parent, "stl") is None
        views[view] = mo.weld(mo.read_triangles(extra))
    # pulled apart, the pieces are closed solids
    apart = views["exploded"]
    assert mo.is_closed(apart)
    # put together, the same pieces touch along the cut, where a corner of one may land on a corner of the other and
    # be welded into an edge of four faces (on some machines, by rounding); anywhere else it is as closed as apart
    together = views["assembled"]
    assert len(together.faces) == len(apart.faces) and together.volume == pytest.approx(apart.volume, rel=1e-3)
    edges = mo.edge_report(together)
    assert edges["open_edges"] == 0 and edges["flipped_edges"] == 0
    n = len(together.vertices)
    key = np.sort(np.concatenate([together.faces[:, [0, 1]], together.faces[:, [1, 2]], together.faces[:, [2, 0]]]), axis=1)
    _, first, uses = np.unique(key[:, 0] * n + key[:, 1], return_index=True, return_counts=True)
    assert set(uses.tolist()) <= {2, 4}
    on_cut = together.vertices[key[first[uses == 4]].ravel(), 2]
    assert np.allclose(on_cut, report["parts_plan"]["cuts"][0]["level_mm"], atol=0.05)
    # what the page shows: each piece with its plate, each joint as one line of the assembly, no paths
    summary = report["parts_summary"]
    assert summary["all_pass"] and summary["plates"] == 1 and summary["still_sagging"] == []
    assert [p["name"] for p in summary["pieces"]] == names
    assert all(p["plate"] == 1 and p["passes"] for p in summary["pieces"])
    assert summary["pieces"][0]["kind"] == "slab" and summary["pieces"][-1]["kind"] == "dowel"
    assert summary["joints"] and all(j["cut"] == 1 for j in summary["joints"])
    joint = summary["joints"][0]
    assert sorted(joint["pieces"]) == ["part1-bottom", "part2-top"] and joint["kind"] in ("peg", "dowels", "glue")
    if joint["kind"] == "dowels":
        assert joint["count"] == len(names) - 2 and joint["dowel_mm"] > 0
    assert "/" not in json.dumps(summary)
    assert report["settings"]["plate_faces"] == 600000
    assert summary["over_share"] == [] and 0 < summary["plate_faces"] <= 600_000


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
    for box in ("1,2,3", "0,0,0,1,1,x", "5,0,0,1,1,1"):
        done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_MODE": "parts", "GKOD_FIGURINE_FACE_BOX": box})
        assert done.returncode == 2 and "GKOD_FIGURINE_FACE_BOX" in done.stderr and done.stdout == ""
    for faces in ("many", "500"):
        done, _ = run_engine(tmp_path, env={"GKOD_FIGURINE_MODE": "parts", "GKOD_FIGURINE_PLATE_FACES": faces})
        assert done.returncode == 2 and "GKOD_FIGURINE_PLATE_FACES" in done.stderr and done.stdout == ""
    done, _ = run_engine(tmp_path, output="result.obj")
    assert done.returncode == 2 and ".stl or .glb" in done.stderr


@pytest.mark.skipif(cutout.rembg_available(), reason="rembg is installed here, so an opaque picture is cut out")
def test_an_opaque_picture_needs_a_cutout_tool(tmp_path):
    done, _ = run_engine(tmp_path, clear=False)
    assert done.returncode == 2 and "GKOD_FIGURINE_CUTOUT" in done.stderr


def white_out(tmp_path: Path) -> str:
    """A stand-in cut-out tool, as GKOD_FIGURINE_CUTOUT: white becomes clear."""
    tool = tmp_path / "white-out.py"
    tool.write_text(
        "import sys\nfrom PIL import Image\n"
        "im = Image.open(sys.argv[1]).convert('RGBA')\n"
        "im.putdata([(r, g, b, 0) if min(r, g, b) > 240 else (r, g, b, 255) for r, g, b, a in im.getdata()])\n"
        "im.save(sys.argv[2])\n"
    )
    return shlex.join([sys.executable, str(tool)]) + " {image} {cutout}"


def test_an_opaque_picture_with_a_cutout_command(tmp_path):
    done, out = run_engine(tmp_path, clear=False, env={"GKOD_FIGURINE_CUTOUT": white_out(tmp_path)})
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


# Extra views: real pictures of the same subject from its left, back or right, for a multi-view generator


def test_extra_views_are_cut_out_and_go_to_the_multi_view_generator(tmp_path):
    # the single-picture generator fails if it is used: with views only the multi-view one runs
    done, out = run_engine(tmp_path, how="fail", mv="bars", views={"right": True, "back": False},
                           env={"GKOD_FIGURINE_CUTOUT": white_out(tmp_path)})
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["views"]["used"] == ["front", "back", "right"]
    assert report["views"]["generator"] == "GKOD_FIGURINE_GENERATOR_MV"
    # each view is cut out the way the main picture is: kept when already clear, else by the cut-out tool
    assert report["cutout"]["how"].startswith("kept")
    assert report["views"]["cutouts"]["right"]["how"].startswith("kept")
    assert report["views"]["cutouts"]["back"]["how"] == "cut out by GKOD_FIGURINE_CUTOUT"
    work = out.parent / "work"
    for label in ("back", "right"):
        with Image.open(work / f"cutout-{label}.png") as cut:
            assert cut.mode == "RGBA" and cut.width == cut.height and cutout.has_cutout(cut)
    # the generator got the front cut-out, the mesh path and one label=cut-out word per view, in left/back/right order
    call = json.loads((work / "generated.call.json").read_text())
    assert call["argv"] == [str(work / "cutout.png"), str(work / "generated.stl"),
                            f"back={work / 'cutout-back.png'}", f"right={work / 'cutout-right.png'}"]
    # the cut-out step moves on once per picture; the rest as with one picture
    lines = done.stdout.splitlines()
    assert lines[:4] == ["STEP cutout 0", "STEP cutout 33", "STEP cutout 66", "STEP cutout 100"]
    assert all(line.startswith("STEP ") for line in lines)
    assert bridge_job(tmp_path, lines).pct == 100
    assert mo.is_closed(mo.weld(mo.read_triangles(out)))


def test_without_views_the_single_picture_generator_runs_as_before(tmp_path):
    # a multi-view generator is set up too, but it fails if it is used: one picture never goes to it. The bridge
    # passes "--views" with nothing after it when a job has no views
    for args in ((), ("--views",)):
        done, out = run_engine(tmp_path, mv="fail", args=args)
        assert done.returncode == 0, done.stderr
        report = json.loads(out.with_suffix(".json").read_text())
        assert report["views"] == {"used": ["front"], "generator": "GKOD_FIGURINE_GENERATOR"}
        work = out.parent / "work"
        call = json.loads((work / "generated.call.json").read_text())
        assert call["argv"] == [str(work / "cutout.png"), str(work / "generated.stl")]
        assert done.stdout.splitlines()[:3] == ["STEP cutout 0", "STEP cutout 100", "STEP shape 0"]
        assert not list(work.glob("cutout-*.png"))


def test_bad_views_are_refused_before_anything_runs(tmp_path):
    view = picture(tmp_path / "view.png")
    for words, message in (
        ([f"top={view}"], "Unknown view 'top'"),
        ([f"front={view}"], "Unknown view 'front'"),
        ([f"left={view}", f"left={view}"], "The left view was given twice"),
        ([f"left={view}", f"back={view}", f"right={view}", f"top={view}"], "At most 3 extra views"),
        (["back"], "label=picture"),
        (["back="], "label=picture"),
        ([f"back={tmp_path / 'missing.png'}"], "The back view's picture was not found"),
    ):
        done, out = run_engine(tmp_path, mv="bars", args=("--views", *words))
        assert done.returncode == 2, words
        assert message in done.stderr and done.stdout == "", (words, done.stderr)
        assert not out.exists()


def test_views_need_a_multi_view_generator_that_takes_them(tmp_path):
    args = ("--views", f"back={picture(tmp_path / 'view.png')}")
    done, _ = run_engine(tmp_path, args=args)
    assert done.returncode == 2 and done.stdout == ""
    assert "no multi-view generator is set up: set GKOD_FIGURINE_GENERATOR_MV" in done.stderr
    fake = shlex.join([sys.executable, str(FAKE), "bars", str(tmp_path / "source.stl")])
    done, _ = run_engine(tmp_path, args=args, env={"GKOD_FIGURINE_GENERATOR_MV": fake + " {image} {mesh}"})
    assert done.returncode == 2 and "GKOD_FIGURINE_GENERATOR_MV must contain {views}" in done.stderr
    done, _ = run_engine(tmp_path, args=args, env={"GKOD_FIGURINE_GENERATOR_MV": fake + " {image} {mesh} --views={views}"})
    assert done.returncode == 2 and "must be a word on its own" in done.stderr


def test_a_view_the_cutout_cannot_use_fails_the_job_naming_the_view(tmp_path):
    # an all-white back view: the cut-out tool clears all of it, so nothing is left of the subject
    job = tmp_path / "figurine job"
    job.mkdir()
    Image.new("RGB", (120, 120), (255, 255, 255)).save(job / "white.jpg")
    done, out = run_engine(tmp_path, mv="bars", args=("--views", f"back={job / 'white.jpg'}"),
                           env={"GKOD_FIGURINE_CUTOUT": white_out(tmp_path)})
    assert done.returncode == 1 and "The back view: " in done.stderr and "no clear background" in done.stderr
    assert not out.exists()
    job_seen = bridge_job(tmp_path, done.stdout.splitlines())
    assert job_seen.step == "cutout" and job_seen.pct < 100


def test_the_multi_view_command_gets_one_word_per_view():
    values = {"image": "/a b/cutout.png", "mesh": "/a b/generated.stl", "workdir": "/a b"}
    views = {"back": Path("/a b/cutout-back.png"), "right": Path("/a b/{mesh} x.png")}
    words = ["gen", "--front", "{image}", "--out={mesh}", "{views}", "--work", "{workdir}"]
    # a path with spaces or braces stays one word and is never filled in again
    assert fill_generator(words, values, views) == [
        "gen", "--front", "/a b/cutout.png", "--out=/a b/generated.stl", "back=/a b/cutout-back.png",
        "right=/a b/{mesh} x.png", "--work", "/a b"]
    # one picture: the single-picture command is filled as it always was
    assert fill_generator(["gen", "{image}", "{mesh}"], values) == ["gen", "/a b/cutout.png", "/a b/generated.stl"]


def test_views_come_back_in_left_back_right_order(tmp_path):
    view = picture(tmp_path / "view.png")
    assert list(parse_views([f"right={view}", f"left={view}", f"back={view}"])) == ["left", "back", "right"]
    assert parse_views([]) == {} and parse_views(None) == {}
    with pytest.raises(StepFailed) as refused:
        parse_views([f"Left={view}"])
    assert refused.value.code == 2


def test_a_parts_plate_with_an_open_piece_or_far_too_many_faces_is_not_delivered():
    assert parts_problem({"open": [], "plate_faces": 580_000, "over_share": []}, 600_000) is None
    assert "part1-bottom" in parts_problem({"open": ["part1-bottom"], "plate_faces": 500_000}, 600_000)
    message = parts_problem({"open": [], "plate_faces": 2_700_000, "over_share": ["part1-bottom"]}, 600_000)
    assert "2,700,000 faces" in message and "part1-bottom" in message
    # a little over, from pieces given at least their least share: still delivered
    assert parts_problem({"open": [], "plate_faces": 700_000, "over_share": []}, 600_000) is None
