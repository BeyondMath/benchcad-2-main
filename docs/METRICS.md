# Metrics

Every task declares its headline metric in `envs/<env>/task.toml`:

```toml
[verify]
entry = "envs.verifiers.part:score"
orientation = "free"          # free | pinned
metric = "part_v1"            # part_v1 | part_v2 | asm_v1 | part_x_asm_v1 | ecad_v2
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
| (T1, T3 column) | `part_v2` | as the task | `0.8 dev_term + 0.2 topology`, declared by no task yet |
| T4 views → parts + assembly | `avg_part × asm_v1` | pinned | scale free |
| T5 drawings + parts → assembly | `avg_part × asm_v1` | free | `avg_part` over the modelled types only |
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

**deviation** (diagnostic, not in the score; T1 and T3 records). The surface
distance between the two parts in the reference's millimetres. Both meshed at
deflection 0.01 and angular deflection 0.05 rad; each centred on its own
bounding box, the submission turned by the rotation the score used (iou24's
under `iou24_aligned`, none under `expert-fit`). Under `scale = "fixed"` the
submission keeps the size it was delivered at; under `"free"` it is first
scaled by the ratio of the two longest extents. 20,000 area-weighted samples
of each mesh are measured to the other's triangles (VTK, exact
point-to-triangle), never to the other's samples: two independent samples sit
about half their spacing apart on a perfect copy. The block reports, for
τ = 0.05, 0.1, 0.3 and 1 mm and the four ISO 2768-1 general tolerances for the
reference's size, the share of submitted samples within τ of the reference
surface (`precision`), the converse (`recall`) and their F1; the 50th, 95th
and 99th percentiles and the maximum of all the distances; the same 95th
percentile for the reference against a re-meshing of itself (`remesh_p95_mm`,
the floor under every other number); both parts' box extents in mm, axis by
axis, with their ratio; and part_v2's `dev_term` (below). Why it exists: every
term above normalises each shape on its own box, so a uniformly scaled part
scores 1.0, and one 1/128 cell is about 1 mm on a 120 mm part.

**part_v2** (declared by no task yet; every T1 and T3 record carries it as the
column `part_v2`, and a task can declare `metric = "part_v2"`):

```
part_v2  = 0.8 · dev_term + 0.2 · topology
dev_term = mean over the ISO 2768-1 classes f, m, c, v of
           clip((F1(τ_class) − x0(τ_class)) / (1 − x0(τ_class)), 0, 1)
```

part_v1's form, with the voxel IoU replaced by the deviation. τ_class is the
ISO 2768-1 general tolerance of that class (fine, medium, coarse, very
coarse) for the reference's longest extent: the tolerance a drawing applies
where it states none (30 to 120 mm: 0.15, 0.3, 0.8, 1.5 mm). F1(τ) is the
deviation F1 at τ, and x0(τ) the best F1 at τ of the reference's own
enclosing box, sphere and tightest axis-aligned cylinder (part_v1's
primitives, as solids), so a submitted box earns 0 at every class, as it does
on iou_term. One class alone would give a near miss nothing over a box on a
plain part (two holes 1 mm out of place on a drilled plate score as no holes);
the four classes give it the coarse ones. Size is charged where the task
declares `scale = "fixed"`. Measured on a 120 x 80 x 20 mm bracket, scored as
T1 scores it (`tools/part_sensitivity.py`; classes f / m / c / v = 0.15 / 0.3 /
0.8 / 1.5 mm):

| error | part_v1 | deviation F1 at 0.3 mm | p95 mm | max mm | class terms f / m / c / v | part_v2 |
|---|---|---|---|---|---|---|
| exact copy | 1.000 | 1.000 | 0.00 | 0.00 | 1.00 / 1.00 / 1.00 / 1.00 | 1.000 |
| whole part 5% oversize | 1.000 | 0.076 | 3.00 | 3.57 | 0.00 / 0.00 / 0.00 / 0.00 | 0.200 |
| whole part 10% undersize | 1.000 | 0.058 | 6.00 | 7.15 | 0.00 / 0.00 / 0.00 / 0.00 | 0.200 |
| fillets and chamfers left off | 0.975 | 0.980 | 0.00 | 1.45 | 0.85 / 0.89 / 0.99 / 1.00 | 0.944 |
| bore 20 -> 22 mm | 0.948 | 0.956 | 0.00 | 1.00 | 0.76 / 0.74 / 0.71 / 1.00 | 0.843 |
| pocket 8 -> 6 mm deep | 0.915 | 0.959 | 0.00 | 2.00 | 0.77 / 0.76 / 0.73 / 0.72 | 0.798 |
| 4 bolt holes 8.5 -> 10.5 mm | 0.911 | 0.920 | 1.00 | 1.00 | 0.56 / 0.54 / 0.49 / 1.00 | 0.718 |
| one bolt hole missing | 0.911 | 0.989 | 0.00 | 9.97 | 0.94 / 0.94 / 0.93 / 0.93 | 0.894 |
| 4 bolt holes 2 mm out of position | 0.901 | 0.934 | 0.83 | 2.00 | 0.62 / 0.62 / 0.66 / 0.79 | 0.737 |
| slot missing | 0.856 | 0.978 | 0.00 | 9.98 | 0.88 / 0.88 / 0.87 / 0.87 | 0.845 |
| all 4 bolt holes missing | 0.694 | 0.959 | 0.00 | 9.97 | 0.77 / 0.77 / 0.74 / 0.75 | 0.643 |
| plate 20 -> 18 mm thick | 0.291 | 0.402 | 1.00 | 1.00 | 0.00 / 0.00 / 0.00 / 1.00 | 0.400 |
| bounding box (the dumb answer) | 0.004 | 0.826 | 7.01 | 10.00 | 0.00 / 0.00 / 0.00 / 0.00 | 0.004 |

part_v2 charges size (the oversize and undersize parts keep only topology) and
charges a 1 to 2 mm feature error two to four times what part_v1 does. It does
not make the response follow engineering consequence: a missing hole is a
small share of the surface and still costs little, and a thickness error puts
whole faces out of tolerance. Box-centre alignment splits a thickness error
between the two faces (the 18 mm plate reads 1 mm on each). Scoring each
characteristic against the drawing's own tolerances needs reference data the
cases do not carry.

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

## The scale rule

A task charges absolute size exactly when its input pins one: T2 and T5
supply STEP parts (`scale = "fixed"`), T4 supplies views only
(`scale = "free"`: the submission is normalised on its own longest axis).
The part tasks declare it too. T1's drawing is dimensioned (`scale =
"fixed"`), T3's views are renders of a normalised mesh (`scale = "free"`).
part_v1's terms normalise each shape on its own box whatever is declared;
the declaration decides the size at which the `deviation` block measures.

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
any term or weight bumps the tag. part_v2 carries `PART_V2_VERSION` and its
weights in every record that has it. The `deviation` block carries its own,
`DEVIATION_VERSION = "dev-v1 2026-11-22 (point-to-surface mm; box centres; the
iou rotation)"`; it is not a term, so it moves no score.
