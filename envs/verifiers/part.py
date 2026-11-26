"""Verifier for the single-part tasks (T1 / T3): `envs.verifiers.part:score`.

The scoring rule is what task.toml `[verify] metric` declares -- never decided
here and never read off the task id:
  legacy    the 64^3 voxel IoU only (`iou`)
  part_v1   0.8 iou_term + 0.2 topology (envs/common/part_metric.py).
  part_v2   0.8 dev_term + 0.2 topology: the deviation in mm at the four ISO 2768-1
            general-tolerance classes, chance-corrected (part_metric.score_part_v2). Every part_v1 record
            carries it as a column.
            `score` is the headline, in [0, 1]; `iou` stays the raw 64^3 IoU as a
            diagnostic column -- downstream readers of the result records key
            on it and it must not be renamed. A candidate without a solid scores 0.0 (the
            solid gate lives in part_metric, so every caller gets it).
`orientation` selects the comparison: T1 is a 2-D input (free: the 24 proper
rotations are searched), T3 has the rendered four views (pinned: the given
pose only).
"""
from __future__ import annotations

from pathlib import Path


def _verify_field(task, key: str, default):
    """`[verify] key` off a task.toml dict or an envs.tasks.Task."""
    v = (task.get("verify") or {}).get(key) if isinstance(task, dict) else getattr(task, key, None)
    return default if v is None else v


def score(case_dir: Path, step: Path, task=None) -> dict:
    import hashlib

    from envs.geom import iou_step_vs_step, ocp_hashcode_fix
    gt = Path(case_dir) / "gt/gt.step"
    if not (step and Path(step).exists() and gt.exists()):
        return {"iou": 0.0}
    ocp_hashcode_fix()
    # Every record says WHICH geometry it was scored against. On 2026-09-01 the
    # T2/T5 cases were regenerated and nothing in the 08-24 run records said
    # they no longer matched: an old submission scores against a new reference
    # and looks perfectly normal (7/7 below the dumb floor reads like a
    # conclusion; it was an answer to a different question). Reference
    # changed -> hash differs -> the record is void, not "a low score".
    out = {"iou": iou_step_vs_step(gt, Path(step), 64),
           "gt_sha256": hashlib.sha256(gt.read_bytes()).hexdigest(),
           "gt_hash_source": "run"}
    # The full 64 hex digits, never truncated. A colleague compared the full
    # string while this side stored 16 characters, and 50/50 records were
    # flagged as "case regenerated" -- an all-false alarm is worse than no
    # alarm, because it teaches people to ignore the gate. A truncation length
    # can only be conveyed by convention, and conventions drift.

    metric = _verify_field(task, "metric", "legacy")
    if metric == "legacy":
        return out
    if metric not in ("part_v1", "part_v2"):
        raise ValueError(f"unknown metric {metric!r} declared for {case_dir}")
    from envs.common.part_metric import score_part_v1, score_part_v2
    if metric == "part_v2":
        r = score_part_v2(gt, Path(step),
                          orientation=_verify_field(task, "orientation", "pinned"),
                          pose_mode=_verify_field(task, "pose_mode", "expert-fit"),
                          scale=_verify_field(task, "scale", "free"))
        return {**out, **r}
    # The deviation block (the surface distance in mm) is recorded beside the
    # score as a diagnostic. `scale` is the task's declaration of whether its input pins
    # an absolute size: T1's drawing is dimensioned ("fixed"), T3's views are
    # rendered from a normalised mesh ("free"). It decides only the deviation
    # block; part_v1's terms normalise each shape on its own box either way.
    r = score_part_v1(gt, Path(step),
                      orientation=_verify_field(task, "orientation", "pinned"),
                      pose_mode=_verify_field(task, "pose_mode", "expert-fit"),
                      deviation=True, scale=_verify_field(task, "scale", "free"))
    return {**out, **r}


def fmt(r: dict) -> str:
    if r.get("metric") in ("part_v1", "part_v2"):
        from envs.common.part_metric import fmt as _fmt
        return _fmt(r)
    return f"IoU={r['iou']:.4f}"
