#!/usr/bin/env python
"""How part_v1 and its `deviation` block respond to known errors on one part.

    uv run python tools/part_sensitivity.py [OUT.json]

A 120 x 80 x 20 mm machined bracket (four 8.5 mm clearance holes, a 20 mm bore,
a slot, an 8 mm deep pocket, R3 corner fillets, 1 mm chamfers), and copies of it
with one error each, every one of which an inspection would catch. Each copy is
scored against the exact bracket as T1 scores it (orientation free,
iou24_aligned, scale fixed), so the table shows what the headline charges for
each error beside the surface distance in millimetres and part_v2 (the ISO
2768-1 general tolerances for 120 mm are f 0.15, m 0.3, c 0.8 and v 1.5 mm). The last row is a solid block of
the bracket's bounding box: the answer the chance correction exists to score
0. Synthetic geometry only: no case data.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from envs.common.part_metric import score_part_v1  # noqa: E402
from envs.geom import ocp_hashcode_fix  # noqa: E402

ocp_hashcode_fix()
import cadquery as cq  # noqa: E402

CORNERS = ((-48, -28), (-48, 28), (48, -28), (48, 28))


def bracket(scale=1.0, hole_d=8.5, hole_shift=0.0, holes=(True, True, True, True), bore_d=20.0,
            pocket_depth=8.0, fillet=3.0, thickness=20.0, chamfer=1.0, slot=True):
    body = cq.Workplane("XY").box(120, 80, thickness, centered=(True, True, False))
    if fillet:
        body = body.edges("|Z").fillet(fillet)
    pocket = cq.Workplane("XY", origin=(25, 0, thickness - pocket_depth)).rect(40, 30).extrude(pocket_depth)
    body = body.cut(pocket.edges("|Z").fillet(4))
    pts = [(x + hole_shift, y) for (x, y), keep in zip(CORNERS, holes) if keep]
    if pts:
        body = body.cut(cq.Workplane("XY").pushPoints(pts).circle(hole_d / 2).extrude(thickness))
    body = body.cut(cq.Workplane("XY", origin=(-15, 0, 0)).circle(bore_d / 2).extrude(thickness))
    if slot:
        body = body.cut(cq.Workplane("XY", origin=(-15, -30, 0)).slot2D(24, 6, 0).extrude(thickness))
    if chamfer:
        body = (body.faces(">Z").edges("not(%LINE)").edges(cq.selectors.RadiusNthSelector(0))
                .chamfer(chamfer))
    shape = body.val()
    return shape.scale(scale) if scale != 1.0 else shape


VARIANTS = {
    "exact copy": {},
    "whole part 5% oversize": {"scale": 1.05},
    "whole part 10% undersize": {"scale": 0.90},
    "fillets and chamfers left off": {"fillet": 0.0, "chamfer": 0.0},
    "bore 20 -> 22 mm": {"bore_d": 22.0},
    "pocket 8 -> 6 mm deep": {"pocket_depth": 6.0},
    "4 bolt holes 8.5 -> 10.5 mm": {"hole_d": 10.5},
    "one bolt hole missing": {"holes": (False, True, True, True)},
    "4 bolt holes 2 mm out of position": {"hole_shift": 2.0},
    "slot missing": {"slot": False},
    "all 4 bolt holes missing": {"holes": (False, False, False, False)},
    "plate 20 -> 18 mm thick": {"thickness": 18.0},
}


def bounding_box(shape):
    """The dumb answer: a solid block of the shape's bounding box."""
    b = shape.BoundingBox()
    return cq.Workplane("XY").box(b.xlen, b.ylen, b.zlen).val().translate(
        ((b.xmin + b.xmax) / 2, (b.ymin + b.ymax) / 2, (b.zmin + b.zmax) / 2))


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    ref = bracket()
    rows = []
    print(f"{'error':36s} {'part_v1':>8s} {'iou_term':>8s} {'topology':>8s} "
          f"{'F1@0.1mm':>9s} {'F1@0.3mm':>9s} {'p95 mm':>7s} {'max mm':>7s} {'dev_term':>8s} {'part_v2':>8s}")
    cands = [(name, bracket(**kw)) for name, kw in VARIANTS.items()] + [("bounding box (the dumb answer)", bounding_box(ref))]
    for name, cand in cands:
        r = score_part_v1(ref, cand, orientation="free", pose_mode="iou24_aligned",
                          deviation=True, scale="fixed")
        d = r["deviation"]
        row = {"error": name, "part_v1": round(r["score"], 3), "iou_term": round(r["iou_term"], 3),
               "topology": round(r["topology"], 3), "surf_f1": round(r["surf_f1"], 3),
               "f1_0.1mm": round(d["f1"]["0.1"], 3), "f1_0.3mm": round(d["f1"]["0.3"], 3),
               "p95_mm": round(d["p95_mm"], 3), "max_mm": round(d["max_mm"], 3),
               "classes": d["classes"], "class_terms": {c: round(v, 3) for c, v in d["class_terms"].items()},
               "dev_term": round(d["dev_term"], 3), "part_v2": round(r["part_v2"], 3),
               "remesh_p95_mm": round(d["remesh_p95_mm"], 4), "extent_ratio": d["extent_ratio"]}
        rows.append(row)
        print(f"{name:36s} {row['part_v1']:8.3f} {row['iou_term']:8.3f} {row['topology']:8.3f} "
              f"{row['f1_0.1mm']:9.3f} {row['f1_0.3mm']:9.3f} {row['p95_mm']:7.2f} {row['max_mm']:7.2f}"
              f" {row['dev_term']:8.3f} {row['part_v2']:8.3f}", flush=True)
    if args:
        Path(args[0]).write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
