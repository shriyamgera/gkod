"""Painted lines carved into a made-up face: the camera is found from the outline, the lines become grooves, the
pupils get holes, the mesh stays one closed solid and loses a little volume; with ink off nothing changes."""

import json
import math
import os
import shlex
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from .. import ink
from .. import meshops as mo
from ..cli import main

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "engine.py"
FAKE = HERE / "fake_generator.py"

PPM = 8.0  # picture pixels per mm
SIDE = 560  # picture size, px
HEAD_Z, HEAD_R = 44.0, 16.0
WIDE, LEAN, FORWARD = 1.2, 0.15, 0.4  # oval sections; the head leans right and forward


def face_figure() -> mo.Mesh:
    """Z up, facing -y: a body, a neck and a round head 32 mm across (a smooth solid of revolution)."""
    z_body = np.linspace(0, 22, 8)
    t = np.linspace(-0.93 * math.pi / 2, math.pi / 2, 40)
    z_head = HEAD_Z + HEAD_R * np.sin(t)
    r_head = HEAD_R * np.cos(t)
    r = np.concatenate([np.full(len(z_body), 11.0), [7.0, 7.0], r_head])
    z = np.concatenate([z_body, [25.0, 27.5], z_head])
    r[-1] = 0
    m = mo.lathe(r, z, segments=120)
    above = np.maximum(m.vertices[:, 2] - 25.0, 0)
    m.vertices[:, 0] = m.vertices[:, 0] * WIDE + LEAN * above  # the head leans right and towards the camera, so the
    m.vertices[:, 1] -= FORWARD * above  # outline changes when the view turns: the camera can be fitted to it
    return m


def to_px(x, z):
    """Where a point of the figure lands in the picture (the front view: x to the right, z up)."""
    return SIDE / 2 + x * PPM, SIDE * 0.55 - (z - 30) * PPM


def front_depth(mesh: mo.Mesh) -> np.ndarray:
    """The front view's depth map (mm towards the camera, -inf where empty), the picture's own framing."""
    v = mesh.vertices
    px, py = to_px(v[:, 0], v[:, 2])
    _, _, _, zb = ink.raster(px, py, -v[:, 1], mesh.faces, SIDE, SIDE)
    return zb


# the ink, in mm on the front view: pupils, lid lines above them and a mouth line
EYES = [(LEAN * (HEAD_Z + 2.0 - 25) - 6.0, HEAD_Z + 2.0), (LEAN * (HEAD_Z + 2.0 - 25) + 6.0, HEAD_Z + 2.0)]
PUPIL_R = 1.7
MOUTH = (LEAN * (HEAD_Z - 6.0 - 25), HEAD_Z - 6.0)


def draw_picture(mesh: mo.Mesh, path, ink_on: bool = True):
    """A clay-grey render of the figure on a clear background, with dark paint drawn on its face."""
    v, f = mesh.vertices, mesh.faces
    px, py = to_px(v[:, 0], v[:, 2])
    fid, b0, b1, _ = ink.raster(px, py, -v[:, 1], f, SIDE, SIDE)
    n = ink.vertex_normals(v, f)
    covered = fid >= 0
    tri = f[fid[covered]]
    w0, w1 = b0[covered][:, None], b1[covered][:, None]
    nn = n[tri[:, 0]] * w0 + n[tri[:, 1]] * w1 + n[tri[:, 2]] * (1 - w0 - w1)
    light = np.array([-0.4, -0.8, 0.45]) / np.linalg.norm([-0.4, -0.8, 0.45])
    shade = np.zeros((SIDE, SIDE))
    shade[covered] = 0.55 + 0.4 * np.clip(nn @ light, 0, 1)
    rgb = np.stack([shade * 210, shade * 195, shade * 185], 2)
    rgba = np.dstack([rgb, covered * 255.0]).astype(np.uint8)
    image = Image.fromarray(rgba, "RGBA")
    if ink_on:
        big = image.resize((SIDE * 4, SIDE * 4), Image.NEAREST)
        draw = ImageDraw.Draw(big)
        dark = (30, 24, 24, 255)
        k = 4
        for x, z in EYES:
            cx, cy = to_px(x, z)
            r = PUPIL_R * PPM
            draw.ellipse([k * (cx - r), k * (cy - r), k * (cx + r), k * (cy + r)], fill=dark)
            lx, ly = to_px(x, z + 2.6)
            draw.arc([k * (lx - 3.2 * PPM), k * (ly - 1.0 * PPM), k * (lx + 3.2 * PPM), k * (ly + 3.0 * PPM)], 200, 340,
                     fill=dark, width=int(k * 0.6 * PPM))
        mx, my = to_px(*MOUTH)
        draw.arc([k * (mx - 4.5 * PPM), k * (my - 3.0 * PPM), k * (mx + 4.5 * PPM), k * (my + 1.0 * PPM)], 20, 160,
                 fill=dark, width=int(k * 0.6 * PPM))
        image = big.resize((SIDE, SIDE), Image.LANCZOS)
    image.save(path)
    return path


@pytest.fixture(scope="module")
def carved(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ink")
    mesh = face_figure()
    picture = draw_picture(mesh, folder / "face.png")
    out, info = ink.engrave(mesh, picture, up="z", height_mm=float(mesh.extents[2]), settings=ink.Settings(res=1024),
                            ink_map=folder / "ink.png")
    return mesh, out, info, folder


def test_the_camera_is_found_from_the_outline(carved):
    _, _, info, _ = carved
    camera = info["camera"]
    assert camera["iou"] > 0.97
    turn = camera["view_from_front_deg"]
    assert abs(turn["yaw"]) < 3 and abs(turn["pitch"]) < 3 and abs(turn["roll"]) < 2


def test_painted_lines_become_grooves_and_pupils_holes(carved):
    mesh, out, info, folder = carved
    assert info["applied"], info.get("skipped")
    assert info["scale_to_mm"] == pytest.approx(1.0)
    before, after = front_depth(mesh), front_depth(out)

    def sunk(x, z):
        px, py = to_px(x, z)
        return float(before[int(py), int(px)] - after[int(py), int(px)])

    for x, z in EYES:  # a hole 1 mm deep in each pupil
        assert sunk(x, z) > 0.7
    assert len(info["pupil_holes_mm"]) == 2
    assert sunk(MOUTH[0], MOUTH[1] - 0.6) > 0.3  # the middle of the mouth line: a groove 0.4 mm deep
    for x, z in [(MOUTH[0] - 10.0, HEAD_Z - 6.0), (MOUTH[0], HEAD_Z + 10.0), (0.0, 12.0)]:  # cheek, forehead, body
        assert abs(sunk(x, z)) < 0.01
    assert info["depth_max_mm"] <= 1.0 + 1e-6
    assert Image.open(folder / "ink.png").size == (1024, 1024)


def test_the_carved_mesh_stays_closed_and_loses_a_little_volume(carved):
    mesh, out, info, _ = carved
    assert mo.is_closed(out) and len(mo.split_pieces(out)) == 1
    assert info["closed"] and info["pieces"] == 1
    lost = mesh.volume - out.volume
    assert 0 < lost < 0.005 * mesh.volume
    assert info["volume_change_mm3"] == pytest.approx(-lost, abs=0.1)
    assert info["faces_out"] > info["faces_in"] == len(mesh.faces)
    # the bottom (bed contact) and the back are untouched
    assert out.extents == pytest.approx(mesh.extents, abs=1e-6)


def test_a_picture_without_paint_changes_nothing(tmp_path):
    mesh = face_figure()
    picture = draw_picture(mesh, tmp_path / "plain.png", ink_on=False)
    out, info = ink.engrave(mesh, picture, up="z", height_mm=60, settings=ink.Settings(res=512))
    assert out is mesh and not info["applied"] and "no painted lines" in info["skipped"]


def test_a_picture_of_something_else_is_not_used(tmp_path):
    mesh = face_figure()
    image = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 120, 280, 180), fill=(200, 190, 180, 255))  # a wide bar, not the figure
    draw.ellipse((60, 135, 75, 150), fill=(25, 20, 20, 255))  # with a painted dot on it
    image.save(tmp_path / "bar.png")
    out, info = ink.engrave(mesh, tmp_path / "bar.png", up="z", height_mm=60, settings=ink.Settings(res=512))
    assert out is mesh and not info["applied"] and "outline does not match" in info["skipped"]


def test_ink_off_gives_the_same_output(tmp_path, capsys):
    src = tmp_path / "face.stl"
    mo.write_stl(face_figure(), src)
    picture = draw_picture(face_figure(), tmp_path / "face.png")
    outs = []
    for extra in ([], ["--ink", "off", "--ink-picture", str(picture)]):
        out = tmp_path / f"out{len(outs)}" / "fig.stl"
        assert main(["prep", str(src), "--height", "64", "--mode", "plinth", "--up", "z", "--out", str(out), *extra]) == 0
        report = json.loads(capsys.readouterr().out)
        assert "ink" not in report
        outs.append(out.read_bytes())
    assert outs[0] == outs[1]


def test_ink_engrave_needs_a_picture(tmp_path, capsys):
    src = tmp_path / "face.stl"
    mo.write_stl(face_figure(), src)
    assert main(["prep", str(src), "--height", "64", "--up", "z", "--ink", "engrave", "--out", str(tmp_path / "o.stl")]) == 2
    assert "--ink-picture" in capsys.readouterr().out


def test_morphology_matches_exact_discs():
    rng = np.random.default_rng(1)
    img = rng.random((80, 80)).astype(np.float32)
    from scipy import ndimage

    assert np.array_equal(ink.grey_disc(img, 3, "dilate"), ndimage.grey_dilation(img, footprint=ink._disc(3)))
    # a big disc is an octagon round it: between the disc and the disc 1 / cos(22.5 degrees) as wide
    big = ink.grey_disc(img, 9, "dilate")
    assert (big >= ndimage.grey_dilation(img, footprint=ink._disc(9))).all()
    assert (big <= ndimage.grey_dilation(img, footprint=ink._disc(math.ceil(9 / math.cos(math.pi / 8))))).all()
    m = np.zeros((60, 60), bool)
    m[10:50, 28:32] = True  # a bar 4 px wide
    m[20:34, 10:24] = True  # a 14 px square
    opened = ink.bin_opening(m, 3)
    assert not opened[10:50, 28:32].any() and opened[22:32, 12:22].all()


def run_engine(tmp_path: Path, env: dict) -> tuple[subprocess.CompletedProcess, Path]:
    """The engine with a stand-in generator that hands back the face figure, Y up and facing +z as Hunyuan3D-2 writes
    its meshes, made from the drawn picture of it."""
    job = tmp_path / "figurine job"
    (job / "work").mkdir(parents=True)
    m = face_figure()
    source = job / "source.stl"
    mo.write_stl(mo.Mesh(m.vertices[:, [0, 2, 1]] * [1, 1, -1], m.faces), source)
    image = draw_picture(m, job / "input.png")
    settings = {k: v for k, v in os.environ.items() if not k.startswith("GKOD_FIGURINE_")}
    settings["GKOD_FIGURINE_GENERATOR"] = shlex.join([sys.executable, str(FAKE), "own", str(source)]) + " {image} {mesh}"
    settings.update({"GKOD_FIGURINE_UP": "y", **env})
    out = job / "result.stl"
    done = subprocess.run([sys.executable, str(ENGINE), "--input", str(image), "--output", str(out), "--workdir",
                           str(job / "work")], cwd=job / "work", env=settings, capture_output=True, text=True, timeout=600)
    return done, out


def test_the_engine_carves_the_picture_when_ink_is_on(tmp_path):
    done, out = run_engine(tmp_path / "on", {"GKOD_FIGURINE_INK": "engrave", "GKOD_FIGURINE_HEIGHT": "64"})
    assert done.returncode == 0, done.stderr
    report = json.loads(out.with_suffix(".json").read_text())
    assert report["settings"]["ink"] == "engrave"
    inked = report["ink"]
    assert inked["applied"] and len(inked["pupil_holes_mm"]) == 2 and inked["camera_iou"] > 0.97
    assert inked["faces_out"] > inked["faces_in"] and inked["volume_change_mm3"] < 0
    # carved at the print size: the 60 mm mesh scaled to the 61 mm the figure stands above its 3 mm plinth
    assert report["prep"]["ink"]["up"] == "y" and report["prep"]["ink"]["scale_to_mm"] == pytest.approx(61 / 60, rel=1e-4)
    assert (out.parent / "work" / "print" / "figurine-ink.png").is_file()
    carved = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(carved) and carved.extents[2] == pytest.approx(64, abs=0.01)
    assert report["check"]["tipping"]["stands"]
    # the same job with ink off: the same figure, a little more volume, no ink in the report
    done, plain_out = run_engine(tmp_path / "off", {"GKOD_FIGURINE_HEIGHT": "64"})
    assert done.returncode == 0, done.stderr
    plain = json.loads(plain_out.with_suffix(".json").read_text())
    assert plain["settings"]["ink"] == "off" and "ink" not in plain and "ink" not in plain["prep"]
    lost = mo.weld(mo.read_triangles(plain_out)).volume - carved.volume
    assert 0 < lost < 0.005 * carved.volume


def test_engine_ink_off_is_the_same_as_unset(tmp_path):
    outs = []
    for k, env in enumerate(({}, {"GKOD_FIGURINE_INK": "off"})):
        done, out = run_engine(tmp_path / str(k), env)
        assert done.returncode == 0, done.stderr
        outs.append(out.read_bytes())
    assert outs[0] == outs[1]


def test_engine_refuses_an_unknown_ink_setting(tmp_path):
    done, _ = run_engine(tmp_path, {"GKOD_FIGURINE_INK": "paint"})
    assert done.returncode == 2 and "GKOD_FIGURINE_INK must be off or engrave" in done.stderr
