"""Picture rows (pictures.py): the reference drawn plain, sent with the site's picture words, kept in the row and its
records, and refused where it does not fit. No real Gemini calls: a scripted engine that takes images."""

import json

import pytest
from fake_set import ScriptedEngine, echo_reference, make_set

from gkod_bench.data import Item
from gkod_bench.gkod import Gkod
from gkod_bench.paths import REPO
from gkod_bench.pictures import MAX_SIDE, PictureError, PictureSource, parse_views, png_size
from gkod_bench.run import RowMismatch, read_records, row_dir, run_row

needs_gkod = pytest.mark.skipif(
    not (REPO / "app" / "public" / "openscad" / "openscad.wasm").exists(),
    reason="the OpenSCAD web build is missing (npm run fetch:openscad)",
)


class PictureEngine(ScriptedEngine):
    takes_images = True


def test_a_picture_source_checks_its_settings():
    assert PictureSource().settings()["views"] == ["iso"] and PictureSource().size == MAX_SIDE
    assert PictureSource(views=("iso", "side")).name == "reference-iso-side"
    assert parse_views(" iso, side ") == ("iso", "side")
    for bad in ({"source": "generated"}, {"views": ()}, {"views": ("iso", "iso")}, {"views": ("back",)}, {"size": 2048}, {"size": 10}):
        with pytest.raises(ValueError):
            PictureSource(**bad)
    with pytest.raises(PictureError):
        png_size(b"not a png at all, not at all")


@pytest.fixture
def fake(tmp_path):
    sets = tmp_path / "sets"
    hashes = make_set(sets)
    return {"sets_dir": sets, "hashes": hashes, "results": tmp_path / "results", "log": lambda line: None, "workers": 2}


@needs_gkod
def test_the_reference_is_drawn_plain_in_each_view(fake, tmp_path):
    row = json.loads((fake["sets_dir"] / "dev" / "create.jsonl").read_text().splitlines()[0])
    item = Item(id=row["id"], task="create", tier=row["tier"], family=row["family"], row=row)
    with Gkod(workers=1) as gkod:
        pictures = PictureSource(views=("iso", "side"), size=256).make(gkod, item, tmp_path / "pics")
        assert [p["view"] for p in pictures] == ["iso", "side"]
        for p in pictures:
            data = open(p["path"], "rb").read()
            assert png_size(data) == (p["width"], p["height"]) and p["width"] == 256 and p["height"] <= 256
            assert p["mime_type"] == "image/png" and len(p["sha256"]) == 64
        # the same part gives the same picture
        again = PictureSource(views=("iso",), size=256).make(gkod, item, tmp_path / "again")
        assert again[0]["sha256"] == pictures[0]["sha256"]
        # an edit takes no picture, and a reference that is not the set's part is refused
        with pytest.raises(ValueError, match="edit"):
            PictureSource().make(gkod, Item(id="e", task="edit", tier="edit", family="plate", row={}), tmp_path)
        wrong = Item(id="w", task="create", tier="t1", family="plate", row={**row, "labels": {"stl_sha256": "0" * 64}})
        with pytest.raises(PictureError, match="label"):
            PictureSource().make(gkod, wrong, tmp_path)


@needs_gkod
def test_a_picture_row_sends_the_pictures_with_the_site_words_and_keeps_them(fake):
    engine = PictureEngine(echo_reference)
    source = PictureSource(views=("iso", "side"), size=128)
    summary = run_row(engine, "pic", "dev", picture=source, **fake)
    assert summary["complete"] and summary["overall"]["right_part"]["k"] == 4
    creates = [m for m in engine.calls if m.user.startswith("Make this part:")]
    edits = [m for m in engine.calls if m.user.startswith("Here is the current")]
    assert len(creates) == 3 and len(edits) == 1
    for m in creates:
        assert "A photo or sketch of the object is attached." in m.user
        assert [i["view"] for i in m.images] == ["iso", "side"]
    # edits stay text only
    assert edits[0].images == ()
    config = json.loads((row_dir(fake["results"], "pic", "dev") / "run.json").read_text())
    assert config["picture"] == source.settings()
    record = next(r for r in read_records(fake["results"], "pic", "dev") if r["id"] == "d-1")
    assert [i["view"] for i in record["prompt"]["images"]] == ["iso", "side"]
    assert all(len(i["sha256"]) == 64 and i["path"].endswith(f"d-1-{i['view']}.png") for i in record["prompt"]["images"])
    assert "images" not in next(r for r in read_records(fake["results"], "pic", "dev") if r["id"] == "de-1")["prompt"]
    # the same words without the picture are the site's plain words
    plain = PictureEngine(echo_reference)
    run_row(plain, "text", "dev", **fake)
    assert all(m.images == () and "attached" not in m.user for m in plain.calls)
    assert json.loads((row_dir(fake["results"], "text", "dev") / "run.json").read_text())["picture"] is None


@needs_gkod
def test_a_picture_row_keeps_its_pictures_and_refuses_what_cannot_take_them(fake):
    run_row(PictureEngine(echo_reference), "kept", "dev", picture=PictureSource(size=128), limit=1, **fake)
    with pytest.raises(RowMismatch, match="picture"):
        run_row(PictureEngine(echo_reference), "kept", "dev", picture=PictureSource(views=("iso", "side"), size=128), **fake)
    with pytest.raises(RowMismatch, match="picture"):
        run_row(PictureEngine(echo_reference), "kept", "dev", **fake)
    text_only = ScriptedEngine(echo_reference)
    with pytest.raises(ValueError, match="cannot take a picture"):
        run_row(text_only, "local-ish", "dev", picture=PictureSource(), **fake)
    with pytest.raises(ValueError, match="zero-shot"):
        run_row(PictureEngine(echo_reference), "three", "dev", picture=PictureSource(), shots=3, **fake)
    assert text_only.calls == []


def test_picture_only_rows_send_no_request_words():
    from gkod_bench.pictures import PictureSource
    from gkod_bench.prompts import request_of

    row = {"request": "A cup, 60 mm across"}
    assert request_of("create", row, image=True) == {"kind": "create", "prompt": "A cup, 60 mm across", "image": True}
    assert request_of("create", row, image=True, words=False) == {"kind": "create", "prompt": "", "image": True}
    only = PictureSource("reference", size=448, words=False)
    assert only.name == "reference-iso-only"
    assert "words" in only.settings() and "words" not in PictureSource("reference", size=448).settings()
    import pytest

    with pytest.raises(ValueError):
        request_of("create", row, image=False, words=False)
