"""placement (envs/common/placement.py): every reference instance's distance in
mm from where it should be, a diagnostic beside asm_v1.

Synthetic geometry only: a base, three posts, a bracket and a screw small
enough (under 0.1 % of the voxels) that asm_v1 leaves it out of its mean.

  oracle        the reference itself: every instance within 0.1 mm
  one part      the base moved 1 mm reads 1 mm on the base and 0 on the rest,
                where asm_v1 pulls every correctly placed type down
  symmetry      a post turned about its own axis is in place
  small part    a missing screw is charged to the screw, which asm_v1 excludes
  rotation      a 2 degree turn of the bracket reads as its corner's standoff
  large part    the base turned 2 degrees reads on the base only
  frame         a 1.5 degree turn of the whole is free where orientation is, not where pinned
  pose          the whole assembly turned and moved is still in place
  pairing       a compound with no names pairs by geometry, same numbers
  record        the verifier writes the block, and fmt prints it
  asm_v2        the grade: 1.0 for the reference; a part 1 mm out keeps the very coarse
                class only; a missing instance and a surplus one each count 0 in their
                type; the declared verifier dispatches asm_v2 and part_x_asm_v2
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import cadquery as cq  # noqa: E402

from envs.common.asm_v1 import asm_v1  # noqa: E402
from envs.common.caseformat import FORMAT, INSTANCES_FORMAT  # noqa: E402
from envs.common.iso2768 import general_tolerances  # noqa: E402
from envs.common.placement import ASM_V2_VERSION, PLACEMENT_VERSION, placement  # noqa: E402
from envs.common.score import _ocp_hashcode_fix  # noqa: E402
from envs.common.score_case import score_case  # noqa: E402
from envs.verifiers.assembly import fmt  # noqa: E402

_ocp_hashcode_fix()
FX = REPO / "tests/fixtures"


def _parts():
    return {"base": cq.Workplane("XY").box(60, 40, 6).val(),
            "post": cq.Workplane("XY").circle(4).extrude(30).val(),
            "bracket": cq.Workplane("XY").box(16, 10, 8).val(),
            "screw": cq.Workplane("XY").circle(0.8).extrude(4).val()}


PLACES = {"base": [(0, 0, 0)],
          "post": [(-22, 0, 18), (0, 12, 18), (22, 0, 18)],
          "bracket": [(0, -12, 7)],
          "screw": [(-20, -14, 5)]}


def _depose(solid):
    c = solid.BoundingBox().center
    return solid.translate((-c.x, -c.y, -c.z))


def _placed(parts, places, *, skip=(), move=None, turn=None, whole=None):
    """[(name, solid)] named `<part_id>_i<k>`. `move` {part_id: (dx, dy, dz)}
    shifts every instance of a type; `turn` {part_id: (axis, degrees)} turns
    each instance about its own centre; `whole` (degrees about z, shift) moves
    the assembly."""
    out = []
    for pid, sol in parts.items():
        if pid in skip:
            continue
        dp = _depose(sol)
        for k, t in enumerate(places[pid], 1):
            s = dp
            if turn and pid in turn:
                axis, deg = turn[pid]
                s = s.rotate((0, 0, 0), axis, deg)
            d = (move or {}).get(pid, (0, 0, 0))
            s = s.translate(tuple(a + b for a, b in zip(t, d)))
            if whole:
                s = s.rotate((0, 0, 0), (0, 0, 1), whole[0]).translate(whole[1])
            out.append((f"{pid}_i{k}", s))
    return out


def _save(path: Path, named, names=True) -> Path:
    if names:
        a = cq.Assembly(name="asm")
        for n, s in named:
            a.add(cq.Workplane(obj=s), name=n)
        a.save(str(path), "STEP")
    else:
        cq.exporters.export(cq.Workplane(obj=cq.Compound.makeCompound([s for _, s in named])), str(path))
    return path


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    """The synthetic assembly in the case format: case.json, input/bom.json,
    de-posed input/step_files, gt/instances.json and gt/gt.step."""
    root = tmp_path_factory.mktemp("placement") / "case1"
    (root / "input/step_files").mkdir(parents=True)
    (root / "gt").mkdir()
    parts, items, inst = _parts(), [], []
    for pid, sol in parts.items():
        cq.exporters.export(cq.Workplane(obj=_depose(sol)), str(root / f"input/step_files/{pid}.step"))
        items.append({"part_id": pid, "quantity": len(PLACES[pid]), "source": "step",
                      "file": f"step_files/{pid}.step"})
        for k, t in enumerate(PLACES[pid], 1):
            inst.append({"instance_id": f"{pid}_i{k}", "part_id": pid,
                         "T": [[1, 0, 0, t[0]], [0, 1, 0, t[1]], [0, 0, 1, t[2]], [0, 0, 0, 1]]})
    (root / "input/bom.json").write_text(json.dumps(
        {"items": items, "n_part_types": len(items), "n_instances": len(inst)}))
    (root / "gt/instances.json").write_text(json.dumps({"format": INSTANCES_FORMAT, "instances": inst}))
    (root / "case.json").write_text(json.dumps({"format": FORMAT, "id": "case1", "env": "t2_realparts2assembly",
                                                "kind": "assembly"}))
    _save(root / "gt/gt.step", _placed(parts, PLACES))
    return root


def _run(case: Path, sub: Path, pinned=False):
    v1 = asm_v1(case / "gt/gt.step", sub, case, pinned=pinned)
    return v1, placement(case, sub, asm=v1)


def _rows(p):
    return {r["instance_id"]: r for r in p["per_instance"]}


def test_oracle_every_instance_in_place(case, tmp_path):
    v1, p = _run(case, _save(tmp_path / "ref.step", _placed(_parts(), PLACES)))
    assert p["version"] == PLACEMENT_VERSION and p["pairing"] == "names"
    assert p["n_paired"] == p["n_instances"] == 6 and not p["unpaired_reference"] and not p["extra_children"]
    assert p["within"] == {"0.1": 1.0, "0.5": 1.0, "1": 1.0} and p["mean_p99_mm"] < 0.01, p
    # asm_v1 leaves the screw out of its mean: under 0.1 % of the voxels.
    assert "screw" in v1["excluded"]


def test_one_part_moved_reads_on_that_part_only(case, tmp_path):
    """The base (most of the volume) moved 1 mm: placement says 1 mm on the
    base and nothing anywhere else. The base is the whole box in x, so
    asm_v1's box-centre alignment moves every other part 1 mm too; the
    median shift takes that back. asm_v1 charges the error to the posts and
    the bracket, which did not move."""
    v1, p = _run(case, _save(tmp_path / "base.step", _placed(_parts(), PLACES, move={"base": (1, 0, 0)})))
    rows = _rows(p)
    assert rows["base_i1"]["p99_mm"] == pytest.approx(1.0, abs=0.02), rows["base_i1"]
    assert all(r["p99_mm"] < 0.01 for k, r in rows.items() if k != "base_i1"), rows
    assert p["within"]["0.1"] == pytest.approx(5 / 6) and p["shift_mm"] == pytest.approx([1, 0, 0], abs=1e-6)
    per_type = {r["part_id"]: r for r in v1["per_type"]}
    assert per_type["post"]["score"] < 0.95 and per_type["bracket"]["score"] < 0.95, per_type


def test_symmetric_part_turned_about_its_axis_is_in_place(case, tmp_path):
    _, p = _run(case, _save(tmp_path / "post.step", _placed(_parts(), PLACES, turn={"post": ((0, 0, 1), 37)})))
    assert p["within"]["0.1"] == 1.0, p


def test_missing_small_part_is_charged_to_itself(case, tmp_path):
    """The screw left out: asm_v1 does not average it (under 0.1 % of the
    voxels), so its absence is charged only through the other types; here it
    is one instance of six not in place."""
    v1, p = _run(case, _save(tmp_path / "noscrew.step", _placed(_parts(), PLACES, skip=("screw",))))
    assert p["unpaired_reference"] == ["screw_i1"] and _rows(p)["screw_i1"]["child"] is None
    assert p["within"]["1"] == pytest.approx(5 / 6) and p["n_paired"] == 5
    assert "screw" in v1["excluded"] and "screw" in v1["missing"]


def test_two_degree_turn_reads_as_the_tip_displacement(case, tmp_path):
    """The bracket (16 x 10 x 8) turned 2 degrees about z through its centre:
    its far corners stand 8 sin 2 + 5 cos 2 - 5 = 0.276 mm off the faces they
    should lie in. A distance to the surface is that standoff (what a profile
    tolerance bounds), not the 0.33 mm the corner travelled along its arc."""
    _, p = _run(case, _save(tmp_path / "turn.step", _placed(_parts(), PLACES, turn={"bracket": ((0, 0, 1), 2)})))
    a = math.radians(2)
    standoff = 8 * math.sin(a) + 5 * math.cos(a) - 5
    r = _rows(p)["bracket_i1"]
    assert r["max_mm"] == pytest.approx(standoff, abs=0.01) and 0.6 * standoff < r["p99_mm"] <= r["max_mm"], r
    assert p["within"]["0.1"] == pytest.approx(5 / 6) and p["within"]["0.5"] == 1.0


def test_large_part_turned_leaves_the_rest_in_place(case, tmp_path):
    """The base (most of the volume) turned 2 degrees about its centre. asm_v1
    picks its frame by the whole assembly's IoU, which can turn the frame a
    little with the base; the trimmed rigid fit on the instances leaves the
    base out and puts the rest back. The base's corners stand
    30 sin 2 + 20 cos 2 - 20 = 1.04 mm off."""
    _, p = _run(case, _save(tmp_path / "base_turn.step", _placed(_parts(), PLACES, turn={"base": ((0, 0, 1), 2)})))
    rows = _rows(p)
    a = math.radians(2)
    assert rows["base_i1"]["max_mm"] == pytest.approx(30 * math.sin(a) + 20 * math.cos(a) - 20, abs=0.02)
    assert all(r["p99_mm"] < 0.01 for k, r in rows.items() if k != "base_i1"), rows
    assert p["alignment"]["n_fitted"] >= 5          # the base's centroid did not move, so it may stay in


def test_small_whole_turn_is_free_only_where_orientation_is(case, tmp_path):
    """The whole assembly turned 1.5 degrees, not one of the 24 axis
    rotations: in place where orientation is free (T2, T5), out where the
    views pin it (T4: asm_v1 pinned, translation only)."""
    sub = _save(tmp_path / "whole15.step", _placed(_parts(), PLACES, whole=(1.5, (0, 0, 0))))
    v1, free = _run(case, sub)
    assert free["within"]["0.1"] == 1.0, free["alignment"]
    # asm_v1's own any-angle candidate or the refinement takes the 1.5 degrees
    assert v1["alignment"]["how"] == "kabsch" or free["alignment"]["refinement_deg"] == pytest.approx(1.5, abs=0.05)
    _, pinned = _run(case, sub, pinned=True)
    assert pinned["alignment"]["refinement"] == "median shift" and pinned["within"]["0.1"] < 1.0, pinned["alignment"]


def test_whole_assembly_turned_and_moved_is_in_place(case, tmp_path):
    _, p = _run(case, _save(tmp_path / "whole.step", _placed(_parts(), PLACES, whole=(90, (7, -3, 11)))))
    assert p["within"]["0.1"] == 1.0, p


def test_compound_pairs_by_geometry(case, tmp_path):
    named = _placed(_parts(), PLACES, move={"bracket": (0, 0.5, 0)})
    _, by_name = _run(case, _save(tmp_path / "named.step", named))
    _, by_geom = _run(case, _save(tmp_path / "compound.step", named, names=False))
    assert by_geom["pairing"] == "geometry" and by_name["pairing"] == "names"
    assert by_geom["within"] == by_name["within"]
    assert _rows(by_name)["bracket_i1"]["p99_mm"] == pytest.approx(0.5, abs=0.02)


def test_no_alignment_is_every_instance_unplaced(case, tmp_path):
    p = placement(case, tmp_path / "missing.step", asm={"error": "no submission instances"})
    assert p["n_paired"] == 0 and len(p["unpaired_reference"]) == 6 and "no alignment" in p["error"]


def test_verifier_record():
    """The T2 fixture's reference through the declared verifier: the block is in
    the record, every instance in place, asm_v2 a column, and fmt prints it."""
    d = FX / "t2/case1"
    r = score_case(d, d / "gt/gt.step")
    p = r["placement"]
    assert p["n_instances"] == 3 and p["within"]["0.1"] == 1.0, p
    assert r["metric"] == "asm_v1" and r["asm_v2"] == 1.0 and p["asm_v2_version"] == ASM_V2_VERSION
    assert "placement 100% of 3 instances within 0.5 mm" in fmt(r) and "asm_v2 1.0000" in fmt(r)


# ----------------------------------------------------------------- asm_v2 ----
def _types(p):
    return {row["part_id"]: row for row in p["asm_v2_per_type"]}


def test_asm_v2_reference_is_one(case, tmp_path):
    _, p = _run(case, _save(tmp_path / "ref.step", _placed(_parts(), PLACES)))
    assert p["classes"] == general_tolerances(60.0) == {"f": 0.15, "m": 0.3, "c": 0.8, "v": 1.5}
    assert p["asm_v2"] == 1.0 and all(row["score"] == 1.0 for row in p["asm_v2_per_type"])


def test_asm_v2_grades_each_instance_by_class(case, tmp_path):
    """The base 1 mm out is within the very coarse class (1.5 mm) only: 0.25
    for the base, 1.0 for every other type, 0.8125 over the four types. The
    screw left out is 0 for its type, which asm_v1 does not average."""
    _, moved = _run(case, _save(tmp_path / "base.step", _placed(_parts(), PLACES, move={"base": (1, 0, 0)})))
    assert _types(moved)["base"]["score"] == 0.25 and moved["asm_v2"] == pytest.approx(0.8125)
    v1, gone = _run(case, _save(tmp_path / "noscrew.step", _placed(_parts(), PLACES, skip=("screw",))))
    assert _types(gone)["screw"]["score"] == 0.0 and gone["asm_v2"] == pytest.approx(0.75)
    assert "screw" in v1["excluded"]


def test_asm_v2_surplus_instance_counts_zero(case, tmp_path):
    """A fourth post on the base where the reference has three: the post type
    is averaged over four slots, three in place and one surplus (0). (A
    surplus part far outside the assembly can turn asm_v1's frame, which this
    block inherits; that is asm_v1's alignment, not this grade.)"""
    places = {**PLACES, "post": PLACES["post"] + [(22, 12, 18)]}
    _, p = _run(case, _save(tmp_path / "extra.step", _placed(_parts(), places)))
    t = _types(p)["post"]
    assert (t["n_reference"], t["n_submitted"]) == (3, 4) and t["score"] == pytest.approx(0.75), t
    assert p["asm_v2"] == pytest.approx((1 + 0.75 + 1 + 1) / 4)


@pytest.mark.parametrize("metric", ["asm_v2", "part_x_asm_v2"])
def test_declared_asm_v2(metric):
    """A task that declares asm_v2 (or part_x_asm_v2) gets it as `score`; asm_v1
    stays in the record."""
    from envs.common.score_case import load_task
    from envs.verifiers.assembly import score
    d = FX / "t2/case1"
    task = load_task(d)
    task = {**task, "verify": {**task["verify"], "metric": metric}}
    r = score(d, d / "gt/gt.step", task)
    assert r["metric"] == metric and r["score"] == r[metric] == 1.0 and r["asm_v1"] == pytest.approx(1.0, abs=1e-4)
    assert f"score={metric} 1.0000" in fmt(r)
