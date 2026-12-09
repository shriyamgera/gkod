"""Pictures that go with a create request, for picture rows: the engine gets the site's words for a create with a
picture attached, then the pictures (see prompts.build and engines/gemini.py).

The only source so far is `reference`: the prompt's own reference part (its code in the set), compiled by the site's
compiler and drawn by the site's renderer with `gkod render --plain`, which leaves out the bed, the grid and the size
label, so the picture carries no text, no numbers and no scale. It shows the right part, so a row with it is the best
case for any picture pipeline (a ceiling for, say, a picture made from the words first), never something a visitor
would have. Pictures are PNG, at most the site's 1,024 pixels on the long side (app/src/engine/image.ts).

They are drawn again for every run into results/pictures/<source>-plain-<size>/<split>/<id>-<view>.png (git-ignored;
the renderer gives the same bytes for the same part), and each record keeps every picture's path and sha256.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from gkod_bench.data import Item
from gkod_bench.gkod import Gkod, find_node
from gkod_bench.paths import GKOD_BIN, REPO

SOURCES = ("reference",)
VIEWS = ("iso", "front", "side", "top")
# the site's longest picture side (app/src/engine/image.ts MAX_SIDE)
MAX_SIDE = 1024
MIN_SIDE = 64


class PictureError(RuntimeError):
    """A picture could not be made, so the prompt cannot be asked as the row says."""


def png_size(data: bytes) -> tuple[int, int]:
    """Width and height from a PNG's header."""
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise PictureError("not a PNG file")
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


@dataclass(frozen=True)
class PictureSource:
    source: str = "reference"
    views: tuple[str, ...] = ("iso",)
    # pixels across; the height is at most this
    size: int = MAX_SIDE
    # False: the picture goes alone, with the site's words for a picture and no request (run 10's picture-only rows)
    words: bool = True

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"There is no picture source {self.source!r}; known: {', '.join(SOURCES)}.")
        if not self.views or len(set(self.views)) != len(self.views) or any(v not in VIEWS for v in self.views):
            raise ValueError(f"Picture views are one or more of {', '.join(VIEWS)}, each once, not {list(self.views)}.")
        if not MIN_SIDE <= self.size <= MAX_SIDE:
            raise ValueError(f"A picture is {MIN_SIDE} to {MAX_SIDE} pixels across (the site's limit), not {self.size}.")

    @property
    def name(self) -> str:
        """A short name for row names: reference-iso, reference-iso-side."""
        return "-".join((self.source, *self.views)) + ("" if self.words else "-only")

    def settings(self) -> dict:
        """Saved with the row: a resumed row must send the same pictures."""
        return {
            "source": self.source,
            "views": list(self.views),
            "size": self.size,
            "mime_type": "image/png",
            "renderer": "gkod render --plain (no bed, no grid, no size label)",
            **({} if self.words else {"words": "none: the picture alone, with the site's words for a picture and no request"}),
        }

    def folder(self, results: Path, split: str) -> Path:
        return results / "pictures" / f"{self.source}-plain-{self.size}" / split

    def make(self, gkod: Gkod, item: Item, folder: Path) -> list[dict]:
        """The pictures for one create prompt, in view order, each {view, path, mime_type, sha256, width, height}."""
        if item.task != "create":
            raise ValueError(f"{item.id} is an edit; only a create takes a picture.")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="gkod-picture-") as tmp:
            stl = Path(tmp) / "part.stl"
            compiled = gkod.compile(item.row["code"], stl=stl, check=False)
            if not compiled.get("ok"):
                raise PictureError(f"The reference of {item.id} did not compile: {compiled.get('error')}")
            labels = item.row.get("labels") if isinstance(item.row.get("labels"), dict) else {}
            want = labels.get("stl_sha256")
            if want and compiled.get("stl_sha256") != want:
                raise PictureError(f"The reference of {item.id} compiled to another part than the set's label.")
            out = []
            for view in self.views:
                path = folder / f"{item.id}-{view}.png"
                out.append(self._draw(stl, path, view))
        return out

    def _draw(self, stl: Path, path: Path, view: str) -> dict:
        tmp = path.with_name(f".tmp-{path.name}")
        command = [find_node(), str(GKOD_BIN), "render", str(stl), "-o", str(tmp), "--plain", "--view", view, "--size", str(self.size), "--json"]
        try:
            done = subprocess.run(command, capture_output=True, text=True, cwd=REPO, timeout=120)
        except subprocess.TimeoutExpired:
            raise PictureError(f"gkod render took over 120 s for {path.name}") from None
        try:
            reply = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {}
        except json.JSONDecodeError:
            reply = {}
        if done.returncode != 0 or not reply.get("ok") or reply.get("grid") is not None:
            raise PictureError(f"gkod render could not draw {path.name}: {(done.stderr or done.stdout).strip()[:300]}")
        tmp.replace(path)
        data = path.read_bytes()
        width, height = png_size(data)
        return {"view": view, "path": str(path), "mime_type": "image/png", "sha256": hashlib.sha256(data).hexdigest(), "width": width, "height": height}


def parse_views(text: str) -> tuple[str, ...]:
    """"iso" or "iso,side" from the command line."""
    return tuple(v.strip() for v in text.split(",") if v.strip())
