"""The command line on small made-up files: it writes a closed STL of the right height and a 3MF, and splits."""

import json
import zipfile

import pytest

from .. import meshops as mo
from ..cli import main
from .test_printprep import snowman


def test_prep_plinth_writes_stl_and_3mf(tmp_path, capsys):
    src = tmp_path / "in.stl"
    mo.write_stl(mo.capsule(5, 30), src)
    out = tmp_path / "out" / "fig.stl"
    assert main(["prep", str(src), "--height", "60", "--mode", "plinth", "--up", "z", "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["stability"]["stable"] and report["out"]["fits_kobra_2_neo"]
    back = mo.weld(mo.read_triangles(out))
    assert mo.is_closed(back) and back.extents[2] == pytest.approx(60, abs=1e-3)
    with zipfile.ZipFile(out.with_suffix(".3mf")) as z:
        assert '<model unit="millimeter"' in z.read("3D/3dmodel.model").decode()
    assert "Anycubic Slicer Next" in (tmp_path / "out" / "fig-supports.txt").read_text()
    assert report["supports"]["figurine"]["slicer_settings"]


def test_prep_split_writes_both_parts(tmp_path, capsys):
    src = tmp_path / "snowman.stl"
    mo.write_stl(snowman(), src)
    out = tmp_path / "s.stl"
    assert main(["prep", str(src), "--height", "64", "--up", "z", "--split", "auto", "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report["parts"]) == {"lower", "upper"}
    for name in ("lower", "upper"):
        part = mo.weld(mo.read_triangles(tmp_path / f"s-{name}.stl"))
        assert mo.is_closed(part) and part.vertices[:, 2].min() == pytest.approx(0, abs=1e-4)
    assert len(mo.read_triangles(out.with_suffix(".3mf"))) == len(mo.read_triangles(out))


def test_prep_split_puts_the_plinth_on_the_lower_part(tmp_path, capsys):
    src = tmp_path / "snowman.stl"
    mo.write_stl(snowman(), src)
    out = tmp_path / "p.stl"
    assert main(["prep", str(src), "--height", "67", "--mode", "plinth", "--up", "z", "--split", "auto",
                 "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["split"]["plinth_mm"]["thickness"] == 3.0
    lower = mo.weld(mo.read_triangles(tmp_path / "p-lower.stl"))
    upper = mo.weld(mo.read_triangles(tmp_path / "p-upper.stl"))
    assert mo.is_closed(lower) and mo.is_closed(upper)
    assert lower.extents[0] > 30 and report["parts"]["lower"]["stability"]["stable"]  # the plinth is wider than the body


def test_prep_decompose_writes_parts_plates_and_an_exploded_view(tmp_path, capsys):
    from .test_decompose import dumbbell

    src = tmp_path / "db.stl"
    mo.write_stl(dumbbell(), src)
    out = tmp_path / "d.stl"
    code = main(["prep", str(src), "--height", "48", "--up", "z", "--decompose", "3", "--columns", "--out", str(out)])
    report = json.loads(capsys.readouterr().out)
    assert len(report["parts"]) == 2 and report["joints"][0]["type"] == "peg"
    assert all(mo.is_closed(mo.weld(mo.read_triangles(p["file"]))) for p in report["parts"])
    assert out.exists() and out.with_suffix(".3mf").exists() and (tmp_path / "d-exploded.stl").exists()
    assert report["plates"][0]["parts"] == 2 and report["plates"][0]["fits_kobra_2_neo"]
    if "gkod" in report["parts"][0]:
        assert code == 0 and report["ok"]


def test_prep_refuses_an_open_surface(tmp_path, capsys):
    open_box = mo.box((10, 10, 10))
    open_box.faces = open_box.faces[:-2]
    src = tmp_path / "open.stl"
    mo.write_stl(open_box, src)
    assert main(["prep", str(src), "--height", "30", "--out", str(tmp_path / "o.stl")]) == 2


def test_prep_brings_a_heavy_mesh_down_to_the_face_count_first(tmp_path, capsys):
    pytest.importorskip("fast_simplification")
    from .test_printprep import fine_sphere

    src = tmp_path / "ball.stl"
    mo.write_stl(fine_sphere(), src)
    out = tmp_path / "ball-out.stl"
    assert main(["prep", str(src), "--height", "40", "--mode", "plinth", "--up", "z", "--faces", "4000",
                 "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["reduce"]["reduced"] and report["reduce"]["faces_after"] == pytest.approx(4000, abs=40)
    back = mo.weld(mo.read_triangles(out))
    # what is delivered is the light mesh (plus the base cap and the plinth), still closed and exactly 40 mm tall
    assert mo.is_closed(back) and len(back.faces) < 4000 + 600
    assert back.extents[2] == pytest.approx(40, abs=1e-3)


def test_prep_faces_0_keeps_every_face_and_a_negative_count_is_refused(tmp_path, capsys):
    from .test_printprep import fine_sphere

    src = tmp_path / "ball.stl"
    mo.write_stl(fine_sphere(), src)
    assert main(["prep", str(src), "--height", "40", "--up", "z", "--faces", "0", "--out", str(tmp_path / "a.stl")]) == 0
    report = json.loads(capsys.readouterr().out)
    assert not report["reduce"]["reduced"] and report["reduce"]["faces_after"] == report["input"]["faces"]
    assert main(["prep", str(src), "--height", "40", "--faces", "-1", "--out", str(tmp_path / "b.stl")]) == 2
