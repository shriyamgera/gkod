import json

import pytest

from gkod_bench import realset as rs

MARK = "GEMINI-WROTE-THIS"


def row(i, *, creator="ann", licence="Creative Commons - Attribution", added="2015-03-01T10:00:00+00:00", code=None, name="Washer", description=""):
    return {
        "thingiverse_id": i,
        "name": name,
        "description": description,
        "license": licence,
        "creator_name": creator,
        "added": added,
        "scad": f"part_{i}.scad:\n```\n" + (code if code is not None else f"width = {10 + i}; // [5:1:40]\ncube([width, width, 2]);") + "\n```",
    }


def test_the_banned_column_is_not_allowed_and_ranges_are_checked():
    assert rs.BANNED not in rs.ALLOWED
    assert rs.overlaps((0, 10), (9, 20)) and not rs.overlaps((0, 10), (10, 20))
    assert rs.merge([(5, 8), (0, 3), (3, 4), (7, 9)]) == [(0, 4), (5, 9)]
    f = rs.Fetcher(get=lambda s, e: b"x" * (e - s), size=100, banned=[(40, 60)])
    assert f.fetch(0, 40) == b"x" * 40
    with pytest.raises(rs.BannedRange):
        f.fetch(30, 41)
    assert f.fetched == [(0, 40)]


def test_reads_only_the_allowed_columns_and_never_the_banned_bytes(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    n = 60
    table = pa.table({
        "thingiverse_id": list(range(n)),
        "name": [f"part {i}" for i in range(n)],
        "thumbnail": [f"https://example.com/{i}.jpg" for i in range(n)],
        "creator_name": [f"c{i % 7}" for i in range(n)],
        "license": ["Creative Commons - Attribution"] * n,
        "description": ["A plain part."] * n,
        "added": ["2015-01-01T00:00:00+00:00"] * n,
        "scad": [f"w = {i}; // [1:1:99]\ncube(w);" for i in range(n)],
        "fakeprompt": [f"{MARK} {i} " * 20 for i in range(n)],
    })
    path = tmp_path / "t.parquet"
    pq.write_table(table, path, row_group_size=16, compression="none", write_statistics=[c for c in table.column_names if c != "fakeprompt"])
    blob = path.read_bytes()
    seen = []

    def get(s, e):
        seen.append(blob[s:e])
        return blob[s:e]

    rows, note = rs.read_allowed(rs.Fetcher(get=get, size=len(blob)))
    assert len(rows) == n and set(rows[0]) == set(rs.ALLOWED)
    assert rows[5]["scad"].startswith("w = 5;")
    assert note["banned_bytes_fetched"] == 0 and note["row_groups"] == 4 and note["banned_column_footer_stats"] is False
    assert note["fetched_bytes"] < len(blob) - note["banned_column_bytes"] + 1
    assert all(MARK.encode() not in part for part in seen)
    assert MARK.encode() in blob


def test_rule_filters_and_copies():
    rows = [
        row(1),
        row(2, licence="Creative Commons - Attribution - Share Alike"),
        row(3, licence="Creative Commons - Attribution - Non-Commercial"),
        row(4, added="2023-01-05T00:00:00+00:00"),
        row(5, code="cube(10);"),
        row(6, code="include <MCAD/units.scad>\nw = 3; // [1:9]\ncube(w);"),
        row(7, creator=" "),
        row(8, code="width = 11; // [5:1:40]\n// a comment\ncube([width,  width, 2]);", added="2016-01-01T00:00:00+00:00"),
        row(9, licence="BSD License", added="2014-01-01T00:00:00Z"),
        row(10, licence="Creative Commons - Public Domain Dedication", added="2022-11-29T23:59:00+00:00"),
        row(11, code="w = 2; // [1:3]\ncube(w);\nlid.scad:\ncube(3);"),
        {**row(12), "scad": "w = 2; // [1:3]\ncube(w);"},
    ]
    pool, counts = rs.candidates(rows)
    assert counts == {"rows": 12, "licence": 2, "date": 1, "more_than_one_file": 1, "no_file_line": 1, "no_customizer_line": 1, "include_or_use": 1, "no_creator": 1, "copies": 1, "pool": 3}
    # row 8 is row 1's code with other comments and spaces, uploaded later: row 1 stays
    assert sorted(r["thingiverse_id"] for r in pool) == [1, 9, 10]
    first = next(r for r in pool if r["thingiverse_id"] == 1)
    assert first["scad"].startswith("width = 11;") and first["_file"] == "part_1.scad"
    assert rs.files("a.scad:\r\nx = 1;\r\nB.SCAD:\ncube(1);") == [("a.scad", "x = 1;\n"), ("B.SCAD", "cube(1);\n")]
    assert rs.files("x = 1;\na.scad:\ncube(1);") == []
    assert rs.files("a.scad:\n```\nx = 1;\n```\nb.scad:\n```openscad\ncube(1);\n```\n") == [("a.scad", "x = 1;\n"), ("b.scad", "cube(1);\n")]
    assert rs.licence("Public Domain") == "CC0" and rs.licence("Creative Commons - Attribution - Share Alike") is None


def test_request_text_by_rules():
    desc = (
        "<p>This is a <b>parametric</b> washer for M3 bolts. See <a href='http://x.y'>my page</a> or https://t.co/abc.</p>"
        "<p>Print Settings: 0.2 mm layers</p>"
    )
    assert rs.request_text("  Parametric   Washer. ", desc) == "Make a part: Parametric Washer. This is a parametric washer for M3 bolts. See my page or"
    assert rs.request_text("Box", "Thanks to Bob!\n\nA box with a lid.") == "Make a part: Box. A box with a lid."
    assert rs.request_text("Box", "") == "Make a part: Box."
    long = "A hook. " + "It holds things well. " * 30
    para = rs.first_paragraph(long)
    assert len(para) <= rs.MAX_PARAGRAPH and para.endswith(".")
    assert rs.first_paragraph("![img](http://a/b.png)\n\n## Remix of thing 12\n\nUpdate: v2\n\n**Clip** for cables") == "Clip for cables"


def test_build_splits_by_creator_and_keeps_only_printable_parts():
    rows = [row(i, creator=f"c{i % 5}") for i in range(1, 31)]

    def compile_many(codes):
        out = []
        for code in codes:
            w = int(code.split("=")[1].split(";")[0])
            if w % 4 == 0:
                out.append({"ok": False, "error": 'Line 2: Unknown module "foo"'})
            elif w % 4 == 1:
                out.append({"ok": True, "params": [{}], "checks": {"ok": False, "results": [{"id": "overhang", "ok": False}]}})
            else:
                out.append({"ok": True, "params": [{}], "triangles": 12, "stl_sha256": "s", "checks": {"ok": True, "results": [{"id": "closed", "ok": True}]}})
        return out

    result = rs.build(rows, compile_many, {"fetched_bytes": 1}, size=6, per_creator=2, batch=2)
    items, report = result["items"], result["report"]
    assert len(items) == 6
    per = {}
    for it in items:
        per[it["source"]["creator"]] = per.get(it["source"]["creator"], 0) + 1
        assert it["split"] == "real" and it["tier"] == "real" and it["task"] == "create" and it["facts"] == []
        assert it["source"]["url"] == f"https://www.thingiverse.com/thing:{it['source']['thingiverse_id']}"
        assert it["request"].startswith("Make a part: Washer.")
    assert max(per.values()) <= 2
    assert set(per) <= set(result["creators"]) and result["creators"] == [c for c, _ in rs.by_creator(rs.candidates(rows)[0])][: len(result["creators"])]
    assert report["left_out"] == {k: v for k, v in report["left_out"].items() if k in ("compile: Unknown module X", "checks: overhang")}
    assert report["rows"] == 6 and report["column_never_read"] == "fakeprompt"
    # the same rows give the same set
    assert rs.build(rows, compile_many, size=6, per_creator=2, batch=2)["items"] == items


def test_write_freezes_and_refuses_to_overwrite(tmp_path):
    result = {"items": [{"id": "r1-00000001", "source": {"thingiverse_id": 1, "title": "T", "creator": "c", "licence": "CC BY", "url": "u"}}], "creators": ["c"], "report": {"rows": 1, "rules": {"size": 1}}}
    with pytest.raises(ValueError):
        rs.write({**result, "report": {"rules": {"size": 2}}}, out=tmp_path / "small", hashes=tmp_path / "small.sha256")
    assert not (tmp_path / "small").exists()
    digests = rs.write(result, out=tmp_path / "real-1", hashes=tmp_path / "real-1.sha256")
    assert set(digests) == {"real-1/test.jsonl", "real-1/creators.txt", "real-1/attribution.csv"}
    assert (tmp_path / "real-1.sha256").read_text().count("\n") == 3
    assert json.loads((tmp_path / "real-1" / "test.jsonl").read_text())["id"] == "r1-00000001"
    with pytest.raises(FileExistsError):
        rs.write(result, out=tmp_path / "real-1", hashes=tmp_path / "real-1.sha256")
