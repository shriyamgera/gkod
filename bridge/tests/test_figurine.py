"""Figurine jobs with a fake engine: progress, the mesh, busy, bad pictures, cancel, the time limit, the memory
guard, pairing, and files outside the job folder."""

import base64
import hashlib
import json
import os
import re
import shlex
import struct
import sys
import time
import zlib
from pathlib import Path

import pytest
from conftest import CODE, HERE, alive, wait_until
from fake_figurine import glb_bytes, stl_bytes

from gkod_bridge.config import FIGURINE_BODY_BYTES, MAX_BODY_BYTES, Settings
from gkod_bridge.figurine import FigurineRunner, NotConfigured, engine_words, fill, output_problem, picture_size

PAIRED = {"X-GKod-Pairing": CODE}
STEPS_DONE = ["STEP cutout 100", "STEP shape 100", "STEP surface 100", "STEP cleanup 100", "STEP check 100"]
SITE = "https://shriyamgera.github.io"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png(width: int = 64, height: int = 64) -> bytes:
    """A real grey PNG."""
    rows = b"".join(b"\0" + b"\x80" * (width * 3) for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b"")


def png_header(width: int, height: int) -> bytes:
    """Only a PNG's header, saying it is width x height."""
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + _chunk(b"IEND", b"")


def jpeg(width: int, height: int) -> bytes:
    """The start of a JPEG: the JFIF segment, then a start of frame with the size."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + b"\x01\x11\0\x02\x11\0\x03\x11\0"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


PICTURE = png()


def engine(bridge, scenario: dict | None = None, views: bool = False, **settings) -> Path:
    """Points the bridge at the fake engine playing scenario, with any figurine settings given (and a place for
    extra views when views is true). Returns the file the engine records its starts in."""
    # a space in the path, as in the owner's own folders
    folder = bridge.fake.folder / "fake figurine"
    folder.mkdir(exist_ok=True)
    scenario_file = folder / f"scenario-{len(list(folder.glob('scenario-*.json')))}.json"
    scenario_file.write_text(json.dumps(scenario or {}))
    record = folder / "record.jsonl"
    words = shlex.join([sys.executable, str(HERE / "fake_figurine.py"), str(scenario_file), str(record)])
    bridge.settings.figurine_command = f"{words} {{input}} {{output}} {{workdir}}" + (" {views}" if views else "")
    for name, value in settings.items():
        setattr(bridge.settings, name, value)
    return record


def calls(record: Path) -> list[dict]:
    if not record.exists():
        return []
    return [json.loads(line) for line in record.read_text().splitlines() if line.strip()]


def pids(record: Path) -> list[int]:
    return [c["pid"] for c in calls(record) if "pid" in c] + [c["grandchild"] for c in calls(record) if "grandchild" in c]


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def start(client, picture: bytes = PICTURE, **extra):
    return client.post("/figurine", json={"image": b64(picture), **extra})


def view(label: str, raw: bytes = PICTURE) -> dict:
    return {"label": label, "image": b64(raw)}


def wait_state(client, job_id: str, *states: str, timeout: float = 10) -> dict:
    seen: dict = {}

    def check() -> bool:
        seen.update(client.get(f"/figurine/{job_id}").json())
        return seen.get("state") in states

    assert wait_until(check, timeout), seen
    return seen


def folders(bridge) -> list[Path]:
    return list(bridge.settings.work_root.glob("figurine-*"))


def test_a_job_reports_each_step_then_gives_the_mesh(bridge):
    record = engine(bridge, {"lines": ["STEP cutout 100", "STEP shape 50", 1.0, "STEP shape 100", "STEP surface 100", "STEP cleanup 100", "STEP check 100"]})
    with bridge.client(**PAIRED) as client:
        response = start(client)
        assert response.status_code == 202
        body = response.json()
        job_id = body["job_id"]
        assert re.fullmatch(r"[0-9a-f]{32}", job_id)
        assert body == {"job_id": job_id, "state": "running", "status_url": f"/figurine/{job_id}", "result_url": f"/figurine/{job_id}/result"}

        # half-way: the cut-out is done and the shape is half made (5 + 60 / 2)
        mid: dict = {}
        assert wait_until(lambda: mid.update(client.get(f"/figurine/{job_id}").json()) or mid.get("step") == "shape")
        assert mid["state"] == "running" and mid["pct"] == 35
        assert [step["pct"] for step in mid["steps"]] == [100, 50, 0, 0, 0]
        assert mid["result"] is None and mid["error"] is None
        not_yet = client.get(f"/figurine/{job_id}/result")
        assert not_yet.status_code == 409 and not_yet.json()["error"] == "not-ready"

        done = wait_state(client, job_id, "done")
        assert [step["name"] for step in done["steps"]] == ["cutout", "shape", "surface", "cleanup", "check"]
        assert all(step["label"] for step in done["steps"])
        assert done["pct"] == 100 and all(step["pct"] == 100 for step in done["steps"])
        assert done["result"] == {"format": "stl", "bytes": len(stl_bytes())}
        assert done["error"] is None and done["ms"] >= 1000
        assert client.get("/health").json()["figurine_busy"] is False

        mesh = client.get(f"/figurine/{job_id}/result")
    assert mesh.status_code == 200
    assert mesh.content == stl_bytes()
    assert mesh.headers["content-type"] == "model/stl"
    assert mesh.headers["content-disposition"] == f'attachment; filename="figurine-{job_id[:8]}.stl"'
    assert mesh.headers["cache-control"] == "no-store"

    # the engine got the picture, the mesh's path and its scratch folder, all in the job's own folder
    (call,) = calls(record)
    folder = bridge.settings.work_root / f"figurine-{job_id}"
    assert call["argv"] == [str(folder / "input.png"), str(folder / "result.stl"), str(folder / "work")]
    assert call["input_sha"] == hashlib.sha256(PICTURE).hexdigest()
    assert call["workdir_is_dir"] is True
    assert Path(call["cwd"]).resolve() == (folder / "work").resolve()
    assert os.stat(folder).st_mode & 0o777 == 0o700


def test_a_jpeg_picture_and_a_glb_mesh(bridge):
    record = engine(bridge, {"write": "glb"})
    with bridge.client(**PAIRED) as client:
        job_id = start(client, jpeg(300, 200), format="glb").json()["job_id"]
        assert wait_state(client, job_id, "done")["result"] == {"format": "glb", "bytes": len(glb_bytes())}
        mesh = client.get(f"/figurine/{job_id}/result")
    assert mesh.content == glb_bytes()
    assert mesh.headers["content-type"] == "model/gltf-binary"
    (call,) = calls(record)
    assert Path(call["argv"][0]).name == "input.jpg" and Path(call["argv"][1]).name == "result.glb"


def test_a_second_job_gets_409_and_cancel_stops_the_whole_tree(bridge):
    record = engine(bridge, {"lines": ["STEP cutout 50"], "hang": True})
    with bridge.client(**PAIRED) as client:
        job_id = start(client).json()["job_id"]
        assert wait_until(lambda: any("grandchild" in call for call in calls(record)))
        assert wait_state(client, job_id, "running")["step"] == "cutout"

        busy = start(client)
        assert busy.status_code == 409 and busy.json()["error"] == "busy"
        health = client.get("/health").json()
        assert health["figurine_busy"] is True and health["figurine_ready"] is True
        # a figurine job has its own slot: Claude Code jobs are not held up by it
        assert health["busy"] is False

        assert client.post(f"/figurine/{job_id}/cancel").json() == {"cancelled": True}
        status = client.get(f"/figurine/{job_id}").json()
        assert status["state"] == "cancelled"
        assert status["error"] == {"problem": "cancelled", "message": "Stopped."}
        assert client.get(f"/figurine/{job_id}/result").status_code == 409
        assert client.post(f"/figurine/{job_id}/cancel").json() == {"cancelled": False}
        assert client.get("/health").json()["figurine_busy"] is False
        assert wait_until(lambda: not any(alive(pid) for pid in pids(record)), 5)
        assert folders(bridge) == []

        # the slot is free again
        engine(bridge)
        again = start(client)
        assert again.status_code == 202
        assert wait_state(client, again.json()["job_id"], "done")["state"] == "done"


def test_a_helper_process_the_engine_leaves_behind_does_not_hold_the_job_up(bridge):
    record = engine(bridge, {"linger": True})
    began = time.monotonic()
    with bridge.client(**PAIRED) as client:
        job_id = start(client).json()["job_id"]
        assert wait_state(client, job_id, "done", "failed")["state"] == "done"
        assert client.get(f"/figurine/{job_id}/result").content == stl_bytes()
    assert time.monotonic() - began < 8
    # it is stopped with the rest of the engine's process group
    assert len(pids(record)) == 2 and wait_until(lambda: not any(alive(pid) for pid in pids(record)), 5)


def test_bad_pictures_are_refused_before_the_engine_starts(bridge):
    record = engine(bridge)
    b64 = lambda raw: base64.b64encode(raw).decode()  # noqa: E731
    cut_short = jpeg(300, 200)[:24]
    bad = [
        ({"image": "not base64!"}, 400, "not valid base64"),
        ({"image": b64(b"GIF89a" + b"\0" * 64)}, 400, "JPEG or PNG"),
        ({"image": b64(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)}, 400, "cannot be read"),
        ({"image": b64(cut_short)}, 400, "cannot be read"),
        ({"image": b64(png_header(32, 400))}, 400, "too small"),
        ({"image": b64(png_header(5000, 400))}, 400, "too big"),
        ({"image": b64(jpeg(4097, 100))}, 400, "too big"),
        ({"image": b64(PICTURE), "format": "obj"}, 400, ""),
        ({"image": b64(PICTURE), "path": "/etc/passwd"}, 400, ""),
        ({}, 400, ""),
        ({"image": b64(PICTURE + b"\0" * (4 * 1024 * 1024))}, 413, "over 4 MB"),
    ]
    with bridge.client(**PAIRED) as client:
        for body, status, words in bad:
            response = client.post("/figurine", json=body)
            assert response.status_code == status, body.get("image", "")[:40]
            assert words in response.json()["message"]
    assert calls(record) == []
    assert folders(bridge) == []


def test_the_time_limit_stops_the_engine_even_if_it_ignores_sigterm(bridge):
    record = engine(bridge, {"lines": ["STEP cutout 10"], "hang": True, "ignore_term": True}, figurine_timeout_s=1.5)
    began = time.monotonic()
    with bridge.client(**PAIRED) as client:
        job_id = start(client).json()["job_id"]
        status = wait_state(client, job_id, "failed")
    assert time.monotonic() - began < 1.5 + bridge.settings.kill_grace_s + 3
    assert status["error"]["problem"] == "timeout"
    assert "1.5 seconds" in status["error"]["message"]
    assert pids(record) and wait_until(lambda: not any(alive(pid) for pid in pids(record)), 5)
    assert folders(bridge) == []


def test_the_memory_guard_stops_an_engine_that_uses_too_much(bridge):
    # a Python process starts well under 64 MB, then this one takes 96 MB more
    record = engine(bridge, {"hold_mb": 96, "hang": True}, figurine_max_mb=64, figurine_poll_s=0.1)
    with bridge.client(**PAIRED) as client:
        job_id = start(client).json()["job_id"]
        status = wait_state(client, job_id, "failed")
    assert status["error"]["problem"] == "out-of-memory"
    assert "more than 64 MB" in status["error"]["message"]
    assert any("holding" in call for call in calls(record))
    assert pids(record) and wait_until(lambda: not any(alive(pid) for pid in pids(record)), 5)


def test_engine_failures_are_plain(bridge, capsys):
    bridge.settings.log = True
    expected = [
        ({"exit": 3, "stderr": "Traceback: /Users/someone/secret/model.py line 12"}, "engine-failed"),
        ({"write": "none"}, "no-output"),
        ({"write": "garbage"}, "bad-output"),
    ]
    with bridge.client(**PAIRED) as client:
        for scenario, problem in expected:
            engine(bridge, scenario)
            job_id = start(client).json()["job_id"]
            status = wait_state(client, job_id, "failed")
            assert status["error"]["problem"] == problem, scenario
            # the engine's own words (paths and all) never reach the page
            assert "secret" not in json.dumps(status)
            assert client.get(f"/figurine/{job_id}/result").status_code == 409
    assert folders(bridge) == []
    # the owner sees the end of the engine's error output in the bridge's terminal
    terminal = capsys.readouterr().out
    assert "figurine: engine-failed after" in terminal and "/Users/someone/secret/model.py" in terminal
    assert "figurine: no-output after" in terminal and "figurine: bad-output after" in terminal


def test_without_a_usable_engine_jobs_are_refused(bridge, tmp_path):
    with bridge.client(**PAIRED) as client:
        assert client.get("/health").json()["figurine_ready"] is False
        refused = start(client)
        assert refused.status_code == 503
        assert refused.json()["error"] == "not-configured" and "FIGURINE_COMMAND" in refused.json()["message"]
        for command, words in (
            (f"{tmp_path / 'no-such-engine'} {{input}} {{output}}", "not found"),
            (f"{sys.executable} run.py {{input}}", "{output}"),
        ):
            bridge.settings.figurine_command = command
            refused = start(client)
            assert refused.status_code == 503 and words in refused.json()["message"]
            assert client.get("/health").json()["figurine_ready"] is False
    assert folders(bridge) == []


def test_figurine_endpoints_need_the_pairing_code_and_an_allowed_origin(bridge):
    record = engine(bridge)
    with bridge.client(**PAIRED) as client:
        job_id = start(client).json()["job_id"]
        wait_state(client, job_id, "done")
    routes = [("POST", "/figurine"), ("GET", f"/figurine/{job_id}"), ("GET", f"/figurine/{job_id}/result"), ("POST", f"/figurine/{job_id}/cancel")]
    body = {"image": base64.b64encode(PICTURE).decode()}
    for headers, status in (({}, 401), ({"X-GKod-Pairing": "WRNG-CODE-2345"}, 401), ({**PAIRED, "Origin": "https://evil.example"}, 403)):
        with bridge.client(**headers) as client:
            for method, path in routes:
                response = client.request(method, path, json=body if method == "POST" else None)
                assert response.status_code == status, (method, path, headers)
                assert "solid" not in response.text and "fake figurine" not in response.text
    with bridge.client(Origin=SITE) as client:
        preflight = client.options("/figurine", headers={"Access-Control-Request-Method": "POST", "Access-Control-Request-Private-Network": "true"})
        assert preflight.status_code == 204
        assert preflight.headers["access-control-allow-private-network"] == "true"
    with bridge.client(**PAIRED, Origin=SITE) as client:
        mesh = client.get(f"/figurine/{job_id}/result")
        assert mesh.status_code == 200 and mesh.headers["access-control-allow-origin"] == SITE
    # only the paired job ran
    assert len(calls(record)) == 1


def test_files_outside_the_job_folder_are_never_served(bridge, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET " * 20)
    # an engine that leaves a link to another file instead of a mesh
    engine(bridge, {"write": "symlink", "target": str(secret)})
    with bridge.client(**PAIRED) as client:
        linked = start(client).json()["job_id"]
        assert wait_state(client, linked, "failed")["error"]["problem"] == "bad-output"
        assert client.get(f"/figurine/{linked}/result").status_code == 409

        engine(bridge)
        job_id = start(client).json()["job_id"]
        wait_state(client, job_id, "done")
        tries = [
            "/figurine/..%2F..%2F..%2Fetc%2Fpasswd",
            "/figurine/..%2F..%2F..%2Fetc%2Fpasswd/result",
            f"/figurine/..%2F{job_id}/result",
            f"/figurine/{job_id}%2F..%2F..%2Fsecret.txt/result",
            f"/figurine/{job_id.upper()}/result",
            f"/figurine/figurine-{job_id}/result",
            f"/figurine/{job_id}0/result",
            f"/figurine/{'0' * 32}/result",
            f"/figurine/{'0' * 32}",
        ]
        for path in tries:
            response = client.get(path)
            assert response.status_code == 404, path
            assert "root:" not in response.text and "TOP SECRET" not in response.text
        assert client.post(f"/figurine/{'0' * 32}/cancel").status_code == 404

        # the mesh is checked again as it is handed out: swapped for a link after the job, it is not served
        mesh = bridge.settings.work_root / f"figurine-{job_id}" / "result.stl"
        mesh.unlink()
        mesh.symlink_to(secret)
        response = client.get(f"/figurine/{job_id}/result")
        assert response.status_code == 404 and "TOP SECRET" not in response.text


def test_only_the_last_result_is_kept_and_only_for_a_while(bridge):
    engine(bridge)
    with bridge.client(**PAIRED) as client:
        first = start(client).json()["job_id"]
        wait_state(client, first, "done")
        second = start(client).json()["job_id"]
        # the next job clears the last one
        assert client.get(f"/figurine/{first}").status_code == 404
        assert not (bridge.settings.work_root / f"figurine-{first}").exists()
        wait_state(client, second, "done")
        bridge.settings.figurine_keep_s = 0.2
        time.sleep(0.4)
        assert client.get(f"/figurine/{second}").status_code == 404
    assert folders(bridge) == []


# The pieces on their own


def test_the_engine_command_needs_its_placeholders_and_a_program(tmp_path):
    words = engine_words(f"{shlex.quote(sys.executable)} run.py --in {{input}} --out={{output}} --work {{workdir}}")
    assert words[0] == sys.executable
    filled = fill(words, {"input": "/a b/in put.png", "output": "/a b/result.stl", "workdir": "/a b/work"})
    # a path with spaces stays one word, and a placeholder inside a word is filled in there
    assert filled[1:] == ["run.py", "--in", "/a b/in put.png", "--out=/a b/result.stl", "--work", "/a b/work"]
    for template in (None, "", "   ", f"{sys.executable} {{input}}", f"{sys.executable} {{output}}", "{input} {output}", f"{sys.executable} 'unclosed {{input}} {{output}}"):
        with pytest.raises(NotConfigured):
            engine_words(template)
    with pytest.raises(NotConfigured, match="not found"):
        engine_words(f"{tmp_path / 'missing'} {{input}} {{output}}")


def test_picture_sizes_come_from_the_header():
    assert picture_size(png(80, 64), "image/png") == (80, 64)
    assert picture_size(jpeg(300, 200), "image/jpeg") == (300, 200)
    # fill bytes before a marker are allowed
    padded = jpeg(300, 200)
    padded = padded[:2] + b"\xff\xff" + padded[2:]
    assert picture_size(padded, "image/jpeg") == (300, 200)
    assert picture_size(jpeg(300, 200)[:24], "image/jpeg") is None
    assert picture_size(b"\xff\xd8" + b"\x00" * 30, "image/jpeg") is None
    assert picture_size(b"\x89PNG\r\n\x1a\n", "image/png") is None


def test_only_real_meshes_in_the_job_folder_pass(tmp_path):
    folder = tmp_path / "job"
    folder.mkdir()

    def problem(name: str, data: bytes | None, fmt: str = "stl") -> str | None:
        path = folder / name
        if data is not None:
            path.write_bytes(data)
        return output_problem(path, folder, fmt)

    good = stl_bytes(3)
    assert problem("a.stl", good) is None
    assert problem("b.stl", good[:-1]) == "bad-output"
    assert problem("c.stl", b"solid part\n facet normal 0 0 1\n outer loop\n endloop\n endfacet\nendsolid part\n") is None
    assert problem("d.stl", b"") == "bad-output"
    assert problem("e.stl", b"x" * 200) == "bad-output"
    assert problem("f.glb", glb_bytes(), "glb") is None
    assert problem("g.glb", glb_bytes() + b"\0\0\0\0", "glb") == "bad-output"
    assert problem("h.glb", good, "glb") == "bad-output"
    assert problem("missing.stl", None) == "no-output"
    (tmp_path / "outside.stl").write_bytes(good)
    (folder / "link.stl").symlink_to(tmp_path / "outside.stl")
    assert problem("link.stl", None) == "bad-output"
    (folder / "sub").mkdir()
    (folder / "sub" / "deep.stl").write_bytes(good)
    assert output_problem(folder / "sub" / "deep.stl", folder, "stl") == "bad-output"
    assert problem("sub", None) == "bad-output"


def test_left_over_figurine_folders_are_deleted_at_start(tmp_path):
    runner = FigurineRunner(Settings(pairing_code=CODE, work_root=tmp_path, figurine_command=None))
    (tmp_path / "figurine-0123456789abcdef0123456789abcdef").mkdir()
    (tmp_path / "job-abc").mkdir()
    runner.clean_folders()
    assert [path.name for path in tmp_path.iterdir()] == ["job-abc"]


# Extra views: up to three real pictures of the same subject from its left, back and right


def test_extra_views_reach_the_engine_one_word_each(bridge):
    record = engine(bridge, views=True)
    right, back = png(80, 64), jpeg(300, 200)
    with bridge.client(**PAIRED) as client:
        health = client.get("/health").json()
        assert health["figurine_ready"] is True and health["figurine_views"] is True
        response = start(client, views=[view("right", right), {"label": "back", "image": "data:image/jpeg;base64," + b64(back)}])
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        assert wait_state(client, job_id, "done")["result"] == {"format": "stl", "bytes": len(stl_bytes())}
    (call,) = calls(record)
    folder = bridge.settings.work_root / f"figurine-{job_id}"
    # each view is saved in the job folder (owner-only) and named by its label, in left/back/right order
    assert call["argv"] == [
        str(folder / "input.png"),
        str(folder / "result.stl"),
        str(folder / "work"),
        f"back={folder / 'view-back.jpg'}",
        f"right={folder / 'view-right.png'}",
    ]
    assert call["views"]["right"]["sha"] == hashlib.sha256(right).hexdigest()
    assert call["views"]["back"]["sha"] == hashlib.sha256(back).hexdigest()
    assert {v["mode"] for v in call["views"].values()} == {"0o600"}
    assert call["input_sha"] == hashlib.sha256(PICTURE).hexdigest()


def test_a_job_without_views_runs_the_engine_as_before(bridge):
    record = engine(bridge, views=True)
    with bridge.client(**PAIRED) as client:
        for extra in ({}, {"views": []}, {"views": None}):
            job_id = start(client, **extra).json()["job_id"]
            assert wait_state(client, job_id, "done")["state"] == "done"
    # the {views} word is left out altogether
    assert [len(call["argv"]) for call in calls(record)] == [3, 3, 3]
    assert all(call["views"] == {} for call in calls(record))


def test_bad_views_are_refused_before_the_engine_starts(bridge):
    record = engine(bridge, views=True)
    bad = [
        ([view("top")], 400, "Unknown view 'top'"),
        ([view("front")], 400, "Unknown view 'front'"),
        ([view("left"), view("left")], 400, "two left views"),
        ([view("left"), view("back"), view("right"), view("left")], 400, "At most 3 extra views"),
        ([{"label": "left", "image": "not base64!"}], 400, "The left view: the picture is not valid base64"),
        ([view("back", b"GIF89a" + b"\0" * 64)], 400, "The back view: the picture must be a JPEG or PNG"),
        ([view("back", png_header(32, 400))], 400, "The back view: the picture is too small"),
        ([view("right", jpeg(4097, 100))], 400, "The right view: the picture is too big"),
        ([view("right", PICTURE + b"\0" * (4 * 1024 * 1024))], 413, "The right view: the picture is over 4 MB"),
        ([{"label": "left"}], 400, ""),
        ([{**view("left"), "path": "/etc/passwd"}], 400, ""),
        ("left", 400, ""),
    ]
    with bridge.client(**PAIRED) as client:
        for views, status, words in bad:
            response = start(client, views=views)
            assert response.status_code == status, views
            assert words in response.json()["message"], response.json()
    assert calls(record) == []
    assert folders(bridge) == []


def test_views_need_an_engine_that_takes_them(bridge):
    record = engine(bridge)
    with bridge.client(**PAIRED) as client:
        health = client.get("/health").json()
        assert health["figurine_ready"] is True and health["figurine_views"] is False
        refused = start(client, views=[view("back")])
        assert refused.status_code == 503 and refused.json()["error"] == "no-views"
        assert "{views}" in refused.json()["message"]
        assert calls(record) == [] and folders(bridge) == []
        # the picture alone still goes
        job_id = start(client).json()["job_id"]
        assert wait_state(client, job_id, "done")["state"] == "done"
        # no engine at all: that is said first
        bridge.settings.figurine_command = None
        refused = start(client, views=[view("back")])
        assert refused.status_code == 503 and refused.json()["error"] == "not-configured"
        assert client.get("/health").json()["figurine_views"] is False


def test_a_figurine_job_may_carry_four_big_pictures(bridge):
    record = engine(bridge, views=True)
    big = PICTURE + b"\0" * (4 * 1024 * 1024 - len(PICTURE) - 16)
    with bridge.client(**PAIRED) as client:
        response = start(client, big, views=[view(label, big) for label in ("right", "left", "back")])
        assert response.status_code == 202, response.text
        assert wait_state(client, response.json()["job_id"], "done")["state"] == "done"
        # beyond that the body is refused before it is read, and every other path keeps the smaller cap
        headers = {"content-type": "application/json"}
        too_big = client.post("/figurine", content=b" " * (FIGURINE_BODY_BYTES + 1), headers=headers)
        assert too_big.status_code == 413 and too_big.json()["error"] == "too-big"
        assert client.post("/run", content=b" " * (MAX_BODY_BYTES + 1), headers=headers).status_code == 413
    (call,) = calls(record)
    assert list(call["views"]) == ["left", "back", "right"]


def test_the_views_placeholder_is_a_word_on_its_own():
    words = engine_words(f"{shlex.quote(sys.executable)} run.py --in {{input}} --out {{output}} --views {{views}}")
    values = {"input": "/a b/input.png", "output": "/a b/result.stl", "workdir": "/a b/work"}
    views = {"right": "/a b/view-right.png", "left": "/a b/view {input}.jpg"}
    # one word per view, in left/back/right order, and a path is never filled in again
    assert fill(words, values, views)[-3:] == ["--views", "left=/a b/view {input}.jpg", "right=/a b/view-right.png"]
    # no views: no word at all
    assert fill(words, values) == [sys.executable, "run.py", "--in", "/a b/input.png", "--out", "/a b/result.stl", "--views"]
    for template in (f"{sys.executable} {{input}} {{output}} --views={{views}}", "{views} {input} {output}"):
        with pytest.raises(NotConfigured):
            engine_words(template)


def test_a_job_may_name_its_engine_and_bring_its_settings(bridge, monkeypatch):
    record = engine(bridge, views=False)
    # the owner-only engine: the same fake, run through env so the record says which command ran
    hunyuan = shlex.join(["env", "FAKE_ENGINE_NAME=hunyuan"]) + " " + bridge.settings.figurine_command + " {views}"
    monkeypatch.setenv("GKOD_FIGURINE_MODE", "plinth")
    monkeypatch.delenv("GKOD_FIGURINE_INK", raising=False)
    with bridge.client(**PAIRED) as client:
        assert client.get("/health").json()["figurine_engines"] == [{"name": "trellis", "views": False}]
        refused = start(client, engine="hunyuan")
        assert refused.status_code == 503 and "FIGURINE_COMMAND_HUNYUAN" in refused.json()["message"]

        bridge.settings.figurine_command_hunyuan = hunyuan
        health = client.get("/health").json()
        assert health["figurine_engines"] == [{"name": "trellis", "views": False}, {"name": "hunyuan", "views": True}]
        assert health["figurine_ready"] is True and health["figurine_views"] is False

        job_id = start(client, engine="trellis", mode="flat", ink="engrave").json()["job_id"]
        assert wait_state(client, job_id, "done")["state"] == "done"
        job_id = start(client, engine="hunyuan", views=[view("back")], ink="off").json()["job_id"]
        assert wait_state(client, job_id, "done")["state"] == "done"
        # without settings the engine keeps the bridge's own environment; with Hunyuan set up, a job that names no
        # engine goes to it (the owner's demos)
        job_id = start(client).json()["job_id"]
        assert wait_state(client, job_id, "done")["state"] == "done"

        for bad in ({"engine": "meshy"}, {"mode": "sideways"}, {"ink": "paint"}):
            refused = start(client, **bad)
            assert refused.status_code == 400 and refused.json()["error"] == "bad-request"
    first, second, third = calls(record)
    assert first["engine_name"] is None and first["settings"] == {"GKOD_FIGURINE_MODE": "flat", "GKOD_FIGURINE_INK": "engrave", "GKOD_FIGURINE_HEIGHT": None}
    assert second["engine_name"] == "hunyuan" and second["settings"] == {"GKOD_FIGURINE_MODE": "plinth", "GKOD_FIGURINE_INK": "off", "GKOD_FIGURINE_HEIGHT": None}
    assert len(second["argv"]) == 4 and second["argv"][3].startswith("back=")
    assert third["engine_name"] == "hunyuan" and third["settings"] == {"GKOD_FIGURINE_MODE": "plinth", "GKOD_FIGURINE_INK": None, "GKOD_FIGURINE_HEIGHT": None}


def test_only_the_owner_only_engine_set_up_still_counts_as_ready(bridge):
    engine(bridge)
    bridge.settings.figurine_command_hunyuan, bridge.settings.figurine_command = bridge.settings.figurine_command, None
    with bridge.client(**PAIRED) as client:
        health = client.get("/health").json()
        assert health["figurine_ready"] is True and health["figurine_engines"] == [{"name": "hunyuan", "views": False}]
        refused = start(client, engine="trellis")
        assert refused.status_code == 503 and refused.json()["error"] == "not-configured"
        # a job that names no engine goes to Hunyuan, the one set up
        job_id = start(client).json()["job_id"]
        assert wait_state(client, job_id, "done")["state"] == "done"


PARTS_REPORT = {
    "settings": {"mode": "parts"},
    "prep": {"out": {"stl": "/private/secret/work/print/figurine.stl"}},
    "parts_summary": {
        "all_pass": False,
        "plates": 1,
        "pieces": [
            {"name": "part1-bottom", "kind": "slab", "pose": "upright on its base", "size_mm": [40, 30, 20.25], "passes": True,
             "sag_area_mm2": 0.0, "joints": ["peg 4 mm + key on cut 1"], "plate": 1},
            {"name": "part2-top", "kind": "slab", "pose": "upside down on cut 1", "size_mm": [38, 28, 30], "passes": False,
             "sag_area_mm2": 12.5, "joints": ["socket on cut 1", "/Users/owner/secret.stl"], "plate": 1},
            {"name": "../../etc", "kind": "slab", "pose": "x", "passes": True},
            {"name": "ring", "kind": "spaceship", "pose": "laid flat at /tmp/x", "passes": "yes", "plate": True},
        ],
        "joints": [
            {"cut": 1, "kind": "peg", "pieces": ["part1-bottom", "part2-top"], "carrier": "part1-bottom", "peg_mm": 4.0, "key": True},
            {"cut": 2, "kind": "dowels", "pieces": ["part2-top", "head"], "count": 2, "dowel_mm": 3},
            {"cut": 3, "kind": "glue", "pieces": ["head", "/etc/passwd"]},
            {"cut": 4, "kind": "magic"},
        ],
        "still_sagging": [{"name": "part2-top", "sag_area_mm2": 12.5}, {"name": "a b"}],
    },
}


def test_a_parts_job_gets_its_views_its_summary_a_longer_limit_and_its_height(bridge):
    # one second of time limit: a parts job gets the parts step's extra time on top, so it finishes
    record = engine(bridge, {"lines": [1.5, *STEPS_DONE], "report": PARTS_REPORT, "views_out": {"assembled": 3, "exploded": 4}},
                    figurine_timeout_s=1)
    with bridge.client(**PAIRED) as client:
        for bad in (10, 500, "tall"):
            refused = start(client, mode="parts", height=bad)
            assert refused.status_code == 400 and refused.json()["error"] == "bad-request"
        job_id = start(client, mode="parts", height=120).json()["job_id"]
        done = wait_state(client, job_id, "done", "failed")
        assert done["state"] == "done", done
        # only known fields, plain names and words: no paths, nothing else from the report
        assert done["parts"] == {
            "all_pass": False,
            "plates": 1,
            "pieces": [
                {"name": "part1-bottom", "kind": "slab", "pose": "upright on its base", "size_mm": [40, 30, 20.25], "passes": True,
                 "sag_area_mm2": 0.0, "joints": ["peg 4 mm + key on cut 1"], "plate": 1},
                {"name": "part2-top", "kind": "slab", "pose": "upside down on cut 1", "size_mm": [38, 28, 30], "passes": False,
                 "sag_area_mm2": 12.5, "joints": ["socket on cut 1"], "plate": 1},
                {"name": "ring", "kind": None, "pose": None, "size_mm": None, "passes": False, "sag_area_mm2": None,
                 "joints": [], "plate": None},
            ],
            "joints": [
                {"cut": 1, "kind": "peg", "pieces": ["part1-bottom", "part2-top"], "carrier": "part1-bottom", "peg_mm": 4.0, "key": True},
                {"cut": 2, "kind": "dowels", "pieces": ["part2-top", "head"], "count": 2, "dowel_mm": 3.0},
                {"cut": 3, "kind": "glue", "pieces": ["head"]},
            ],
            "still_sagging": [{"name": "part2-top", "sag_area_mm2": 12.5}],
        }
        assert "secret" not in json.dumps(done)
        for view, triangles in (("assembled", 3), ("exploded", 4)):
            got = client.get(f"/figurine/{job_id}/result/{view}")
            assert got.status_code == 200 and got.headers["content-type"] == "model/stl"
            assert got.content == stl_bytes(triangles)
        assert client.get(f"/figurine/{job_id}/result/plate").status_code == 404
        assert client.get(f"/figurine/{job_id}/result").content == stl_bytes()

        # the same engine without parts: no summary, no views, and the one second limit holds
        job_id = start(client).json()["job_id"]
        ended = wait_state(client, job_id, "failed", "done")
        assert ended["state"] == "failed" and ended["error"]["problem"] == "timeout"
        assert "parts" not in ended
    (parts_call, *_) = [c for c in calls(record) if "settings" in c]
    assert parts_call["settings"]["GKOD_FIGURINE_MODE"] == "parts" and parts_call["settings"]["GKOD_FIGURINE_HEIGHT"] == "120"


def test_a_job_without_parts_answers_as_before_and_has_no_views(bridge):
    engine(bridge, {"report": PARTS_REPORT, "views_out": {"assembled": 3}})
    with bridge.client(**PAIRED) as client:
        job_id = start(client, mode="plinth").json()["job_id"]
        done = wait_state(client, job_id, "done")
        assert set(done) == {"job_id", "state", "step", "pct", "steps", "ms", "result", "error"}
        missing = client.get(f"/figurine/{job_id}/result/assembled")
        assert missing.status_code == 404 and missing.json()["error"] == "no-view"


def test_a_job_that_names_no_engine_goes_to_trellis_without_hunyuan(bridge):
    record = engine(bridge)
    with bridge.client(**PAIRED) as client:
        job_id = start(client).json()["job_id"]
        assert wait_state(client, job_id, "done")["state"] == "done"
    (call,) = [c for c in calls(record) if "argv" in c]
    assert call["engine_name"] is None
