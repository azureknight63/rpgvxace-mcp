"""How ruled and how mirrored a map's layout is, as two numbers.

A map laid out by rectangles is valid, reachable and complete, and still
looks wrong as a landscape: its banks run dead straight for half the screen
and its left side is its right side turned over. Nobody has to have drawn
such a map badly; it is what filling rectangles gives. Two things measure it.

**Straight edges.** An edge is where the ground changes between two cells:
grass to path, floor to wall, land to water. Autotile shapes are ignored, so
a bank is one edge whatever its corners look like. An edge that goes on for
`LONG_EDGE` cells without a step counts as ruled, and ``straight_share`` is
the part of all edge length that is.

**Mirroring.** The map is folded on every vertical line near its middle, and
``mirrored`` is the best share of cells that find the same thing opposite:
the same ground, and an object against an object. Cells of the commonest
bare ground on both sides are not counted, or an empty field would be the
most symmetrical map there is.

Neither is a verdict. A room, a pier, a street or a temple is built straight
and may well be built symmetrical; a wood, a shore, a cave or a village green
is not. The caller knows which of them the map is.

Ground is read from layers 0 and 1, objects from layers 1 and 2, by the id
layout VX and VX Ace share. Stdlib only.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, NamedTuple

from ..autotile import first_id, is_autotile, kind_of
from ..project import Project
from ..rubytypes import Table
from .walk import iter_maps


# An edge this many cells long without a step reads as ruled.
LONG_EDGE = 6


# From here up the figures are worth a look on a map of natural ground.
STRAIGHT_SHARE = 0.3
MIRRORED_SHARE = 0.7


# How far from the middle a fold may lie, in half columns. It also bounds the
# work: a cell is compared a dozen times at most, whatever the map's shape.
_MAX_FOLD_REACH = 12


# Cells one walk of the project may measure, as `tile_variety` bounds its own.
MAX_REGULARITY_CELLS = 4_000_000


# Less than this share of the cells taking part says nothing about symmetry.
_MIN_FOLD_CELLS = 0.12


class StraightEdge(NamedTuple):
    """One edge without a step: its first cell, direction and length."""
    x: int
    y: int
    runs: str
    length: int


class Regularity(NamedTuple):
    straight_share: float
    longest: tuple[StraightEdge, ...]
    # None when too little stands on the map to fold.
    mirrored: "float | None"
    # The column the best fold lies on; halves lie between two columns.
    mirror_x: "float | None"

    @property
    def worth_a_look(self) -> bool:
        return (self.straight_share >= STRAIGHT_SHARE
                or (self.mirrored or 0) >= MIRRORED_SHARE)


def _terrain(tile_id: int) -> int:
    """A tile id with the autotile shape taken off: which ground it is."""
    kind = kind_of(tile_id)
    return tile_id if kind is None else first_id(kind)


def _read(data: Table) -> "tuple[list[list[Any]], list[list[bool]]]":
    """The ground of every cell, and whether an object stands on it."""
    ground, objects = [], []
    for y in range(data.ysize):
        ground_row, object_row = [], []
        for x in range(data.xsize):
            low = data.get(x, y, 0)
            mid = data.get(x, y, 1) if data.zsize > 1 else 0
            top = data.get(x, y, 2) if data.zsize > 2 else 0
            over = is_autotile(mid)
            ground_row.append((_terrain(low), _terrain(mid) if over else 0))
            object_row.append(bool(top or (mid and not over)))
        ground.append(ground_row)
        objects.append(object_row)
    return ground, objects


def _runs(pairs: "list[Any]") -> "list[tuple[int, int]]":
    """(start, length) of each stretch of one same change of ground."""
    out, start = [], 0
    for i in range(1, len(pairs) + 1):
        if i == len(pairs) or pairs[i] != pairs[start]:
            if pairs[start] is not None:
                out.append((start, i - start))
            start = i
    return out


def _edges(ground: "list[list[Any]]") -> "list[StraightEdge]":
    height, width = len(ground), len(ground[0])
    out = []
    for y in range(height - 1):
        pairs = [None if a == b else (a, b)
                 for a, b in zip(ground[y], ground[y + 1])]
        out.extend(StraightEdge(x, y, "right", n) for x, n in _runs(pairs))
    for x in range(width - 1):
        pairs = [None if row[x] == row[x + 1] else (row[x], row[x + 1])
                 for row in ground]
        out.extend(StraightEdge(x, y, "down", n) for y, n in _runs(pairs))
    return out


def _folds(width: int) -> range:
    """The folds tried: a fold at sum s puts column x opposite s - x."""
    reach = min(max(width // 8, 1), _MAX_FOLD_REACH)
    return range(width - 1 - reach, width + reach)


def _fold(ground: "list[list[Any]]", objects: "list[list[bool]]"
          ) -> "tuple[float | None, float | None]":
    """The best mirrored share over the folds near the middle, and where."""
    height, width = len(ground), len(ground[0])
    bare = (Counter(c for row in ground for c in row).most_common(1)[0][0],
            False)
    rows = [list(zip(ground[y], objects[y])) for y in range(height)]
    best: "tuple[float | None, float | None]" = (None, None)
    for total in _folds(width):
        same = counted = 0
        for row in rows:
            for x in range(max(total - width + 1, 0), (total + 1) // 2):
                here, there = row[x], row[total - x]
                if here == there == bare:
                    continue
                counted += 1
                same += here == there
        if 2 * counted < _MIN_FOLD_CELLS * width * height:
            continue
        if best[0] is None or same / counted > best[0]:
            best = (same / counted, total / 2)
    return best


def map_regularity(data: Table, longest: int = 5) -> "Regularity | None":
    """Both figures for one map's tiles, or None for a map without cells."""
    if not (data.xsize and data.ysize and data.zsize):
        return None
    ground, objects = _read(data)
    edges = _edges(ground)
    total = sum(edge.length for edge in edges)
    ruled = sorted((e for e in edges if e.length >= LONG_EDGE),
                   key=lambda e: (-e.length, e.y, e.x))
    share = sum(e.length for e in ruled) / total if total else 0.0
    mirrored, fold = _fold(ground, objects)
    return Regularity(share, tuple(ruled[:longest]), mirrored, fold)


def regular_maps(project: Project, max_cells: int = MAX_REGULARITY_CELLS
                 ) -> "tuple[dict[int, Regularity], list[int]]":
    """The maps worth a look, by id, and those that were not measured.

    Unmeasured is a map without tile data, or one the budget left out. As in `map_tile_variety`, a map that would pass the budget is left out
    and the walk goes on, so a small map is not lost to a large one before it.
    """
    found: dict[int, Regularity] = {}
    unmeasured: list[int] = []
    for map_id, game_map in iter_maps(project):
        data = game_map.get("data")
        size = len(data.data) if isinstance(data, Table) else 0
        if not size or size > max_cells:
            unmeasured.append(map_id)
            continue
        max_cells -= size
        measured = map_regularity(data, longest=2)
        if measured is not None and measured.worth_a_look:
            found[map_id] = measured
    return found, unmeasured
