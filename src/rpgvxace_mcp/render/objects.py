"""Which tiles of a B-E sheet are pieces of one object, read from its pixels.

A tree on a tileset sheet is not one tile but four, nine or sixteen, and
nothing in the project's data says so: a map stores ids, and an id with its
other pieces missing is a perfectly valid map. The sheet's picture does say
so. Where an object runs across a tile border, the pixels on the two sides of
the border carry on from each other -- the same outline at the same place, in
nearly the same colours -- and where two unrelated tiles only sit side by side
on the sheet they do not.

Everything here is built on that one comparison (`joined`):

* `SheetPieces.partner` -- the neighbouring tile on the sheet that carries a
  tile on over one of its sides, if any;
* `SheetPieces.enders` -- for a side with an open edge and no such neighbour
  (the middle piece of a stack), the tiles anywhere on the sheet that fit it;
* `SheetPieces.objects` -- the sheet cut into whole objects;
* `find_cuts` -- the cells of a map where a piece's open side meets something
  that does not carry it on.

It is a reading of pictures, so it is a prompt to look rather than a proof.
The thresholds were set on stock and hand-drawn sheets, erring towards
silence: square tiles that fill their cell (crates, planks, shelves in a row)
have no outline to compare and are never called pieces. Knows nothing of
projects, like the rest of this package.
"""

from __future__ import annotations

from typing import (
    Callable,
    Iterable,
    Iterator,
    NamedTuple,
    Protocol,
    Sequence,
)

from .png import Image
from .tiles import TILE


SHEET_COLUMNS = 16
SHEET_ROWS = 16
TILES_PER_SHEET = 256

# Side name -> the step to the neighbour, and the side that faces back.
SIDES = {"right": (1, 0), "left": (-1, 0), "below": (0, 1), "above": (0, -1)}
FACING = {"right": "left", "left": "right", "below": "above",
          "above": "below"}

# A pixel at least this opaque is the object; below it is shadow or glow,
# which artists do let run into a border and stop.
OPAQUE = 200

# An edge covering this share of the side has no outline left to compare.
_NEARLY_FULL = 0.9
# ... so one of the tiles must then show an outline somewhere: at least this
# many clear pixels, out of 1,024. Two solid squares are never called joined.
_MIN_CLEAR = 40
# Fewer opaque border pixels than this is a post or a vine: colours must
# match more closely, since so few of them agree by chance.
_THIN = 8
# How many pixels in from the border an edge's overall colour is taken from.
_DEEP = 4
# The narrowest open edge `enders` looks for a fit for.
_MIN_OPEN = 8


class Edge(NamedTuple):
    """One side of a tile or frame: the border pixels and those just inside.

    ``deep`` sums the first `_DEEP` pixels in from each border pixel, so a
    side has an overall colour as well as a last line.
    """

    length: int
    mask: int
    border: "tuple[tuple[int, int, int], ...]"
    inner: "tuple[tuple[int, int, int], ...]"
    deep: "tuple[tuple[int, int, int], ...]"

    @property
    def opaque(self) -> int:
        return bin(self.mask).count("1")


def read_edge(image: Image, x: int, y: int, width: int, height: int,
              side: str) -> Edge:
    """The edge of one rectangle of a picture that lies inside it."""
    data, stride = image.data, image.width
    if side in ("left", "right"):
        length = height
        start = y * stride + (x if side == "left" else x + width - 1)
        along, inward = stride, 1 if side == "left" else -1
    else:
        length = width
        start = (y if side == "above" else y + height - 1) * stride + x
        along, inward = 1, stride if side == "above" else -stride
    mask = 0
    border, inner, deep = [], [], []
    for i in range(length):
        line = [(start + i * along + step * inward) * 4
                for step in range(_DEEP)]
        if data[line[0] + 3] >= OPAQUE:
            mask |= 1 << i
        colours = [(data[at], data[at + 1], data[at + 2]) for at in line]
        border.append(colours[0])
        inner.append(colours[1])
        deep.append((sum(c[0] for c in colours), sum(c[1] for c in colours),
                     sum(c[2] for c in colours)))
    return Edge(length, mask, tuple(border), tuple(inner), tuple(deep))


def _apart(a: "tuple[int, int, int]", b: "tuple[int, int, int]") -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


class _Fit(NamedTuple):
    """How two facing edges compare: pixels in both and either, colours."""

    both: int
    either: int
    full: bool
    seam: float
    texture: float
    line_colour: float
    deep_colour: float


def _fit(a: Edge, b: Edge) -> "_Fit | None":
    """The comparison, or None when no opaque pixel faces another.

    ``seam`` is the mean colour step across the border and ``texture`` the
    mean step one pixel further in on each side: a border inside one object
    is about as rough as the object itself. The two ``_colour`` figures are
    how far apart the sides are on average, over the last line and over the
    last few: leaves differ pixel by pixel, but not on the whole.
    """
    common = a.mask & b.mask
    if a.length != b.length or not common:
        return None
    both = bin(common).count("1")
    seam = texture = 0
    line = [0, 0, 0]
    deep = [0, 0, 0]
    for i in range(a.length):
        if common >> i & 1:
            seam += _apart(a.border[i], b.border[i])
            texture += (_apart(a.border[i], a.inner[i])
                        + _apart(b.border[i], b.inner[i]))
            for c in range(3):
                line[c] += a.border[i][c] - b.border[i][c]
                deep[c] += a.deep[i][c] - b.deep[i][c]
    full = min(a.opaque, b.opaque) >= _NEARLY_FULL * a.length
    return _Fit(both, bin(a.mask | b.mask).count("1"), full,
                seam / (3 * both), texture / (6 * both),
                sum(map(abs, line)) / (3 * both),
                sum(map(abs, deep)) / (3 * both * _DEEP))


def joined(a: Edge, b: Edge, clear_a: int = TILE * TILE,
           clear_b: int = TILE * TILE) -> bool:
    """Whether two facing edges are the inside of one object."""
    fit = _fit(a, b)
    if fit is None or fit.both < 2:
        return False
    if fit.full and max(clear_a, clear_b) < _MIN_CLEAR:
        return False
    if (fit.both >= _THIN and fit.both >= 0.6 * fit.either and fit.seam <= 28
            and fit.line_colour <= 14 and fit.deep_colour <= 12):
        return True
    if fit.full:
        return fit.both >= 0.85 * fit.either and fit.seam <= 18
    if fit.both < _THIN:
        return (fit.both >= 0.6 * fit.either and fit.seam <= 12
                and fit.texture <= 40)
    return (fit.both >= 0.85 * fit.either
            and fit.seam <= min(28, max(18, fit.texture * 1.3)))


def carries_on(a: Edge, b: Edge) -> bool:
    """Whether `b` may stand where `a`'s own next piece belongs.

    Looser than `joined`: a forest repeats and varies its middle pieces, and
    what matters there is that no straight cut shows.
    """
    fit = _fit(a, b)
    if fit is None or fit.both < 2:
        return False
    if fit.full:
        return fit.seam <= max(28, fit.texture * 1.5)
    return joined(a, b) or (fit.both >= 0.8 * fit.either and fit.seam
                            <= min(40, max(18, fit.texture * 1.3)))


def cell_of(index: int) -> "tuple[int, int]":
    """Column and row on the picture of tile 0-255 of a B-E sheet."""
    return index % 8 + (8 if index >= 128 else 0), index % 128 // 8


def index_at(column: int, row: int) -> "int | None":
    """The reverse of `cell_of`, or None off the sheet."""
    if not (0 <= column < SHEET_COLUMNS and 0 <= row < SHEET_ROWS):
        return None
    return row * 8 + column % 8 + (128 if column >= 8 else 0)


def _box(group: Iterable[int]) -> "tuple[int, int, int, int]":
    """The rectangle a set of tiles covers: left, top, right, bottom."""
    cells = [cell_of(i) for i in group]
    return (min(c for c, _ in cells), min(r for _, r in cells),
            max(c for c, _ in cells), max(r for _, r in cells))


def _overlap(a: "tuple[int, int, int, int]",
             b: "tuple[int, int, int, int]") -> bool:
    return (a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3])


class SheetObject(NamedTuple):
    """One whole object: its rectangle on the sheet, and its tiles by row.

    A cell of ``rows`` is a tile index, or None where the rectangle holds
    nothing that belongs to the object.
    """

    column: int
    row: int
    rows: "tuple[tuple[int | None, ...], ...]"

    @property
    def tiles(self) -> "list[int]":
        return [t for row in self.rows for t in row if t is not None]


class SheetPieces:
    """One decoded B-E sheet, and what its tiles are pieces of."""

    def __init__(self, image: Image):
        self.image = image
        self._edges: "dict[tuple[int, str], Edge]" = {}
        self._clear: "dict[int, int]" = {}
        self._partners: "dict[tuple[int, str], int | None]" = {}
        self._enders: "dict[tuple[int, str], tuple[int, ...]]" = {}
        self._objects: "list[SheetObject] | None" = None

    def on_sheet(self, index: int) -> bool:
        """False for a tile the picture is too small to hold."""
        column, row = cell_of(index)
        return ((column + 1) * TILE <= self.image.width
                and (row + 1) * TILE <= self.image.height)

    def clear(self, index: int) -> int:
        """How many of the tile's 1,024 pixels are not the object."""
        if index not in self._clear:
            total = TILE * TILE
            if self.on_sheet(index):
                column, row = cell_of(index)
                data, stride = self.image.data, self.image.width
                for y in range(row * TILE, (row + 1) * TILE):
                    start = (y * stride + column * TILE) * 4 + 3
                    total -= sum(alpha >= OPAQUE for alpha
                                 in data[start:start + TILE * 4:4])
            self._clear[index] = total
        return self._clear[index]

    def blank(self, index: int) -> bool:
        return self.clear(index) == TILE * TILE

    def empty(self, index: int) -> bool:
        """Nothing drawn at all. A tile of pure shadow is blank, not empty."""
        if not self.on_sheet(index):
            return True
        column, row = cell_of(index)
        data, stride = self.image.data, self.image.width
        return not any(
            any(data[start + 3:start + TILE * 4:4]) for start in
            ((y * stride + column * TILE) * 4
             for y in range(row * TILE, (row + 1) * TILE)))

    def edge(self, index: int, side: str) -> Edge:
        key = (index, side)
        if key not in self._edges:
            column, row = cell_of(index)
            self._edges[key] = read_edge(self.image, column * TILE, row * TILE,
                                         TILE, TILE, side)
        return self._edges[key]

    def fits(self, index: int, side: str, other: int) -> bool:
        return joined(self.edge(index, side), self.edge(other, FACING[side]),
                      self.clear(index), self.clear(other))

    def partner(self, index: int, side: str) -> "int | None":
        """The tile beside this one on the sheet, if it is the same object."""
        key = (index, side)
        if key not in self._partners:
            column, row = cell_of(index)
            dx, dy = SIDES[side]
            other = index_at(column + dx, row + dy)
            if (other is None or self.blank(index) or self.blank(other)
                    or not self.fits(index, side, other)):
                other = None
            self._partners[key] = other
        return self._partners[key]

    def enders(self, index: int, side: str) -> "tuple[int, ...]":
        """What fits an open side that has no partner beside it.

        The middle piece of a tall bush or a column is often drawn away from
        its ends. A side counts as open only if some other tile of the sheet
        matches it almost exactly; most flat sides (a crate's base, a window
        sill) match nothing and are simply where the object stops.
        """
        key = (index, side)
        if key not in self._enders:
            self._enders[key] = self._find_enders(index, side)
        return self._enders[key]

    def _find_enders(self, index: int, side: str) -> "tuple[int, ...]":
        if (self.clear(index) < _MIN_CLEAR or self.blank(index)
                or self.partner(index, side) is not None):
            return ()
        edge = self.edge(index, side)
        if edge.opaque < _MIN_OPEN:
            return ()
        out = []
        for other in range(TILES_PER_SHEET):
            if self.blank(other) or self.clear(other) < _MIN_CLEAR:
                continue
            fit = _fit(edge, self.edge(other, FACING[side]))
            if (fit is not None and fit.both >= 0.9 * fit.either
                    and fit.seam <= 10):
                out.append(other)
        # Matching nothing but itself is a pattern made to repeat (a fence, a
        # rope), and a repeating pattern may stop anywhere.
        return tuple(out) if set(out) - {index} else ()

    def objects(self) -> "list[SheetObject]":
        """Every object of more than one tile, in sheet order."""
        if self._objects is None:
            self._objects = self._find_objects()
        return self._objects

    def _find_objects(self) -> "list[SheetObject]":
        group_of = {i: {i} for i in range(TILES_PER_SHEET)}

        def merge(a: int, b: int) -> None:
            if group_of[a] is not group_of[b]:
                group_of[a] |= group_of[b]
                for member in group_of[b]:
                    group_of[member] = group_of[a]

        for index in range(TILES_PER_SHEET):
            for side in ("right", "below"):
                other = self.partner(index, side)
                if other is not None:
                    merge(index, other)
        # Two groups whose rectangles overlap are parts of one object whose
        # texture hid the join between them.
        while True:
            groups = list({id(g): g for g in group_of.values()
                           if len(g) > 1}.values())
            pair = next(((a, b) for n, a in enumerate(groups)
                         for b in groups[n + 1:]
                         if _overlap(_box(a), _box(b))), None)
            if pair is None:
                break
            merge(min(pair[0]), min(pair[1]))
        out = []
        for group in groups:
            left, top, right, bottom = _box(group)
            rows = []
            for row in range(top, bottom + 1):
                line: "list[int | None]" = []
                for column in range(left, right + 1):
                    tile = index_at(column, row)
                    # A tile inside the rectangle and in no group of its own
                    # is the object's too: the solid middle of a crown has no
                    # outline to be joined by, and a loose twig or the far
                    # end of a shadow no contact.
                    line.append(tile if tile is not None
                                and not self.empty(tile) else None)
                rows.append(tuple(line))
            out.append(SheetObject(left, top, tuple(rows)))
        return sorted(out, key=lambda o: (o.row, o.column))

    def object_of(self, index: int) -> SheetObject:
        """The object a tile belongs to; a tile of its own is a 1 x 1 one."""
        for found in self.objects():
            if index in found.tiles:
                return found
        column, row = cell_of(index)
        return SheetObject(column, row, ((index,),))


class Cut(NamedTuple):
    """A placed piece whose object stops at one side of its cell."""

    x: int
    y: int
    z: int
    tile_id: int
    side: str
    needs: "tuple[int, ...]"


class Sheets(Protocol):
    """Sheets by number: a dict of them, or something that reads on demand."""

    def get(self, number: int) -> "SheetPieces | None":
        """The sheet's pieces, or None when there is no reading it."""


def find_cuts(cells: Iterable["tuple[int, int, int, int]"],
              at: Callable[[int, int], "Sequence[int] | None"],
              sheets: "Sheets") -> "Iterator[Cut]":
    """Every cut among placed tiles given as ``(x, y, z, tile_id)``.

    ``at`` gives all the tile ids drawn in a cell, whatever drew them, or
    None off the map: an object may run off the edge of the world.
    ``sheets`` gives the pieces of B, C, D and E for 0 to 3; a tile of a
    sheet that is not there is not judged.
    """
    for x, y, z, tile_id in cells:
        if not 0 < tile_id < 4 * TILES_PER_SHEET:
            continue
        base = tile_id - tile_id % TILES_PER_SHEET
        sheet = sheets.get(base // TILES_PER_SHEET)
        if sheet is None:
            continue
        index = tile_id - base
        for side, (dx, dy) in SIDES.items():
            partner = sheet.partner(index, side)
            needs = ((partner,) if partner is not None
                     else sheet.enders(index, side))
            if not needs:
                continue
            around = at(x + dx, y + dy)
            if around is None or any(base + n in around for n in needs):
                continue
            edge = sheet.edge(index, side)
            if (dx and partner is not None and _contact(
                    edge, sheet.edge(partner, FACING[side])) < _THIN):
                # A beam's or a rope's end: a post that joins the next one in
                # a long run also stands at the end of a short one.
                continue
            if any(_drawn_edge_fits(edge, other, side, sheets)
                   for other in around):
                continue
            yield Cut(x, y, z, tile_id, side,
                      tuple(base + n for n in needs))


def _contact(a: Edge, b: Edge) -> int:
    """How many pixels of two facing edges meet."""
    return bin(a.mask & b.mask).count("1")


def _drawn_edge_fits(edge: Edge, tile_id: int, side: str,
                     sheets: "Sheets") -> bool:
    if not 0 < tile_id < 4 * TILES_PER_SHEET:
        return False
    sheet = sheets.get(tile_id // TILES_PER_SHEET)
    index = tile_id % TILES_PER_SHEET
    return (sheet is not None and sheet.on_sheet(index)
            and carries_on(edge, sheet.edge(index, FACING[side])))
