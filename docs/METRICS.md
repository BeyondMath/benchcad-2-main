# Metrics

Every task declares its headline metric in `envs/<env>/task.toml`:

```toml
[verify]
entry = "envs.verifiers.part:score"
orientation = "free"          # free | pinned
metric = "part_v1"            # part_v1 | asm_v1 | asm_v2 | part_x_asm_v1 | part_x_asm_v2 | ecad_v2
pose_mode = "iou24_aligned"   # expert-fit | iou24_aligned (part_v1 only)
avg_part_types = "all"        # all | modelled (assembly tasks: which types avg_part averages)
scale = "fixed"               # fixed | free (assembly tasks: whether absolute size is charged)
```

Every score is in [0, 1]. The reference of a case, submitted back in the
layout the task asks for, scores exactly 1.0 (`tests/test_oracle_exactness.py`).

| task | headline | orientation | terms |
|---|---|---|---|
| T1 drawing → part | `part_v1` | free | `0.8 iou24_norm + 0.2 topology` |
| T2 parts + sheet → assembly | `asm_v1` | free | leave-one-type-out IoU gain |
| T3 views → part | `part_v1` | pinned | `0.8 iou_norm + 0.2 topology` |
| T4 views → parts + assembly | `avg_part × asm_v1` | pinned | scale free |
| T5 drawings + parts → assembly | `avg_part × asm_v1` | free | `avg_part` over the modelled types only |
| (T2, T4, T5 column) | `asm_v2`, `part_x_asm_v2` | as the task | per-instance placement graded by ISO 2768-1 class, declared by no task yet |
| T6 board → schematic | `ecad_v2` | — | graph match (`envs/t6_pcb2schematic/TASK.md`; position mode: `TASK_position.md`; scoring change: `docs/T6_SCORING.md`) |

## part_v1 (T1, T3; and per part inside T2, T4, T5)

```
part_v1 = 0.8 · iou_term + 0.2 · topology          (since 2026-09-22)
```

Until 2026-09-22 it was `0.5 · iou_term + 0.3 · surf_f1 + 0.2 · pix_fg` at 64³.
`surf_f1` is still measured and recorded, outside the sum. `pix_fg` is no longer
computed: the same shapes rendered on macOS (Cocoa) and Linux (EGL) disagreed
on 30 % of silhouette pixels, so a score depended on the scoring machine.

Both shapes are normalised on their **own** bounding box (centre → 0.5,
longest axis → 1): position and absolute size are not charged here.

**Solid gate.** A submission with no solid of positive volume (a shell, a
face compound, an empty STEP) scores 0.0. So does one whose tessellation at the
IoU deflection (0.05 mm) is past `MAX_TRIANGLES` (4,000,000): the whole part
score is 0.0 with `error: ... past MAX_TRIANGLES ...`, never a coarser re-mesh
(decided 2026-09-24; the heaviest held-out reference is 2.6 M triangles).

**Mesh budget.** Every shape is tessellated in a worker process with a
budget of 600 s of the worker's own CPU time per call, so a busy scoring
machine does not shrink it; the wall clock is only a backstop, at ten times
that. (Until 2026-09-23 it was 120 s of wall clock, and honest parts that
need ~116 s — a T3 part — scored 0 whenever the machine was
loaded.) A submission whose mesh does not finish (a self-crossing sweep
meshed in 64 s at deflection 0.1 and never at 0.05) scores 0.0 with
`error: ... unmeshable ...`, the message naming the budget that tripped;
inside an assembly that instance is measured as absent and named under
`excluded_instances`, so the other parts still score. A reference that
cannot be meshed raises.

**Identity rule.** A submission whose tessellation coincides with the
reference's — at the delivered pose, or for a free orientation under one of
the 24 proper rotations — scores exactly 1.0. So does one whose *surface*
coincides under another triangulation (a STEP round trip re-approximates
B-spline edges and re-meshes every face): volume, area and box extents
within 0.5 %, and the symmetric sample-to-surface distance of the two
meshes at its 99.9th percentile within 1.5× the reference's own re-meshing
noise (floor 2·10⁻⁴ of the longest extent), no sample beyond 3× that. A
mirror or a 2 mm feature change fails it; the record says `identical_by`.

**iou_term.** Tessellate at deflection 0.05, normalise, snap vertices to a
2⁻²⁰ lattice, solid-voxelise at 128 cells per axis (trimesh
`voxelized(1/128).fill()`) on a 133³ padded grid, `x = |A∩B| / |A∪B|`. A free
orientation takes the best of the 24 proper rotations, applied on the
lattice (`iou24`); a pinned one scores the delivered pose (`iou_pinned`).
The chance-corrected term is

```
iou_term = clip((x − x0) / (1 − x0), 0, 1)
```

where `x0` is the best IoU the reference gets against its own enclosing
box, sphere and axis-aligned cylinder, rasterised on the same lattice with
the same rules as the part: a submitted box or cylinder scores 0. (`x0 ≥ 1`:
the term is 1 only for `x ≥ 1`.)

**topology.** Weld each shape's tessellation (deflection 0.5), split it into
connected components (fragments under 10 faces dropped), and count Betti numbers:
`b1` = Σ genus `(2 − χ)/2` per component, `b2` = components nested inside a
larger closed one (sealed voids), `b0` = the rest (pieces). Per number
`s_i = ((min + 1)/(max + 1))²`; `topology = s0 · s1 · s2` (CADGenBench's rule).
Counts, so pose, position and size never enter. A component that is not a
closed surface is still counted and the record says `topology_manifold: false`
-- refusing there would score those parts on `iou_term` alone, a different
ruler from the rest of the board.

**surf_f1** (diagnostic, not in the score). Tessellate at 0.01, sample 20,000 area-weighted surface points
per shape (fixed seed), normalise. precision = share of submitted points
within τ = 0.02 (of the longest extent) of the reference surface; recall the
converse; F1 of the two.

**pix_fg** (retired 2026-09-22; the function stays in `part_metric`). Render both meshes from the fixed camera set (1,1,1), (−1,−1,−1),
(−1,1,−1), (1,−1,1) at 256 px each into one 2×2 composite, the part on a
white ground with its feature edges drawn. Silhouette = pixels away from
the ground and not on an edge line. `pix_fg = 1 − share of the union
silhouette whose pixels differ by more than 8 (8-bit) in any channel`.

**pose_mode.** `expert-fit`: every term at the delivered pose (T3, T4).
`iou24_aligned`: the rotation `iou24` found is applied to the submission
before `surf_f1` (T1, T2, T5). `iou_term` searches its own rotations and
`topology` needs none, so the mode no longer moves the score.

**Coverage.** A term that cannot be computed is left out and the score is
the weighted mean of the rest; the record reports `coverage < 1`.

## asm_v1 (T2; the assembly factor of T4 and T5)

The submission is rebuilt from `submission/parts/<id>.step` placed by
`submission/assembly/instances.json`; the reference from the case's part
files placed by `gt/instances.json`. Both are voxelised at 128 cells per axis
on one shared grid after one alignment: the whole submission's bounding-box
centre on the reference's, the reference's longest axis as the scale
(`scale = "fixed"`) or the submission's own (`scale = "free"`, T4); a free
orientation takes the best of the 24 proper rotations, a pinned one none.
A 25th candidate is the rotation, of any angle, that the matched
single-instance part types imply (Kabsch on their centroids); it replaces
the axis-aligned choice only when the whole submission's IoU is higher
under it (`alignment.how = "kabsch"`). Real references sit in their source
CAD's frame — 5 of the 32 held-out T2/T5 references are 19–51° off their
parts' axes — and a submission built on the axes is right up to that
rotation, not wrong.

For each part type `k` of `input/bom.json`:

```
full        = IoU(S, G)
baseline_k  = IoU(S without every instance of k, G)
score_k     = clip((full − baseline_k) / (1 − baseline_k), 0, 1)
asm_v1      = mean over the measurable part types of score_k
```

A type whose instances add nothing (misplaced, misoriented, duplicated)
scores 0; a perfect submission scores exactly 1 on every type. A type the
grid cannot measure is reported but not averaged: one whose reference
instances occupy under 0.1 % of the reference's voxels
(`ref_share_k = 1 − IoU(G without k, G) < 0.001`, decided on the reference,
never on the submission), or whose removal from the submission leaves the
IoU at 1. The record lists them under `excluded` with the reason. Instances
are paired to types by their names `<part_id>_i<k>`; a submission without
usable names is attributed by geometry against the supplied part files.

## avg_part (T4, T5; a legality column on T2)

`part_v1` of each submitted part **file** against the reference part of the
same id, each on its own box (orientation as the task declares), averaged
per part type, then over the types in scope: every type (`all`, T4) or only
the types the model had to build from drawings (`modelled`, T5). A part
that arrives as a supplied STEP scores 1.0 when it is submitted as is.

## part_x_asm_v1 (T4, T5)

```
score = avg_part × asm_v1
```

A part modelled right and placed wrong loses once, on `asm_v1`.

## placement (diagnostic, not in any score; T2, T4, T5 records)

Where every reference instance's submitted part sits, in millimetres
(`envs/common/placement.py`). asm_v1 divides each type's IoU gain by the
headroom left without that type, and the headroom holds every other type's
error too, so one misplaced large part lowers the score of every correctly
placed type; a type under 0.1 % of the reference's voxels is not averaged,
so a missing fastener is charged to the parts around it; and one voxel is
1/128 of the assembly. This block measures each instance on its own:

1. Alignment: asm_v1's rotation (any angle) and scale factor, refined on the
   instances: the median of the paired centroid offsets (one misplaced part
   moves a bounding box, not a median), then, unless the orientation is
   pinned (T4), a rigid fit of the paired centroids refitted on the pairs
   within max(3 x the median residual, 0.05 mm). asm_v1 chooses its frame by
   the whole assembly's IoU, so a large part turned 2 degrees turns the frame
   a little with it; the trimmed fit leaves that part out.
2. Pairing: inside each part type, a global assignment on centroid distance,
   redone after each refinement; types from the child names, or by geometry.
3. Distance: 4,000 area-weighted samples of each instance measured to the
   other's triangles (VTK, exact point-to-triangle), both ways, meshed at
   deflection 0.01 and angular deflection 0.05 rad. Never sample to sample:
   that floor is what made a per-instance chamfer fail (score_asm's note).
   A part turned about its own axis of symmetry reads 0.

Per reference instance: the 50th and 99th percentiles and the maximum of the
distances (`p99_mm` is its placement error) and its centroid offset. Per
record: the share of reference instances whose `p99_mm` is within 0.1, 0.5
and 1 mm (a missing instance never is), the mean `p99_mm` over the paired
ones, and the unpaired instances on both sides. On T2 every part is
supplied, so this is placement alone; on T4 and T5 a modelled part's shape
error adds to it. Measured beside asm_v1 on the T2 dev sample
(examples/task2/cases/case1), the case's own reference with one placement
error at a time (`tools/placement_sensitivity.py`). part_13 is the largest type
(29 % of the volume), part_01 a two-instance type (0.5 %), part_07 a type
asm_v1 leaves out of its mean (0.14 %):

| change | asm_v1 | part_13's score | part_01's score | instances more than 0.1 mm out | within 0.1 mm |
|---|---|---|---|---|---|
| none | 1.000 | 1.000 | 1.000 | none | 26 of 26 |
| part_13 moved 0.5 mm | 0.788 | 0.989 | 0.529 | part_13 at 0.50 mm | 25 of 26 |
| part_13 moved 1 mm | 0.600 | 0.956 | 0.222 | part_13 at 1.00 mm | 25 of 26 |
| part_13 moved 2 mm | 0.492 | 0.918 | 0.131 | part_13 at 2.00 mm | 25 of 26 |
| part_13 turned 2 degrees about its centre | 0.421 | 0.885 | 0.076 | part_13 at 1.91 mm | 25 of 26 |
| part_01 moved 1 mm | 0.957 | 0.999 | 0.910 | both part_01 at 1.00 mm | 24 of 26 |
| part_01 left out | 0.750 | 0.988 | 0.000 | both part_01 missing | 24 of 26 |
| part_07 left out | 0.906 | 0.997 | 0.828 | part_07 missing | 25 of 26 |

In every row the instances that were not changed read 0.00 mm.

## asm_v2 and part_x_asm_v2 (declared by no task yet)

```
asm_v2        = mean over every part type k of
                (sum over k's reference instances of g_i) / max(n_reference_k, n_submitted_k)
g_i           = share of the ISO 2768-1 classes f, m, c, v whose general tolerance,
                for the reference assembly's longest extent, the instance's
                placement p99_mm is within (0 when it was not placed)
part_x_asm_v2 = avg_part x asm_v2
```

The placement block graded into a score. Each reference instance earns the
share of the four general-tolerance classes it meets (a 220 mm assembly: f 0.2,
m 0.5, c 1.2, v 2.5 mm), the tolerances a drawing applies where it states none.
A missing instance earns 0, and a surplus one fills a slot with 0 (the
denominator is the larger count, as in the rubric). Every type counts, the
smallest included, and one part's error is charged to that part alone. Every
assembly record carries `asm_v2` and `part_x_asm_v2` as columns; a task can
declare either as its headline. On T4 the placement block measures the
submitted part, so a modelled part's shape error enters it; part_x_asm_v2 would
charge shape twice there. On the T2 dev sample, the same controlled errors:

| change | asm_v1 | asm_v2 |
|---|---|---|
| reference | 1.000 | 1.000 |
| part_13 moved 0.5 mm | 0.788 | 0.988 |
| part_13 moved 1 mm | 0.600 | 0.976 |
| part_13 moved 2 mm | 0.492 | 0.964 |
| part_13 turned 2 deg about its centre | 0.421 | 0.964 |
| part_01 moved 1 mm | 0.957 | 0.976 |
| part_01 left out | 0.750 | 0.952 |
| part_07 left out | 0.906 | 0.952 |

One misplaced or missing part costs asm_v2 at most one type's share (1/21
here); asm_v1 charges it to every type the headroom couples it to. asm_v2
inherits asm_v1's alignment: a submission whose frame asm_v1 turns wrong is
wrong under both.

## The scale rule

A task charges absolute size exactly when its input pins one: T2 and T5
supply STEP parts (`scale = "fixed"`), T4 supplies views only
(`scale = "free"`: the submission is normalised on its own longest axis).

## Submission layout (T2, T4, T5)

```
submission/parts/<part_id>.step        one file per part type
submission/assembly/instances.json     [{part_id, instance_id, transform}]   transform: rigid 4×4, mm
```

`tools.use_part(id)` copies a supplied part in, `tools.export_part(path, id)`
adds a modelled one, `tools.submit_assembly(instances)` writes the placement.
A part id not in `bom.json`, a transform that is not a rigid motion, or a
missing part file drops that instance from the rebuild and is reported.

## ecad_v2 correspondence (T6)

`gt/correspondence.json` (ecad's `grading/correspondence.json`, verbatim)
decides how a T6 case is matched:

| file | submission | correspondence | scorer |
|---|---|---|---|
| `{"mode": "position", ...}` + `gt/spatial_reference.json` | `pcb2schematic/2.0-position` | geometry: per-node gated Hungarian on centres, then on terminals inside each pair (ecad f021ef4; faults and channels ecad 61e6018) | ecad `verifier.py` / `score_t6` |
| none | `pcb2schematic/1.0` | named (designators as anchors), branch-and-bound + MILP | `graph_iou_named` + `score_v2`, as before |

`status` in every record: `ok`; `invalid_prediction` (0.0, `error` says why --
a 1.0 graph on a position case is one); `evaluator_error` (no number: an
activation digest that does not match, or, through the verifier's legacy mode,
an unfinished search); `held` (no number: ecad has no spatial reference).

A position-mode T6 mean covers the boards that carry a spatial reference; a board without one is not in it, so a position-mode mean is not comparable with an all-board mean.

## Versions

`PART_V1_WEIGHTS_VERSION = "2026-09-22 (0.8 iou_term / 0.2 topology)"`,
`TOPOLOGY_VERSION = "topo-v1 2026-09-22 (Betti product, forced mesher, never N/A)"`,
`POSE_MODE_VERSION = "pose-v1 2026-09-11"`, `SOLID_GATE_VERSION =
"solid-gate-v2 2026-09-24"` (v1 2026-09-11; v2 adds the MAX_TRIANGLES gate), `VOXEL_VERSION = "voxel-v2 2026-09-22 (128^3;
asm_v1 gate 0.1 %)"`; every result record carries them. voxel-v1 (64³ for
`iou_term` and asm_v1, gate 0.2 %) scores are not comparable with voxel-v2. A change to
any term or weight bumps the tag. The `placement` block carries its own,
`PLACEMENT_VERSION = "place-v1 2026-11-22 (asm_v1 frame; median shift, then a trimmed
rigid fit of the paired centroids unless pinned; p99 point-to-surface mm)"`; it is not a term, so it moves no score.
asm_v2 carries `ASM_V2_VERSION` in the placement block.
