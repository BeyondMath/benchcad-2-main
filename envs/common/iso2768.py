"""ISO 2768-1 general tolerances for linear dimensions: the tolerance a drawing
applies to a dimension it gives no tolerance of its own, by the dimension's
nominal size and the drawing's class (f fine, m medium, c coarse, v very
coarse). part_v2 (part_metric) and asm_v2 (placement) grade a deviation in
millimetres against the four classes for the reference's size."""
from __future__ import annotations

# (upper bound of the nominal size in mm, {class: +/- tolerance in mm}); a class
# the standard leaves undefined for a band is absent from it.
ISO_2768 = ((3.0, {"f": 0.05, "m": 0.1, "c": 0.2}),
            (6.0, {"f": 0.05, "m": 0.1, "c": 0.3, "v": 0.5}),
            (30.0, {"f": 0.1, "m": 0.2, "c": 0.5, "v": 1.0}),
            (120.0, {"f": 0.15, "m": 0.3, "c": 0.8, "v": 1.5}),
            (400.0, {"f": 0.2, "m": 0.5, "c": 1.2, "v": 2.5}),
            (1000.0, {"f": 0.3, "m": 0.8, "c": 2.0, "v": 4.0}),
            (2000.0, {"f": 0.5, "m": 1.2, "c": 3.0, "v": 6.0}),
            (4000.0, {"m": 2.0, "c": 4.0, "v": 8.0}))


def general_tolerances(size_mm: float) -> dict:
    """{class: +/- mm} for a nominal size in mm; the largest band's beyond 4000 mm."""
    for bound, tols in ISO_2768:
        if size_mm <= bound:
            return dict(tols)
    return dict(ISO_2768[-1][1])


def general_tolerance(size_mm: float) -> float:
    """The class m (medium) tolerance, +/- mm, for a nominal size in mm."""
    return general_tolerances(size_mm)["m"]
