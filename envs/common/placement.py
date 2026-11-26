#!/usr/bin/env python
"""placement -- where every instance of an assembly sits, in millimetres. A
diagnostic block beside asm_v1 (T2, T4, T5 records), not a term of any score.

asm_v1 scores a part type by the IoU gain its instances bring, divided by the
headroom left without them. That headroom holds every OTHER type's error too,
so one misplaced large part pulls the score of every correctly placed type
down (by design, see asm_v1's docstring), and a type under 0.1 % of the
reference's voxels is left out of the mean, so a missing fastener is charged
to the parts around it instead of to itself. At 128 cells per axis one cell
is 1.7 mm on a 220 mm assembly, so the whole score also moves in steps of
about that. This block answers the question an assembler asks instead: for
each reference instance, how far is the submitted part from where it should
be, in mm, counting every instance.

    1. Alignment: asm_v1's (its rotation, any angle, and its scale factor),
       refined on the instances themselves. First a translation, the median,
       axis by axis, of the paired instances' centroid offsets: one part
       dumped far away moves a bounding box, and with it every other part,
       but not a median. Then, on an orientation-free task, a rigid fit
       (Kabsch) of the paired centroids, refitted on the pairs within
       max(3 x their median residual, 0.05 mm) until the set stops changing.
       asm_v1 picks its rotation by the whole assembly's IoU, so a large
       part turned 2 degrees turns the chosen frame a little with it, and
       every correct part far from the centre then reads 0.1 to 0.16 mm out
       (the T2 dev sample, part_13). The trimmed fit leaves the turned part
       out and puts the rest back. A pinned task (T4) keeps asm_v1's
       rotation (none) and refines the translation only: position is free on
       every assembly task, orientation is not on T4.
    2. Pairing: inside each part type, a global assignment on centroid
       distance (avg_part.pair_by_centroid), redone after each refinement.
       Types come from the child names `<part_id>_i<k>`, or by geometry when
       there are none (avg_part.assign_children_by_geometry).
    3. Distance: area-weighted samples of the submitted instance measured
       to the TRIANGLES of the reference instance, and the converse (VTK,
       exact point-to-triangle; part_metric.distance_to_surface). Never
       sample to sample: score_asm's docstring records why a per-instance
       chamfer between two samplings failed (a perfect answer scored 10/12),
       and it was the sampling floor, not the idea. A part turned about its
       own axis of symmetry reads 0, as it should.

Per reference instance: the 50th and 99th percentiles and the maximum of the
pooled distances (`p99_mm` is the instance's placement error), and its
centroid offset in mm. Per record: the share of reference instances whose
p99_mm is within 0.1, 0.5 and 1 mm (a missing instance is never within), the
mean p99_mm over the paired ones, and the instances left unpaired on either
side. On T2 every part is supplied, so the distance is placement alone; on
T4 and T5 a modelled part's shape error adds to it.

asm_v2 grades the same distances into a score (`asm_v2`, above): it is in
every assembly record as a column, and a task can declare it (`asm_v2`, or
`part_x_asm_v2` = avg_part x asm_v2).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from envs.geom.oom import OOM_ERRORS

PLACEMENT_VERSION = ("place-v1 2026-11-22 (asm_v1 frame; median shift, then a trimmed rigid fit of the paired "
                     "centroids unless pinned; p99 point-to-surface mm)")
TOLERANCES_MM = (0.1, 0.5, 1.0)
N_SAMPLES = 4000                 # area-weighted samples per instance, each side
MESH_DEFLECTION = 0.01           # relative, as part_metric's surface terms
MESH_ANGULAR = 0.05              # rad: chordal sag on a radius r is r (1 - cos 0.025) = 3.1e-4 r
SEED = 0
TRIM_FLOOR_MM = 0.05             # a pair within this of the fit is never trimmed
# asm_v2 (docs/METRICS.md "asm_v2"): every reference instance graded by its
# p99_mm against the four ISO 2768-1 general tolerances for the reference
# assembly's longest extent (the share of classes f, m, c, v it meets), averaged
# within each part type over max(reference, submitted) instances, so a missing
# instance and a surplus one each count 0, then over the types, every type
# counted.
ASM_V2_VERSION = ("asm-v2 2026-11-26 (per instance: share of ISO 2768-1 classes f, m, c, v for the assembly's "
                  "size its p99 placement error meets; mean over max(reference, submitted) instances per type, "
                  "then over every type)")


def _mesh(shape):
    from .part_metric import surface_triangles, tessellate
    V, T = tessellate(shape, MESH_DEFLECTION, MESH_ANGULAR)
    return V, surface_triangles(V, T)


def _centroid(V, T):
    import numpy as np
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    w = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    return ((a + b + c) / 3.0 * w[:, None]).sum(0) / w.sum()


def rigid_fit(P, Q):
    """(R, t), the proper rotation and translation minimising sum |R p + t - q|^2
    over the rows of P and Q (Kabsch)."""
    import numpy as np
    pc, qc = P.mean(0), Q.mean(0)
    U, _, Vt = np.linalg.svd((P - pc).T @ (Q - qc))
    D = np.diag([1.0, 1.0, float(np.sign(np.linalg.det(Vt.T @ U.T)))])
    R = Vt.T @ D @ U.T
    return R, qc - R @ pc


def refine(P, Q, *, rotate: bool):
    """The refinement of the alignment that maps child centroids P onto their
    paired reference centroids Q: (R, t, how, inliers). The median offset
    first; then, when `rotate`, a rigid fit on the pairs within
    max(3 x median residual, TRIM_FLOOR_MM), refitted until the set is stable.
    Centroids that span less than a plane fix no rotation: median shift only."""
    import numpy as np
    R, t = np.eye(3), np.median(Q - P, axis=0)
    r = np.linalg.norm(P + t - Q, axis=1)
    keep = r <= max(3.0 * float(np.median(r)), TRIM_FLOOR_MM)
    how = "median shift"
    if not rotate or keep.sum() < 3:
        return R, t, how, keep
    for _ in range(5):
        sub = P[keep] - P[keep].mean(0)
        sv = np.linalg.svd(sub, compute_uv=False)
        if sv[1] <= 1e-6 * max(sv[0], 1e-12):
            break
        R, t = rigid_fit(P[keep], Q[keep])
        how = "trimmed rigid fit"
        r = np.linalg.norm(P @ R.T + t - Q, axis=1)
        new = r <= max(3.0 * float(np.median(r[keep])), TRIM_FLOOR_MM)
        if (new == keep).all() or new.sum() < 3:
            break
        keep = new
    return R, t, how, keep


def asm_v2(per_instance: list[dict], n_submitted: dict, classes: dict) -> tuple[float, list[dict]]:
    """(asm_v2, per-type rows) from the placement block's per-instance rows:
    each row gets `class_score`, the share of `classes` ({class: +/- mm}) its
    p99_mm is within (0 when it was not placed); a type's score is the sum over
    its reference instances divided by max(reference, submitted) instances of
    the type; asm_v2 is the mean over the types."""
    by_type: dict[str, list[float]] = {}
    for row in per_instance:
        p = row.get("p99_mm")
        row["class_score"] = 0.0 if p is None else sum(p <= t for t in classes.values()) / len(classes)
        by_type.setdefault(row["part_id"], []).append(row["class_score"])
    rows = [{"part_id": pid, "n_reference": len(sc), "n_submitted": int(n_submitted.get(pid, 0)),
             "score": round(sum(sc) / max(len(sc), int(n_submitted.get(pid, 0))), 6)}
            for pid, sc in by_type.items()]
    return (round(sum(r["score"] for r in rows) / len(rows), 6) if rows else 0.0), rows


def reference_meshes(case_dir: Path) -> list[dict]:
    """[{instance_id, part_id, V, T}] in gt/instances.json order: each part
    type's file (caseformat.resolve_part) meshed once in its own frame, its
    vertices then placed by the instance's T."""
    import numpy as np
    from .caseformat import load_case, resolve_part, solids
    recs = load_case(case_dir).instances
    if not recs:
        raise ValueError(f"{case_dir}: gt/instances.json lists no instances")
    cache: dict[str, tuple] = {}
    out = []
    for rec in recs:
        pid = rec["part_id"]
        if pid not in cache:
            parts = [_mesh(s) for s in solids(resolve_part(Path(case_dir), pid))]
            off = np.cumsum([0] + [len(V) for V, _ in parts[:-1]])
            cache[pid] = (np.vstack([V for V, _ in parts]),
                          np.vstack([T + o for (_, T), o in zip(parts, off)]))
        V, T = cache[pid]
        M = np.asarray(rec["T"], float)
        out.append({"instance_id": rec.get("instance_id", f"{pid}_i{len(out) + 1}"), "part_id": pid,
                    "V": V @ M[:3, :3].T + M[:3, 3], "T": T})
    return out


def placement(case_dir: Path, pred_step: Path, *, asm: dict, n: int = N_SAMPLES,
              tolerances=TOLERANCES_MM) -> dict:
    """The block for the submission `pred_step` (the rebuilt assembly STEP)
    of the case at `case_dir`. `asm` is the asm_v1 record, whose alignment is
    reused. Reference-side failures raise (a broken case); a submission that
    cannot be read gives every instance as unplaced, with `error`."""
    import numpy as np
    from .asm_v1 import bom_types, part_id_of
    from .avg_part import assign_children_by_geometry, pair_by_centroid, submission_children
    from .part_metric import distance_to_surface, sample_surface, vtk_surface

    t0 = time.time()
    refs = reference_meshes(case_dir)
    types = list(dict.fromkeys(r["part_id"] for r in refs))
    n_of_type = {pid: sum(r["part_id"] == pid for r in refs) for pid in types}
    from .iso2768 import general_tolerances
    allv = np.vstack([r["V"] for r in refs])
    classes = general_tolerances(float((allv.max(0) - allv.min(0)).max()))
    out = {"version": PLACEMENT_VERSION, "tolerances_mm": [float(t) for t in tolerances],
           "classes": classes, "asm_v2": 0.0, "asm_v2_per_type": [], "asm_v2_version": ASM_V2_VERSION,
           "n_instances": len(refs), "n_paired": 0, "per_instance": [], "unpaired_reference": [],
           "extra_children": [], "within": {f"{t:g}": 0.0 for t in tolerances}, "mean_p99_mm": None}

    def _unplaced(reason: str) -> dict:
        out["per_instance"] = [{"instance_id": r["instance_id"], "part_id": r["part_id"], "child": None}
                               for r in refs]
        out["unpaired_reference"] = [r["instance_id"] for r in refs]
        out["asm_v2"], out["asm_v2_per_type"] = asm_v2(out["per_instance"], {}, classes)
        out.update(error=reason, seconds=round(time.time() - t0, 2))
        return out

    al, fr = (asm or {}).get("alignment") or {}, (asm or {}).get("frame") or {}
    if not al.get("R") or not fr:
        return _unplaced("no alignment: " + str((asm or {}).get("error") or "asm_v1 reported none"))
    R = np.asarray(al["R"], float)
    c_sub = np.asarray(fr["centre_submission"], float)
    c_ref = np.asarray(fr["centre_reference"], float)
    k = float(fr.get("scale_factor", 1.0) or 1.0)
    try:
        children = submission_children(pred_step)
        meshes = [_mesh(s) for _, s in children]
    except OOM_ERRORS:                                       # infrastructure, never a score
        raise
    except Exception as exc:                                   # noqa: BLE001
        return _unplaced(f"submission unreadable: {type(exc).__name__}: {exc}")
    if not children:
        return _unplaced("no submission instances")
    known = set(types) | {b["part_id"] for b in bom_types(case_dir)}
    ids = [part_id_of(name, known) for name, _ in children]
    if any(i in known for i in ids):
        out["pairing"] = "names"
        ids = [i if i in known else None for i in ids]
    else:
        out["pairing"] = "geometry"
        ids = assign_children_by_geometry(children, case_dir, n_of_type)
    out["extra_children"] = [name for (name, _), i in zip(children, ids) if i is None]

    # asm_v1's frame: x -> k R (x - c_sub) + c_ref, then the refinement x -> Rr x + tr.
    placed = [(k * (V - c_sub) @ R.T + c_ref, T) for V, T in meshes]
    ref_c = [_centroid(r["V"], r["T"]) for r in refs]
    base_c = [_centroid(V, T) for V, T in placed]

    def _pairs(Rr, tr):
        child_c = [Rr @ c + tr for c in base_c]
        got: dict[int, int] = {}
        for pid in types:
            ri = [i for i, r in enumerate(refs) if r["part_id"] == pid]
            ci = [j for j, t in enumerate(ids) if t == pid]
            for a, b in pair_by_centroid([ref_c[i] for i in ri], [child_c[j] for j in ci]):
                got[ri[a]] = ci[b]
        return got, child_c

    Rr, tr, how, n_in = np.eye(3), np.zeros(3), "none", 0
    pairs, child_c = _pairs(Rr, tr)
    for _ in range(2):
        if not pairs:
            break
        idx = list(pairs.items())
        Rr, tr, how, keep = refine(np.array([base_c[j] for _, j in idx]), np.array([ref_c[i] for i, _ in idx]),
                                   rotate=al.get("how") != "pinned")
        n_in = int(keep.sum())
        pairs, child_c = _pairs(Rr, tr)
    angle = float(np.degrees(np.arccos(np.clip((np.trace(Rr) - 1.0) / 2.0, -1.0, 1.0))))
    out["shift_mm"] = [round(float(x), 4) for x in tr]
    out["alignment"] = {"how": al.get("how"), "scale_factor": k, "refinement": how,
                        "refinement_deg": round(angle, 5), "n_fitted": n_in}

    errors = []
    for i, r in enumerate(refs):
        row = {"instance_id": r["instance_id"], "part_id": r["part_id"], "child": None}
        j = pairs.get(i)
        if j is None:
            out["unpaired_reference"].append(r["instance_id"])
            out["per_instance"].append(row)
            continue
        V, T = placed[j]
        V = V @ Rr.T + tr
        d = np.concatenate([distance_to_surface(sample_surface(V, T, n, SEED), vtk_surface(r["V"], r["T"])),
                            distance_to_surface(sample_surface(r["V"], r["T"], n, SEED), vtk_surface(V, T))])
        p99 = float(np.percentile(d, 99))
        errors.append(p99)
        row.update(child=children[j][0], p50_mm=round(float(np.percentile(d, 50)), 4),
                   p99_mm=round(p99, 4), max_mm=round(float(d.max()), 4),
                   centroid_offset_mm=[round(float(x), 4) for x in child_c[j] - ref_c[i]])
        out["per_instance"].append(row)
    out["n_paired"] = len(errors)
    for tol in tolerances:
        out["within"][f"{tol:g}"] = sum(e <= tol for e in errors) / len(refs)
    out["mean_p99_mm"] = round(float(np.mean(errors)), 4) if errors else None
    n_submitted: dict[str, int] = {}
    for t in ids:
        if t is not None:
            n_submitted[t] = n_submitted.get(t, 0) + 1
    out["asm_v2"], out["asm_v2_per_type"] = asm_v2(out["per_instance"], n_submitted, classes)
    out["seconds"] = round(time.time() - t0, 2)
    return out


def main(argv=None) -> int:
    import sys
    from .asm_v1 import asm_v1
    args = argv if argv is not None else sys.argv[1:]
    if len(args) not in (2, 3):
        print("usage: python -m envs.common.placement <case dir> <submitted assembly.step> [--pinned]")
        return 2
    case = Path(args[0])
    v1 = asm_v1(case / "gt/gt.step", Path(args[1]), case, pinned="--pinned" in args)
    print(json.dumps(placement(case, Path(args[1]), asm=v1), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
