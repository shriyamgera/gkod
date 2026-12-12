"""Print-ready figurines from the command line.

  python -m ml.figurine.cli prep in.stl --height 95 --mode plinth --out out.stl [--split auto | --split 60] [--faces N]
  python -m ml.figurine.cli prep in.stl --height 95 --mode parts --up z --out plate.stl

First brings the mesh down to about 300,000 faces (--faces; 0 keeps every face), so every later step and check runs
on the mesh that is delivered. Writes out.stl and out.3mf (with --split: both parts side by side, plus out-lower.stl and out-upper.stl) and prints a
JSON report: what was cleaned, how it was stood up, stability, overhangs by height and whether it fits the bed.
--mode parts cuts the upright figure into pieces that each print with no supports (parts.py; --face-box keeps seams off
a given box instead of the front quarter of the head): out.stl is the plate
with every piece on it, out.3mf the same pieces by name, out-<piece>.stl each piece as printed, out-assembled.stl and
out-exploded.stl the figure put together (the second with its cuts opened, to see the seams); the report lists the
pieces, their joints and GKod's check on each, and what still sags.
Exit codes: 0 done, 1 written but a check failed (not closed, does not fit, would tip), 2 wrong options or no result."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from . import gkodcheck
from . import meshops as mo
from . import printprep as pp


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m ml.figurine.cli", description="Make a figurine mesh print-ready.")
    sub = p.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prep", help="clean, stand up, check and optionally split a figurine")
    prep.add_argument("input", type=Path, help="STL, OBJ or 3MF")
    prep.add_argument("--height", type=float, required=True, help="total height in mm, the plinth included")
    prep.add_argument("--mode", choices=["flat", "tilt", "plinth", "parts"], default="flat",
                      help="parts: cut into pieces that each print with no supports, all on one plate")
    prep.add_argument("--up", choices=["auto", *pp.AXES], default="auto", help="which axis of the input points up")
    prep.add_argument("--front", choices=list(pp.AXES), default=None,
                      help="which axis of the input faces the picture's camera; turned to face the front view (-y)")
    prep.add_argument("--faces", type=int, default=pp.FACE_TARGET,
                      help=f"first reduce it to about this many faces, the shape kept (default {pp.FACE_TARGET}; 0 keeps every face)")
    prep.add_argument("--base", type=float, default=None, help="how deep to cut the bottom flat, mm (default: found)")
    prep.add_argument("--plinth", type=float, default=3.0, help="plinth thickness, mm")
    prep.add_argument("--plinth-shape", choices=["oval", "round"], default="oval")
    prep.add_argument("--plinth-margin", type=float, default=5.0, help="plinth edge beyond the contact points, mm")
    prep.add_argument("--max-tilt", type=float, default=40.0, help="tilt mode: most it may turn the figure, degrees")
    prep.add_argument("--orient", choices=["upright", "auto"], default="upright",
                      help="auto: turn it to the steady pose with the least overhang to sag (not with --mode plinth)")
    prep.add_argument("--split", default=None,
                      help="'auto' (best cut plane for a real neck, tilted or not), 'level' (narrowest level neck) "
                           "or a level cut height in mm")
    prep.add_argument("--decompose", type=int, default=0, metavar="N",
                      help="split into at most N parts that print without supports, joined by pegs or filament pins")
    prep.add_argument("--columns", action="store_true",
                      help="with --decompose: printed breakaway columns under whatever still sags")
    prep.add_argument("--parts-step", type=float, default=0.25, help="parts mode: fine grid, mm")
    prep.add_argument("--parts-pieces", type=int, default=6, help="parts mode: most pieces the body is cut into")
    prep.add_argument("--face-box", default=None, metavar="X0,Y0,Z0,X1,Y1,Z1",
                      help="parts mode: where the face is (mm, in the upright figure: base at z = 0, front facing -y), "
                           "kept clear of seams; default: the front quarter of the head")
    prep.add_argument("--parts-faces", type=int, default=150_000, help="parts mode: the most faces any one piece keeps")
    prep.add_argument("--plate-faces", type=int, default=600_000,
                      help="parts mode: faces for the whole plate, shared out by piece size (a piece that cannot meet "
                           "its share as one closed solid is rebuilt coarser, and named in the report if even that fails)")
    prep.add_argument("--parts-budget", type=float, default=1800.0,
                      help="parts mode: seconds for building and re-building pieces")
    prep.add_argument("--ink", choices=["off", "engrave"], default="off",
                      help="engrave: carve the picture's painted lines (eyes, lid lines, mouth) 0.4 mm into the mesh "
                           "before the face reduction (ink.py); needs --ink-picture")
    prep.add_argument("--ink-picture", type=Path, default=None,
                      help="the cut-out picture the mesh was made from (the ink and the camera come from it)")
    prep.add_argument("--out", type=Path, required=True, help="output STL; a 3MF is written next to it")
    return p


def face_box(text: str | None):
    """--face-box x0,y0,z0,x1,y1,z1 as two corners (None when not given). Raises ValueError when it is not six numbers
    making a box."""
    if not text:
        return None
    try:
        v = [float(x) for x in text.split(",")]
    except ValueError:
        raise ValueError(f"--face-box must be six numbers, x0,y0,z0,x1,y1,z1, not {text!r}") from None
    if len(v) != 6 or not all(a < b for a, b in zip(v[:3], v[3:])):
        raise ValueError(f"--face-box must be six numbers x0,y0,z0,x1,y1,z1 with each 0 below its 1, not {text!r}")
    return (tuple(v[:3]), tuple(v[3:]))


def parts_job(args: argparse.Namespace, figure: mo.Mesh, report: dict, stem: Path) -> tuple[int, dict]:
    from . import parts

    s = parts.Settings(step=args.parts_step, max_pieces=args.parts_pieces, budget_s=args.parts_budget,
                       faces=args.parts_faces, plate_faces=args.plate_faces, use_gkod=gkodcheck.available(),
                       face_box=face_box(args.face_box))
    pieces, made = parts.make_parts(figure, s, log=lambda line: print(f"parts: {line}", file=sys.stderr, flush=True))
    for entry, piece in zip(made["parts"], pieces):
        path = Path(f"{stem}-{piece.name}.stl")
        mo.write_stl(piece.mesh, path)
        entry["file"] = str(path)
    plates, names = parts.layout(pieces, s)
    made["plates"] = []
    for k, (plate, row) in enumerate(zip(plates, names), start=1):
        whole = mo.concatenate(plate)
        path = args.out if k == 1 else Path(f"{stem}-plate{k}.stl")
        mo.write_stl(whole, path)
        mo.write_3mf(plate, path.with_suffix(".3mf"), row)
        made["plates"].append({"stl": str(path), "3mf": str(path.with_suffix(".3mf")), "pieces": row,
                               "size_mm": [round(float(x), 1) for x in whole.extents], "fits_kobra_2_neo": pp.fits(whole)})
    together = [p.assembled for p in pieces if p.assembled is not None]
    mo.write_stl(mo.concatenate(together), Path(f"{stem}-assembled.stl"))
    mo.write_stl(parts.exploded(pieces), Path(f"{stem}-exploded.stl"))
    made["assembled_stl"], made["exploded_stl"] = f"{stem}-assembled.stl", f"{stem}-exploded.stl"
    report["parts_mode"] = made
    first = made["plates"][0]
    report["out"] = {"stl": first["stl"], "3mf": first["3mf"], "size_mm": first["size_mm"],
                     "fits_kobra_2_neo": first["fits_kobra_2_neo"], "plates": len(plates)}
    report["ok"] = bool(made["all_pass"] and len(plates) == 1 and first["fits_kobra_2_neo"])
    return (0 if report["ok"] else 1), report


def decompose_job(args: argparse.Namespace, figure: mo.Mesh, report: dict, stem: Path) -> tuple[int, dict]:
    from . import decompose as dc

    parts, joints = dc.decompose(figure, max_parts=args.decompose)
    report["joints"] = joints
    report["parts"] = []
    plate_items, names = [], []
    for k, part in enumerate(parts, start=1):
        flat = dc.printed(part)
        check = gkodcheck.check(flat, triangles=args.columns)
        columns = []
        if args.columns and check and not check[0]["overhang_ok"]:
            columns = dc.support_columns(flat, np.asarray(check[0]["sag_triangles"], dtype=np.int64))
        item = mo.concatenate([flat] + columns)
        path = Path(f"{stem}-part{k}.stl")
        mo.write_stl(item, path)
        plate_items.append(item)
        names.append(f"part {k}")
        entry = {"file": str(path), "size_mm": [round(float(x), 1) for x in flat.extents], "closed": mo.is_closed(flat),
                 "pegs": len(part.pegs), "steep_estimate_mm2": round(part.pose[2], 1), "stability": pp.stability(flat),
                 "support_columns": len(columns)}
        if check:
            c = check[0]
            entry["gkod"] = {k2: c[k2] for k2 in ("closed", "fits", "flat", "overhang_ok", "sag_area_mm2", "overhang_detail")}
        report["parts"].append(entry)
    plates = dc.plate_layout(plate_items)
    report["plates"] = []
    for k, plate in enumerate(plates, start=1):
        whole = mo.concatenate(plate)
        path = Path(f"{stem}-plate{k}.stl") if k > 1 else args.out
        mo.write_stl(whole, path)
        mo.write_3mf(plate, path.with_suffix(".3mf"))
        report["plates"].append({"stl": str(path), "parts": len(plate), "size_mm": [round(float(x), 1) for x in whole.extents],
                                 "fits_kobra_2_neo": pp.fits(whole)})
    view = Path(f"{stem}-exploded.stl")
    mo.write_stl(dc.exploded(parts), view)
    report["exploded_stl"] = str(view)
    report["ok"] = bool(all(e.get("gkod", {}).get("overhang_ok", False) and e["closed"] for e in report["parts"]))
    return (0 if report["ok"] else 1), report


def prep(args: argparse.Namespace) -> tuple[int, dict]:
    if args.faces < 0:
        return 2, {"error": "--faces must be 0 (keep every face) or more"}
    mesh, cleaned = pp.load_and_clean(args.input)
    if not (cleaned["watertight"] and cleaned["winding_consistent"]):
        return 2, {"error": "the input is not a closed surface, so it cannot be cut and capped", "input": cleaned}
    if args.mode == "parts" and (args.split is not None or args.decompose or args.orient == "auto"):
        return 2, {"error": "--mode parts makes its own cuts and poses; use it without --split, --decompose or --orient auto"}
    if args.face_box is not None and args.mode != "parts":
        return 2, {"error": "--face-box is for --mode parts"}
    face_box(args.face_box)  # a bad box is refused before the slow steps (the ink, the reduction, the parts)
    inked = None
    if args.ink != "off":  # on the mesh as generated, before the face reduction, the plinth and the parts
        if args.ink_picture is None:
            return 2, {"error": "--ink engrave needs --ink-picture, the picture the mesh was made from"}
        from . import ink

        args.out.parent.mkdir(parents=True, exist_ok=True)
        mesh, inked = ink.engrave(mesh, args.ink_picture, up=args.up, front=args.front,
                                  height_mm=args.height - (args.plinth if args.mode == "plinth" else 0.0),
                                  ink_map=Path(f"{args.out.with_suffix('')}-ink.png"))
    # before anything else, so the stand-up, the checks and the files all use the mesh that is delivered
    mesh, reduced = pp.reduce_faces(mesh, args.faces)
    # With a split, the plinth goes on the lower part after the cut, so no cut plane has to pass through it.
    plinth_later = args.split is not None and args.mode == "plinth"
    trim = 0.3
    standing = pp.stand_up(mesh, args.height - (args.plinth - trim if plinth_later else 0.0),
                           mode="flat" if plinth_later or args.mode == "parts" else args.mode, up=args.up, base_mm=args.base,
                           plinth_mm=args.plinth, max_tilt_deg=args.max_tilt, plinth_shape=args.plinth_shape,
                           plinth_margin_mm=args.plinth_margin, front=args.front)
    figure = standing.mesh
    report: dict = {"input": cleaned, "reduce": reduced, "stand_up": standing.info}
    if inked is not None:
        report["ink"] = inked
    if args.mode == "plinth" and not plinth_later:  # it must not tip off its plinth: else the plinth is rebuilt
        from . import tipping

        figure, report["tipping"] = tipping.steady(figure, args.plinth, args.plinth_margin)
    if args.orient == "auto":
        if args.mode == "plinth":
            return 2, {"error": "--orient auto lays the figure in its best print pose; a plinth needs it upright"}
        before = gkodcheck.check(figure)
        printed = pp.orient_for_print(figure)
        figure = printed.mesh
        after = gkodcheck.check(figure)
        report["orient"] = printed.info
        if before and after:
            report["orient"]["gkod_sag_mm2"] = {"upright": before[0]["sag_area_mm2"], "oriented": after[0]["sag_area_mm2"]}
    report["stability"] = pp.stability(figure)
    over = pp.overhang_report(figure)
    over.pop("steep")
    report["overhangs"] = over
    args.out.parent.mkdir(parents=True, exist_ok=True)
    stem = args.out.with_suffix("")
    if args.mode == "parts":
        return parts_job(args, figure, report, stem)
    if args.decompose:
        if args.mode == "plinth" or args.split is not None or args.orient == "auto":
            return 2, {"error": "--decompose picks each part's own pose and cuts; use it with --mode flat or tilt alone"}
        return decompose_job(args, figure, report, stem)
    if args.split is None:
        parts, names = [figure], ["figurine"]
    else:
        if args.split == "auto":
            split = pp.split_with_peg(figure, plane="search")
        elif args.split == "level":
            split = pp.split_with_peg(figure, z="auto")
        else:
            split = pp.split_with_peg(figure, z=float(args.split))
        parts, names = split.parts, ["lower", "upper"]
        report["split"] = split.info
        if plinth_later:
            lower, report["split"]["plinth_mm"] = pp.add_plinth(parts[0], args.plinth, args.plinth_margin,
                                                                 args.plinth_shape, trim)
            parts = pp._side_by_side([lower, parts[1]], 8.0)
        report["parts"] = {}
        for name, part in zip(names, parts):
            path = Path(f"{stem}-{name}.stl")
            mo.write_stl(part, path)
            report["parts"][name] = {"file": str(path), "closed": mo.is_closed(part), "stability": pp.stability(part),
                                     "size_mm": [round(float(x), 2) for x in part.extents]}
    plate = pp.plate(parts)
    mo.write_stl(plate, args.out)
    mo.write_3mf(parts, args.out.with_suffix(".3mf"), names)
    supports = {name: pp.support_report(part) for name, part in zip(names, parts)}
    report["supports"] = supports
    notes = Path(f"{stem}-supports.txt")
    notes.write_text("".join(pp.support_text(name, r) for name, r in supports.items()))
    report["supports_file"] = str(notes)
    report["out"] = {"stl": str(args.out), "3mf": str(args.out.with_suffix(".3mf")),
                     "size_mm": [round(float(x), 2) for x in plate.extents], "fits_kobra_2_neo": pp.fits(plate)}
    closed = all(mo.is_closed(p) for p in parts)
    steady = all(pp.stability(p)["stable"] for p in parts)
    report["ok"] = bool(closed and steady and pp.fits(plate))
    return (0 if report["ok"] else 1), report


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        code, report = prep(args)
    except (ValueError, OSError) as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
