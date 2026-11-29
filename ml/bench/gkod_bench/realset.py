"""The real-world test set: Thingiverse Customizer parts from the redcathode/thingiverse-openscad dataset on Hugging
Face, made by people, scored only at the final run.

The rules (owner decision 28 Nov 2026; research/gkod-real-data-sources.md):

- One parquet file at a pinned revision, read over HTTP range requests. Only the byte ranges of the allowed columns
  are fetched. The `fakeprompt` column (written by Gemini) is never downloaded: every range is checked against that
  column's chunks before it is fetched, and the build fails if one would touch them. The footer (the file's table of
  contents) is read whole; it can carry a short min/max sample per column, which is never looked at or kept.
- The `scad` column holds each file under a `name.scad:` line, inside a markdown code fence; a thing with more than one
  file is left out (which file is the part is not known), and the line and the fence are taken off the one file.
- Kept: licence CC BY, CC0 or BSD (no share-alike, no non-commercial); uploaded before 30 Nov 2022; at least one
  Customizer line (`name = number; // [`); no `include <` or `use <`; one row per normalized code (remixes are common,
  the earliest upload stays).
- Split by creator: creators in sha256 order of a fixed salt plus the name; of each, the first PER_CREATOR + 2 rows in
  Thingiverse id order are compiled and at most PER_CREATOR stay, until the set has SIZE parts. Every creator looked at goes on the creator list, so no row of theirs can go into training.
- Each reference is compiled and checked with the site's tools at its default values. A row stays only if it compiles
  and passes all four print checks, so a printable answer exists for every request. The reasons for the rest are
  counted in the build report.
- The request is made from the human title and the description by fixed rules (request_text), never by a model.
- One attribution line per row: Thingiverse id, creator, licence, URL.

The builder prints counts only. The rows stay away from whoever writes generator templates or few-shot examples.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from gkod_bench.paths import REPO

DATASET = "redcathode/thingiverse-openscad"
REVISION = "2b4206aae3af7740100a2f0e979dd9cb66cd77f0"
PARQUET = "data/train-00000-of-00001.parquet"
ALLOWED = ("thingiverse_id", "name", "description", "license", "creator_name", "added", "scad")
BANNED = "fakeprompt"

NAME = "real-1"
SALT = "gkod-real-1"
SIZE = 200
PER_CREATOR = 2
BEFORE = datetime(2022, 11, 30, tzinfo=timezone.utc)
OUT = REPO / "data" / "sets" / NAME
HASHES = REPO / "datagen" / f"{NAME}.sha256"

FILE_LINE = re.compile(r"^[^\s]+\.scad:[ \t]*$", re.M | re.I)
CUSTOMIZER = re.compile(r"^\s*[A-Za-z_]\w*\s*=\s*-?\d+(\.\d+)?\s*;\s*//\s*\[", re.M)
LIBRARY = re.compile(r"^\s*(include|use)\s*<", re.M)
MAX_PARAGRAPH = 300


class BannedRange(RuntimeError):
    """A read would have touched the bytes of the banned column."""


# --- reading the parquet file without the banned column --------------------------------------------------------


def overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    """Whether the half-open byte ranges [start, end) share a byte."""
    return a[0] < b[1] and b[0] < a[1]


def merge(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def chunk_range(column) -> tuple[int, int]:
    """The bytes of one column chunk: from its first page (dictionary page if there is one) for its compressed size."""
    start = column.data_page_offset
    if column.has_dictionary_page and column.dictionary_page_offset is not None and 0 < column.dictionary_page_offset < start:
        start = column.dictionary_page_offset
    return start, start + column.total_compressed_size


def column_ranges(metadata) -> dict[str, list[tuple[int, int]]]:
    """Every column's chunk ranges, by column name, over all row groups."""
    out: dict[str, list[tuple[int, int]]] = {}
    for g in range(metadata.num_row_groups):
        group = metadata.row_group(g)
        for c in range(group.num_columns):
            column = group.column(c)
            out.setdefault(column.path_in_schema, []).append(chunk_range(column))
    return out


@dataclass
class Fetcher:
    """Byte ranges of one remote file, fetched with HTTP Range requests and refused if they touch a banned range."""

    get: object  # (start, end) -> bytes, end exclusive
    size: int
    banned: list[tuple[int, int]] = field(default_factory=list)
    fetched: list[tuple[int, int]] = field(default_factory=list)

    def fetch(self, start: int, end: int) -> bytes:
        if not 0 <= start < end <= self.size:
            raise ValueError(f"bytes {start}-{end} are outside the file (size {self.size})")
        for b in self.banned:
            if overlaps((start, end), b):
                raise BannedRange(f"bytes {start}-{end} would touch the {BANNED} column ({b[0]}-{b[1]})")
        data = self.get(start, end)
        if len(data) != end - start:
            raise IOError(f"asked for {end - start} bytes at {start}, got {len(data)}")
        self.fetched.append((start, end))
        return data


class Sparse(io.RawIOBase):
    """A read-only file of known size that holds only some byte ranges. Reading anywhere else fetches it through the
    Fetcher, which refuses banned ranges."""

    def __init__(self, fetcher: Fetcher):
        self.fetcher = fetcher
        self.pos = 0
        self.blocks: list[tuple[int, bytes]] = []

    def hold(self, start: int, end: int) -> None:
        self.blocks.append((start, self.fetcher.fetch(start, end)))

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = {0: 0, 1: self.pos, 2: self.fetcher.size}[whence] + offset
        return self.pos

    def size(self) -> int:
        return self.fetcher.size

    def read(self, n: int = -1) -> bytes:
        end = self.fetcher.size if n is None or n < 0 else min(self.fetcher.size, self.pos + n)
        if end <= self.pos:
            return b""
        for start, data in self.blocks:
            if start <= self.pos and end <= start + len(data):
                out = data[self.pos - start:end - start]
                self.pos = end
                return out
        self.hold(self.pos, end)
        return self.read(n)

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)


def footer(fetcher: Fetcher):
    """The parquet metadata, from exactly the footer bytes: the last 8 bytes give its length."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    tail = fetcher.fetch(fetcher.size - 8, fetcher.size)
    if tail[4:] != b"PAR1":
        raise ValueError("not a parquet file")
    length = int.from_bytes(tail[:4], "little")
    meta = fetcher.fetch(fetcher.size - 8 - length, fetcher.size - 8)
    return pq.read_metadata(pa.BufferReader(b"PAR1" + meta + tail))


def read_allowed(fetcher: Fetcher) -> tuple[list[dict], dict]:
    """The allowed columns of every row, and a note of what was fetched."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    metadata = footer(fetcher)
    ranges = column_ranges(metadata)
    names = set(ranges)
    missing = [c for c in ALLOWED if c not in names]
    if missing or BANNED not in names:
        raise ValueError(f"unexpected columns: missing {missing}, banned column present: {BANNED in names}")
    fetcher.banned = merge(ranges[BANNED])
    sparse = Sparse(fetcher)
    for start, end in merge([r for c in ALLOWED for r in ranges[c]]):
        sparse.hold(start, end)
    table = pq.ParquetFile(pa.PythonFile(sparse, mode="r"), metadata=metadata, pre_buffer=False).read(columns=list(ALLOWED), use_threads=False)
    if table.column_names != list(ALLOWED):
        raise ValueError(f"read columns {table.column_names}")
    rows = table.to_pylist()
    touched = [r for r in fetcher.fetched for b in fetcher.banned if overlaps(r, b)]
    if touched:
        raise BannedRange(f"fetched ranges touch the {BANNED} column: {touched}")
    group = metadata.row_group(0)
    banned_index = [group.column(c).path_in_schema for c in range(group.num_columns)].index(BANNED)
    note = {
        "file_bytes": fetcher.size,
        "fetched_bytes": sum(e - s for s, e in fetcher.fetched),
        "fetched_ranges": len(fetcher.fetched),
        "banned_bytes_fetched": 0,
        "banned_column_bytes": sum(e - s for s, e in fetcher.banned),
        "banned_column_footer_stats": any(metadata.row_group(g).column(banned_index).is_stats_set for g in range(metadata.num_row_groups)),
        "row_groups": metadata.num_row_groups,
        "rows": metadata.num_rows,
    }
    return rows, note


def hub_fetcher() -> Fetcher:
    """A Fetcher for the pinned parquet file on the Hugging Face Hub (official download URL, no login)."""
    from huggingface_hub import hf_hub_url
    from huggingface_hub.utils import get_session

    url = hf_hub_url(DATASET, PARQUET, repo_type="dataset", revision=REVISION)
    session = get_session()

    def get(start: int, end: int) -> bytes:
        reply = session.get(url, headers={"Range": f"bytes={start}-{end - 1}"}, follow_redirects=True, timeout=60)
        if reply.status_code != 206:
            raise IOError(f"range request answered {reply.status_code}, not 206 (partial content)")
        return reply.content

    head = session.get(url, headers={"Range": "bytes=0-3"}, follow_redirects=True, timeout=60)
    if head.status_code != 206 or head.content != b"PAR1":
        raise IOError(f"the parquet file did not answer a range request ({head.status_code})")
    size = int(head.headers["content-range"].rsplit("/", 1)[1])
    return Fetcher(get=get, size=size)


# --- rules -----------------------------------------------------------------------------------------------------

LICENCES = {
    "Creative Commons - Attribution": "CC BY",
    "Creative Commons - Public Domain Dedication": "CC0",
    "Public Domain": "CC0",
    "BSD License": "BSD",
}


def licence(value: str | None) -> str | None:
    """The short name of an allowed licence, or None."""
    return LICENCES.get((value or "").strip())


def uploaded(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def files(scad: str) -> list[tuple[str, str]]:
    """The files of a thing: (name, code) for each `name.scad:` line and the code below it, with Unix line ends."""
    text = (scad or "").replace("\r\n", "\n").replace("\r", "\n")
    marks = list(FILE_LINE.finditer(text))
    if not marks or text[: marks[0].start()].strip():
        return []
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((m.group(0).strip().rstrip(":"), unfence(text[m.end():end])))
    return out


def unfence(block: str) -> str:
    """The code inside a markdown fence (```, or ```openscad), or the block as it is if it has no fence."""
    lines = block.strip("\n").split("\n")
    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
    return "\n".join(lines).strip("\n") + "\n"


def normalized(code: str) -> str:
    """The code without comments and whitespace, for finding copies."""
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    return re.sub(r"\s+", "", code)


def plain(text: str) -> str:
    """HTML and markdown taken out, URLs dropped, spaces collapsed. Paragraph breaks stay as blank lines."""
    text = html.unescape(text or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+|www\.\S+", " ", text)
    text = re.sub(r"(?m)^\s*(#+|[-*>]+)\s+", "", text)
    text = re.sub(r"[*_`]{1,3}", "", text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


SKIP_PARAGRAPH = re.compile(r"(?i)^(print(ing|er)? settings|thanks?\b|thank you|update[ds]?\b|edit(ed)?\b|v\d|version\b|changelog|instructions\b|notes?:|remix(ed)? (of|from)\b|this is a remix|inspired by)")


def first_paragraph(description: str) -> str:
    """The first paragraph of the description that is not print settings, thanks, an update note or a remix note,
    cut at a sentence end to at most MAX_PARAGRAPH characters."""
    for para in plain(description).split("\n\n"):
        para = re.sub(r"\s+", " ", para).strip()
        if len(para) < 3 or SKIP_PARAGRAPH.match(para):
            continue
        if len(para) <= MAX_PARAGRAPH:
            return para
        cut = para[:MAX_PARAGRAPH]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        return cut[: end + 1] if end >= 40 else cut.rsplit(" ", 1)[0] + "..."
    return ""


def title(name: str) -> str:
    return re.sub(r"\s+", " ", plain(name)).strip(" .")


def request_text(name: str, description: str) -> str:
    """The request a visitor would type, from the title and the first useful paragraph, by fixed rules."""
    head = f"Make a part: {title(name)}."
    para = first_paragraph(description)
    return f"{head} {para}" if para else head


def creator_key(creator: str) -> str:
    return hashlib.sha256(f"{SALT}:{creator}".encode()).hexdigest()


# --- the build -------------------------------------------------------------------------------------------------


def candidates(rows: list[dict]) -> tuple[list[dict], dict]:
    """The rows that pass the rule filters, one per normalized code, and how many each filter dropped."""
    counts = {"rows": len(rows)}
    kept = []
    for r in rows:
        if licence(r["license"]) is None:
            counts["licence"] = counts.get("licence", 0) + 1
            continue
        when = uploaded(r["added"])
        if when is None or when >= BEFORE:
            counts["date"] = counts.get("date", 0) + 1
            continue
        parts = files(r["scad"])
        if len(parts) != 1:
            key = "no_file_line" if not parts else "more_than_one_file"
            counts[key] = counts.get(key, 0) + 1
            continue
        code = parts[0][1]
        if not CUSTOMIZER.search(code):
            counts["no_customizer_line"] = counts.get("no_customizer_line", 0) + 1
            continue
        if LIBRARY.search(code):
            counts["include_or_use"] = counts.get("include_or_use", 0) + 1
            continue
        if not (r["creator_name"] or "").strip():
            counts["no_creator"] = counts.get("no_creator", 0) + 1
            continue
        kept.append({**r, "scad": code, "_file": parts[0][0], "_when": when})
    seen: dict[str, dict] = {}
    for r in sorted(kept, key=lambda r: (r["_when"], r["thingiverse_id"])):
        seen.setdefault(hashlib.sha256(normalized(r["scad"]).encode()).hexdigest(), r)
    counts["copies"] = len(kept) - len(seen)
    counts["pool"] = len(seen)
    return list(seen.values()), counts


def by_creator(pool: list[dict]) -> list[tuple[str, list[dict]]]:
    """Creators in salted sha256 order, each with their rows in Thingiverse id order."""
    groups: dict[str, list[dict]] = {}
    for r in pool:
        groups.setdefault(r["creator_name"].strip(), []).append(r)
    return [(c, sorted(groups[c], key=lambda r: int(r["thingiverse_id"]))) for c in sorted(groups, key=creator_key)]


def failure(reply: dict) -> str | None:
    """Why a compiled reference cannot be a test row, or None if it can."""
    if not reply.get("ok"):
        error = (reply.get("error") or "no message").splitlines()[0]
        return "compile: " + re.sub(r"\d+(\.\d+)?", "N", re.sub(r"\"[^\"]*\"|'[^']*'", "X", re.sub(r"^Line \d+:\s*", "", error)))[:60]
    checks = reply.get("checks") or {}
    failed = [c["id"] for c in checks.get("results", []) if not c["ok"]]
    if not checks.get("ok"):
        return "checks: " + ",".join(failed or ["unknown"])
    return None


def build(rows: list[dict], compile_many, note: dict | None = None, size: int = SIZE, per_creator: int = PER_CREATOR, batch: int = 24) -> dict:
    """The set, the creator list, the attribution lines and the report. compile_many(list of codes) -> replies."""
    pool, counts = candidates(rows)
    chosen: list[dict] = []
    creators: list[str] = []
    reasons: dict[str, int] = {}
    order = by_creator(pool)
    i = 0
    while len(chosen) < size and i < len(order):
        wave = order[i:i + batch]
        i += batch
        # a creator's first few rows only: at most PER_CREATOR stay, and a long list would be compiled for nothing
        tries = [(c, r) for c, rs in wave for r in rs[: per_creator + 2]]
        replies = compile_many([r["scad"] for _, r in tries])
        per: dict[str, int] = {}
        for (creator, r), reply in zip(tries, replies):
            if creator not in creators:
                creators.append(creator)
            if len(chosen) >= size or per.get(creator, 0) >= per_creator:
                continue
            why = failure(reply)
            if why:
                reasons[why] = reasons.get(why, 0) + 1
                continue
            per[creator] = per.get(creator, 0) + 1
            chosen.append({"row": r, "reply": reply})
    items = []
    for c in sorted(chosen, key=lambda c: int(c["row"]["thingiverse_id"])):
        r, reply = c["row"], c["reply"]
        tid = int(r["thingiverse_id"])
        items.append({
            "id": f"r1-{tid:08d}",
            "split": "real",
            "task": "create",
            "tier": "real",
            "family": "real",
            "request": request_text(r["name"], r["description"] or ""),
            "facts": [],
            "code": r["scad"],
            "reference": {"params": len(reply.get("params") or []), "triangles": reply.get("triangles"), "stl_sha256": reply.get("stl_sha256")},
            "source": {
                "dataset": DATASET, "revision": REVISION, "thingiverse_id": tid, "title": r["name"], "file": r["_file"],
                "creator": r["creator_name"].strip(), "licence": licence(r["license"]),
                "uploaded": r["_when"].date().isoformat(), "url": f"https://www.thingiverse.com/thing:{tid}",
            },
        })
    report = {
        "name": NAME, "dataset": DATASET, "revision": REVISION, "columns_read": list(ALLOWED), "column_never_read": BANNED,
        "fetch": note or {}, "filters": counts, "creators_looked_at": len(creators), "compiled": sum(reasons.values()) + len(chosen),
        "left_out": dict(sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))), "rows": len(items),
        "creators_in_set": len({it["source"]["creator"] for it in items}),
        "licences": {k: sum(it["source"]["licence"] == k for it in items) for k in ("CC BY", "CC0", "BSD")},
        "with_description_paragraph": sum(not it["request"].endswith(f"{title(it['source']['title'])}.") for it in items),
        "rules": {"before": BEFORE.date().isoformat(), "size": size, "per_creator": per_creator, "salt": SALT},
    }
    return {"items": items, "creators": creators, "report": report}


def write(result: dict, out: Path = OUT, hashes: Path = HASHES) -> dict[str, str]:
    """Writes the set and its sha256 list. Refuses to overwrite a set that already exists."""
    if len(result["items"]) < result["report"].get("rules", {}).get("size", 0):
        raise ValueError(f"only {len(result['items'])} rows, not the {result['report']['rules']['size']} asked for; nothing written.")
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} already exists; a frozen set is never made again in place.")
    out.mkdir(parents=True, exist_ok=True)
    with (out / "test.jsonl").open("w") as f:
        for it in result["items"]:
            f.write(json.dumps(it, ensure_ascii=False, sort_keys=True) + "\n")
    (out / "creators.txt").write_text("".join(c + "\n" for c in result["creators"]))
    with (out / "attribution.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "thingiverse_id", "title", "creator", "licence", "url"])
        for it in result["items"]:
            s = it["source"]
            w.writerow([it["id"], s["thingiverse_id"], s["title"], s["creator"], s["licence"], s["url"]])
    (out / "build-report.json").write_text(json.dumps(result["report"], indent=1) + "\n")
    digests = {}
    for name in ("test.jsonl", "creators.txt", "attribution.csv"):
        digests[f"{NAME}/{name}"] = hashlib.sha256((out / name).read_bytes()).hexdigest()
    hashes.write_text("".join(f"{d}  {n}\n" for n, d in digests.items()))
    return digests


def explore(rows: list[dict]) -> dict:
    """Counts only, for checking the rules: licence values, upload years, and the filter counts."""
    licences: dict[str, int] = {}
    for r in rows:
        licences[str(r["license"])] = licences.get(str(r["license"]), 0) + 1
    _, counts = candidates(rows)
    return {"licences": dict(sorted(licences.items(), key=lambda kv: -kv[1])), "added_type": type(rows[0]["added"]).__name__, "filters": counts}
