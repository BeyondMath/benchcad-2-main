"""The `deviation` block of part_v1 (envs/common/part_metric.surface_deviation):
the surface distance in millimetres, a diagnostic beside the score.

Synthetic geometry only (a drilled plate built here, and the T1 / T3 fixtures).

  oracle        the reference against itself reads the mesher's floor, far under 0.05 mm
  size          a part 10 % small keeps part_v1 = 1.0 (each shape on its own box) and
                is charged by the deviation where the task pins size (T1), not where it
                does not (T3)
  feature       two holes 1 mm out of position read as a 1 mm maximum, the rest at 0
  rotation      the deviation is measured in the pose the score used
  failure       a deviation that cannot be computed is None with its reason; the score
                does not move
  scope         off by default, so assemblies (avg_part) are untouched; frame=own only
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from envs import tasks as T                                          # noqa: E402
from envs.common import part_metric as pm                            # noqa: E402
from envs.common.score_case import fmt, score_case                   # noqa: E402

FX = REPO / "tests/fixtures"
SYNTH_T1 = FX / "t1/case1"
SYNTH_T3 = FX / "t3/case1"


def _export(shape, path: Path) -> Path:
    from envs.geom import ocp_hashcode_fix
    ocp_hashcode_fix()
    import cadquery as cq
    cq.exporters.export(cq.Workplane(obj=shape), str(path))
    return path


def _plate(hole_dx: float = 0.0, scale: float = 1.0):
    """60 x 40 x 10 mm with two 8 mm through holes 36 mm apart."""
    from envs.geom import ocp_hashcode_fix
    ocp_hashcode_fix()
    import cadquery as cq
    s = (cq.Workplane("XY").box(60, 40, 10)
         .faces(">Z").workplane().pushPoints([(-18 + hole_dx, 0), (18 + hole_dx, 0)]).hole(8)).val()
    return s.scale(scale) if scale != 1.0 else s


@pytest.fixture(scope="module")
def plates(tmp_path_factory):
    d = tmp_path_factory.mktemp("plates")
    return {"ref": _export(_plate(), d / "ref.step"),
            "small": _export(_plate(scale=0.9), d / "small.step"),
            "holes_1mm": _export(_plate(hole_dx=1.0), d / "holes_1mm.step")}


def test_declarations():
    """T1's drawing is dimensioned: scale fixed. T3's views are rendered from a
    normalised mesh: scale free."""
    assert T.load("t1_drawing2part").scale == "fixed"
    assert T.load("t3_part2step").scale == "free"


@pytest.mark.parametrize("case,scale", [(SYNTH_T1, "fixed"), (SYNTH_T3, "free")], ids=["t1", "t3"])
def test_oracle_reads_the_mesher_floor(case, scale):
    r = score_case(case, case / "gt/gt.step")
    d = r["deviation"]
    assert r["score"] == pytest.approx(1.0, abs=1e-3)
    assert d["version"] == pm.DEVIATION_VERSION and d["scale"] == scale
    assert d["f1"]["0.05"] == 1.0 and d["p95_mm"] < 0.01 and d["remesh_p95_mm"] < 0.01, d
    assert d["extent_ratio"] == pytest.approx([1.0, 1.0, 1.0], abs=1e-6)
    assert f"deviation ({scale} scale) F1@0.1mm 1.000" in fmt(r)


def test_size_is_charged_only_where_the_input_pins_it(plates):
    """The blind spot this block exists for: a plate 10 % small on every axis
    keeps part_v1 = 1.0, because every term normalises each shape on its own
    box. At the size delivered (T1, scale fixed) the faces stand 0.5 to 3 mm
    off and a corner sqrt(3^2 + 2^2 + 0.5^2) = 3.64 mm; once the part is scaled
    to the reference (T3, scale free) there is nothing."""
    fixed = pm.score_part_v1(plates["ref"], plates["small"], orientation="free",
                             pose_mode="iou24_aligned", deviation=True, scale="fixed")
    assert fixed["score"] == pytest.approx(1.0, abs=1e-3)
    d = fixed["deviation"]
    assert d["extent_ratio"] == pytest.approx([0.9, 0.9, 0.9], abs=1e-4)
    corner = (3 ** 2 + 2 ** 2 + 0.5 ** 2) ** 0.5               # the samples come near it, never past it
    assert d["f1"]["0.3"] < 0.2 and corner - 0.1 < d["max_mm"] <= corner + 1e-6, d
    free = pm.score_part_v1(plates["ref"], plates["small"], orientation="pinned",
                            pose_mode="expert-fit", deviation=True, scale="free")
    f = free["deviation"]
    assert f["scale_factor"] == pytest.approx(1 / 0.9, rel=1e-6)
    assert f["f1"]["0.05"] == 1.0 and f["p95_mm"] < 0.01, f


def test_feature_error_reads_in_mm(plates):
    """Both holes 1 mm out of position, the outline untouched: the largest
    deviation is the 1 mm itself, half the surface is exactly right."""
    r = pm.score_part_v1(plates["ref"], plates["holes_1mm"], orientation="free",
                         pose_mode="iou24_aligned", deviation=True, scale="fixed")
    d = r["deviation"]
    assert d["max_mm"] == pytest.approx(1.0, abs=0.05), d
    assert d["p50_mm"] < 0.01
    assert 0.8 < d["f1"]["0.1"] < 0.98 and d["f1"]["1"] == pytest.approx(1.0, abs=1e-3), d
    assert d["extent_ratio"] == pytest.approx([1.0, 1.0, 1.0], abs=1e-6)


def test_measured_in_the_pose_the_score_used(tmp_path):
    """T1 (free, iou24_aligned): the quarter turn iou24 found is applied, so a
    turned copy reads the floor. T3 (pinned): the delivered pose, so it does not."""
    turned = _export(pm.load_shape(SYNTH_T1 / "gt/gt.step").rotate((0, 0, 0), (0, 0, 1), 90),
                     tmp_path / "turned.step")
    t1 = score_case(SYNTH_T1, turned)
    assert t1["rotation_applied"] and t1["deviation"]["rotation"] == t1["rotation"]
    assert t1["deviation"]["p95_mm"] < 0.01, t1["deviation"]
    t3 = score_case(SYNTH_T3, turned)
    assert t3["deviation"]["rotation"] is None and t3["deviation"]["p95_mm"] > 1.0, t3["deviation"]


def test_failure_is_not_a_score(plates, monkeypatch):
    base = pm.score_part_v1(plates["ref"], plates["holes_1mm"], orientation="free", pose_mode="iou24_aligned")

    def boom(*a, **k):
        raise ValueError("no surface")
    monkeypatch.setattr(pm, "surface_deviation", boom)
    r = pm.score_part_v1(plates["ref"], plates["holes_1mm"], orientation="free", pose_mode="iou24_aligned",
                         deviation=True, scale="fixed")
    assert r["deviation"] is None and r["deviation_error"] == "ValueError: no surface"
    assert r["score"] == base["score"] and r["coverage"] == base["coverage"]


def test_scope(plates):
    """Off by default (avg_part's per-instance calls are unchanged), and only in
    the own frame: it centres each shape on its own box."""
    r = pm.score_part_v1(plates["ref"], plates["ref"], orientation="free", pose_mode="iou24_aligned")
    assert "deviation" not in r
    with pytest.raises(ValueError, match="frame own"):
        pm.score_part_v1(plates["ref"], plates["ref"], orientation="free", pose_mode="iou24_aligned",
                         frame="reference", deviation=True)
    with pytest.raises(ValueError, match="scale"):
        pm.score_part_v1(plates["ref"], plates["ref"], orientation="free", pose_mode="iou24_aligned",
                         deviation=True, scale="absolute")
