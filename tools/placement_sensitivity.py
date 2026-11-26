#!/usr/bin/env python
"""How asm_v1, asm_v2 and the `placement` block respond to known placement errors.

    uv run python tools/placement_sensitivity.py [CASE BIG SMALL EXCLUDED] [--out OUT.json]

The case's own reference, written as a submission (submission.reference_submission),
then copies of it with one error each: the part type BIG moved 0.5, 1 and 2 mm
along x and turned 2 degrees about its own z axis through its centre; the type
SMALL moved 1 mm and left out; and the type EXCLUDED, one asm_v1 leaves out of
its mean, left out. Every copy goes through the declared verifier. The defaults
are the T2 dev sample examples/task2/cases/case1 with part_13 (the largest
type, 29 % of the reference's volume), part_01 (two instances, 0.5 %) and
part_07 (0.14 %, under asm_v1's 0.1 % voxel share): chosen from the reference's
own geometry, never from a score.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from envs.common.caseformat import resolve_part, solids  # noqa: E402
from envs.common.score_case import score_case  # noqa: E402
from envs.common.submission import reference_submission  # noqa: E402
from envs.geom import ocp_hashcode_fix  # noqa: E402

ocp_hashcode_fix()


def _centre(case: Path, pid: str) -> list[float]:
    c = solids(resolve_part(case, pid))[0].Center()
    return [c.x, c.y, c.z]


def _shift(rows, pid, dx):
    out = copy.deepcopy(rows)
    for r in out:
        if r["part_id"] == pid:
            r["transform"][0][3] += dx
    return out


def _turn(rows, pid, deg, centre):
    """Each instance of `pid` turned `deg` about the part file's own z axis
    through `centre` (the part file's centre, in its own frame)."""
    import numpy as np
    out = copy.deepcopy(rows)
    a = math.radians(deg)
    Rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    local = np.eye(4)
    local[:3, :3] = Rz
    local[:3, 3] = np.asarray(centre) - Rz @ np.asarray(centre)
    for r in out:
        if r["part_id"] == pid:
            r["transform"] = (np.asarray(r["transform"], float) @ local).tolist()
    return out


def _drop(rows, pid):
    return [r for r in rows if r["part_id"] != pid]


def main(argv=None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    out_json = None
    if "--out" in args:
        i = args.index("--out")
        out_json = Path(args[i + 1])
        del args[i:i + 2]
    case = Path(args[0]) if args else REPO / "examples/task2/cases/case1"
    big, small, tiny = args[1:4] if len(args) >= 4 else ("part_13", "part_01", "part_07")
    work = Path(tempfile.mkdtemp(prefix="placement-sensitivity-"))
    ref = reference_submission(case, work / "reference")
    data = json.loads((ref / "assembly/instances.json").read_text())
    rows = data["instances"] if isinstance(data, dict) else data
    if "transform" not in rows[0]:
        for r in rows:
            r["transform"] = r.pop("T")
    variants = {"reference": rows,
                f"{big} moved 0.5 mm": _shift(rows, big, 0.5),
                f"{big} moved 1 mm": _shift(rows, big, 1.0),
                f"{big} moved 2 mm": _shift(rows, big, 2.0),
                f"{big} turned 2 deg about its centre": _turn(rows, big, 2.0, _centre(case, big)),
                f"{small} moved 1 mm": _shift(rows, small, 1.0),
                f"{small} left out": _drop(rows, small),
                f"{tiny} left out": _drop(rows, tiny)}
    watch = [p for p in (big, small, tiny) if p]
    results = []
    for i, (name, inst) in enumerate(variants.items()):
        sub = work / f"v{i:02d}" / "submission"
        shutil.copytree(ref, sub)
        payload = {**data, "instances": inst} if isinstance(data, dict) else inst
        (sub / "assembly/instances.json").write_text(json.dumps(payload, indent=1))
        r = score_case(case, sub)
        v1 = {t["part_id"]: t for t in (r.get("asm_v1_detail") or {}).get("per_type", [])}
        pl = r.get("placement") or {}
        per = {row["instance_id"]: row.get("p99_mm") for row in pl.get("per_instance", [])}
        moved = [k for k, v in per.items() if v is None or v > 0.1]
        rec = {"variant": name, "asm_v1": round(r.get("score", 0.0), 3),
               "asm_v2": None if r.get("asm_v2") is None else round(r["asm_v2"], 3),
               **{f"asm_v1 {p}": (None if v1.get(p, {}).get("score") is None
                                  else round(v1[p]["score"], 3)) for p in watch},
               **{f"placement within {t} mm": round(v, 3) for t, v in (pl.get("within") or {}).items()},
               "instances out by more than 0.1 mm": {k: per[k] for k in moved},
               "largest p99 among the rest, mm": max([v for k, v in per.items() if k not in moved and v is not None],
                                                     default=None),
               "excluded by asm_v1": (r.get("asm_v1_detail") or {}).get("excluded")}
        results.append(rec)
        print(json.dumps(rec), flush=True)
        if out_json:
            out_json.write_text(json.dumps(results, indent=1) + "\n")
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
