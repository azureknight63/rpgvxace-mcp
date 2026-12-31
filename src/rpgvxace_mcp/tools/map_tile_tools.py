"""Tile data: reading a rectangle of cells, filling one, and writing a grid.

Split from map_tools. One tool, one rectangle type, three ops -- the cleanest
of the three subjects that file held.
"""

from __future__ import annotations

from array import array
from typing import Any

from ..project import MAX_MAP_ID
from ..rubytypes import CELL_MASK, Table
from ..schema import (
    MAX_REGION_ID,
    MAX_SHADOW,
    META_LAYER,
    TILE_LAYER_COUNT,
    region_of,
    shadow_of,
    with_region,
    with_shadow,
)
from .map_common import (
    MAX_CELLS_PER_READ,
    TILE_VIEWS,
    _check_budget,
    _check_tile,
)
from .map_graphics import _cut_warning
from .registry import (
    ARR,
    Context,
    DRY_RUN,
    INT,
    STR,
    ToolError,
    as_int,
    check_op_args,
    need_int,
    one_of,
    opt_bool,
    opt_int,
    opt_int_default,
    opt_list,
    prop,
    schema,
    tool,
    write_reply,
)

# What each map_tiles op reads. "read" writes nothing, so it takes no
# dry_run; "fill" paints one id everywhere and "write" takes a grid, and each
# used to accept the other's argument and ignore it -- a fill carrying rows
# reported "filled ..." and never looked at them.
TILE_OP_ARGS = {
    "read": {"op", "map_id", "x", "y", "width", "height", "z", "view"},
    "fill": {"op", "map_id", "x", "y", "width", "height", "z", "view",
             "tile_id", "dry_run"},
    "write": {"op", "map_id", "x", "y", "width", "height", "z", "view",
              "rows", "dry_run"},
}


# Each view of a layer-3 word: how to read the part, and how to put a new
# value for it into the word without disturbing the other part.
_VIEW_CODECS = {
    "region": (region_of, with_region),
    "shadow": (shadow_of, with_shadow),
}


class _Rect:
    """The rectangle of one map_tiles call, and the table it sits in.

    Every op resolves the same five numbers from the same arguments, and each
    of those has a check that must not be skipped, so they are resolved once
    here rather than in a body that then branches three ways.
    """

    __slots__ = ("data", "map_id", "x", "y", "width", "height", "z", "view")

    def __init__(self, ctx: Context, args: dict[str, Any], map_id: int,
                 data: Table):
        self.data = data
        self.map_id = map_id
        # Resolved first, because it decides which layer z defaults to.
        self.view = one_of(args, "view", list(TILE_VIEWS), TILE_VIEWS[0])
        if self.view != "raw" and not ctx.project.profile.has_region_layer:
            raise ToolError(
                "view=%s reads the shadow and region layer of a VX Ace map. "
                "This is an %s project: its maps have %d tile layers and no "
                "region layer (%s)."
                % (self.view, ctx.project.profile.label, TILE_LAYER_COUNT,
                   "encounter areas are in the areas table"
                   if ctx.project.profile.has_encounter_areas else
                   "each map lists the troops it can meet in encounter_list"))
        if data.xsize < 1 or data.ysize < 1:
            # Named here, because every bound below is derived from these two:
            # an empty table used to be reported as "the default for x must be
            # at most -1, got 0", which is about an argument never sent.
            raise ToolError(
                "map %d has a tile table of %dx%d, so it has no cells to read "
                "or write. Give it a size with map_edit op=\"resize\" first."
                % (map_id, data.xsize, data.ysize))

        # Each axis is bounded before it is used. A negative x used to slip
        # past the fit check below, because the default width was computed
        # from it, and then failed deep in the Table with an error the model
        # could not act on.
        self.x = opt_int_default(args, "x", 0, minimum=0, maximum=data.xsize - 1)
        self.y = opt_int_default(args, "y", 0, minimum=0, maximum=data.ysize - 1)
        self.z = opt_int_default(args, "z",
                                 0 if self.view == "raw" else META_LAYER,
                                 minimum=0)
        if self.view != "raw" and self.z != META_LAYER:
            raise ToolError(
                "view=%s is part of layer %d, the shadow and region layer; "
                "layer %d holds tile ids. Leave z out, or send z=%d."
                % (self.view, META_LAYER, self.z, META_LAYER))
        if self.z >= data.zsize:
            # Named rather than bounded generically, so the message says which
            # layers this map actually has.
            raise ToolError("layer %d does not exist; this map has layers 0..%d"
                            % (self.z, data.zsize - 1))

        # Both defaults are at least 1, because x and y are capped one inside
        # the table's extents and an empty table is refused above; an explicit
        # value below 1 is refused by the bound. So there is no zero-size
        # rectangle left to test for.
        self.width = opt_int(args, "width", data.xsize - self.x, minimum=1)
        self.height = opt_int(args, "height", data.ysize - self.y, minimum=1)
        if self.x + self.width > data.xsize or self.y + self.height > data.ysize:
            raise ToolError(
                "the rectangle (%d, %d) %dx%d does not fit inside this %dx%d map"
                % (self.x, self.y, self.width, self.height,
                   data.xsize, data.ysize))

    @property
    def cells(self) -> int:
        return self.width * self.height

    def describe(self, ctx: Context) -> dict[str, Any]:
        return {"map_id": self.map_id, "x": self.x, "y": self.y,
                "width": self.width, "height": self.height, "z": self.z,
                "view": self.view,
                "layer": ctx.project.profile.map_layers.get(
                    self.z, "layer %d (not used by this engine)" % self.z)}

    def _row_start(self, dy: int) -> int:
        """Where one row of this rectangle begins in the flat buffer."""
        plane = self.data.xsize * self.data.ysize
        return (self.z * plane + (self.y + dy) * self.data.xsize + self.x)

    def read(self) -> list[list[int]]:
        """One slice per row off the flat buffer.

        `Table.get` is two Python calls, three bounds compares and an index
        multiply per cell, and MAX_CELLS_PER_READ is 20,000 of them -- about
        30x the cost of the slices below. The same conversion `_tile_counts`
        and `_cells_outside` already carry, in the tile tool that is the
        primary path for reading tiles and was not converted with them.

        The rectangle is checked against the table's extents before this is
        reached (`_check_budget`), which is what makes it safe to bypass the
        per-cell bounds test rather than merely faster.
        """
        buffer = self.data.data
        # `_row_start` recomputes the layer plane, so it is called once per
        # row rather than twice.
        starts = [self._row_start(dy) for dy in range(self.height)]
        rows = [list(buffer[start:start + self.width]) for start in starts]
        if self.view == "raw":
            return rows
        part = _VIEW_CODECS[self.view][0]
        return [[part(word) for word in row] for row in rows]

    def paint(self, cells: "list[int]") -> None:
        """Write one value per cell, left to right and top to bottom.

        One slice assignment per row, for the reason `read` gives. The mask
        is applied here because `Table.set` is what used to apply it, and a
        cell that does not fit two bytes would otherwise be written whole.

        Under a region or shadow view each value is one part of the stored
        word, and the other part is read back and kept: painting a region
        over a shadowed wall must not erase the shadow.
        """
        buffer = self.data.data
        merge = (None if self.view == "raw" else _VIEW_CODECS[self.view][1])
        for dy in range(self.height):
            row = cells[dy * self.width:(dy + 1) * self.width]
            start = self._row_start(dy)
            if merge is not None:
                row = [merge(old, value) for old, value
                       in zip(buffer[start:start + len(row)], row)]
            buffer[start:start + len(row)] = array(
                buffer.typecode, (value & CELL_MASK for value in row))


def _cells_to_fill(ctx: Context, args: dict[str, Any],
                   rect: _Rect) -> "tuple[list[int], str]":
    """One tile id for every cell of the rectangle."""
    tile_id = opt_int(args, "tile_id")
    if tile_id is None:
        raise ToolError("fill needs a tile_id")
    _check_tile(ctx, tile_id, rect.z, "tile_id", rect.view)
    _check_budget(rect.cells, "fill")
    return ([tile_id] * rect.cells,
            "filled %dx%d at (%d, %d) layer %d with %s %d"
            % (rect.width, rect.height, rect.x, rect.y, rect.z,
               "tile" if rect.view == "raw" else rect.view, tile_id))


def _cells_from_rows(ctx: Context, args: dict[str, Any],
                     rect: _Rect) -> "tuple[list[int], str]":
    """The caller's grid, flattened, with every value checked first.

    Every value before the first cell is written: `Table.set` masks what it
    stores, so an out-of-range id used to be written as some other tile
    entirely -- and validating inside the write loop left the rows before the
    bad one in the cached map.
    """
    rows = opt_list(args, "rows")
    if len(rows) != rect.height:
        raise ToolError("rows has %d rows but the rectangle is %d tall"
                        % (len(rows), rect.height))
    _check_budget(rect.cells, "write")
    cells: list[int] = []
    for dy, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != rect.width:
            raise ToolError(
                "row %d has %s cells but the rectangle is %d wide"
                % (dy, len(row) if isinstance(row, list) else "?", rect.width))
        for dx, value in enumerate(row):
            # Built eagerly, unlike `_AssetChecker.check`'s location and
            # `check_commands`' `Location.at`: those two build an object
            # with twenty-six named attribute operations, and this is a
            # nine-character format that `as_int` and `_check_tile` both
            # take as a `str`. Deferring it would mean a closure per cell,
            # which allocates what it saves.
            where = "rows[%d][%d]" % (dy, dx)
            tile_id = as_int(value, where)
            _check_tile(ctx, tile_id, rect.z, where, rect.view)
            cells.append(tile_id)
    return (cells, "wrote %dx%d %s at (%d, %d) layer %d"
            % (rect.width, rect.height,
               "tiles" if rect.view == "raw" else rect.view + " values",
               rect.x, rect.y, rect.z))


@tool(
    "map_tiles",
    "Read or write map tile data",
    "Read a rectangle of tile ids, write one back, or flood a rectangle with a "
    "single tile. Tiles are addressed x, y (from the top-left) on layer z. "
    "Layers 0, 1 and 2 hold tile ids on both engines: 0 the ground, 1 tiles "
    "drawn over it, 2 the upper (B-E) tiles. VX Ace has a fourth layer, 3, "
    "that holds no tiles: each cell is one word, region * 256 + shadow, with "
    "a region id 0-%d above four shadow-quarter bits 0-%d. view=region or "
    "view=shadow reads and writes just that part of layer 3 and keeps the "
    "other (z defaults to 3 with a view); the default view=raw is the stored "
    "value. map_get reports the layers a given map actually has. Rows come "
    "back as arrays of values, top row first. A write that leaves a piece of "
    "a multi-tile object without the rest of it carries "
    "cut_objects_warning; map_objects places such objects whole." % (MAX_REGION_ID, MAX_SHADOW),
    schema({
        "map_id": prop(INT, "Which map.", minimum=1, maximum=MAX_MAP_ID),
        "op": prop(STR, "read (default), write, or fill.",
                   enum=list(TILE_OP_ARGS)),
        "x": prop(INT, "Left edge of the rectangle (default 0).", minimum=0),
        "y": prop(INT, "Top edge of the rectangle (default 0).", minimum=0),
        "width": prop(INT, "Rectangle width (default: to the map's right "
                           "edge). Width times height is at most %d cells per "
                           "call." % MAX_CELLS_PER_READ, minimum=1),
        "height": prop(INT, "Rectangle height (default: to the map's bottom edge).",
                       minimum=1),
        "z": prop(INT, "Layer: 0, 1 and 2 are tile layers (ground, over the "
                       "ground, upper B-E tiles); on VX Ace 3 is the shadow "
                       "and region layer. Default 0, or 3 with a view. "
                       "map_get reports the layers a given map has.",
                  minimum=0),
        "view": prop(STR, "raw (default): the stored value. region or shadow "
                          "(VX Ace layer 3 only): just the region id (0-%d) "
                          "or the shadow bits (0-%d) of each cell; a write "
                          "keeps the other part." % (MAX_REGION_ID, MAX_SHADOW),
                     enum=list(TILE_VIEWS)),
        "rows": prop(ARR, "For write: rows of values in the chosen view, top "
                          "row first. "
                          "width and height are NOT inferred from it -- "
                          "they default to the rest of the map, so send "
                          "both alongside rows: len(rows) must equal "
                          "height, and every row must be width long.",
                     items={"type": ARR, "items": {"type": INT}}),
        "tile_id": prop(INT, "For fill: the value to write into every cell. "
                             "Tile layers take 0-65535. Raw layer 3 takes "
                             "region * 256 + shadow; view=region takes 0-%d "
                             "and view=shadow 0-%d (1 top-left, 2 top-right, "
                             "4 bottom-left, 8 bottom-right quarter)."
                             % (MAX_REGION_ID, MAX_SHADOW), minimum=0),
        "dry_run": DRY_RUN,
    }, ["map_id"]),
    writes=True,
)
def map_tiles(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    """Read, write or flood a rectangle of tile ids on one layer.

    Every coordinate and every value is checked before the first cell is
    written, because Table.set masks what it stores: an out-of-range id
    would otherwise be saved as a different tile.
    """
    map_id = need_int(args, "map_id", minimum=1, maximum=MAX_MAP_ID)
    op = one_of(args, "op", list(TILE_OP_ARGS), "read")
    check_op_args(op, args, TILE_OP_ARGS, "map_tiles")
    game_map = ctx.project.load_map(map_id)
    data = game_map.get("data")
    if not isinstance(data, Table):
        raise ToolError("map %d has no tile table" % map_id)

    rect = _Rect(ctx, args, map_id, data)
    region = rect.describe(ctx)
    if op == "read":
        _check_budget(rect.cells, "read")
        region["rows"] = rect.read()
        return region

    cells, summary = (_cells_to_fill(ctx, args, rect) if op == "fill"
                      else _cells_from_rows(ctx, args, rect))
    dry_run = opt_bool(args, "dry_run")
    filename = ctx.project.map_file(map_id)
    with ctx.staged(filename) as write_landed:
        rect.paint(cells)
        warning = ({} if rect.z >= TILE_LAYER_COUNT else _cut_warning(
            ctx, game_map, (rect.x, rect.y, rect.width, rect.height)))
        write = write_landed.save(filename, dry_run=dry_run,
                                  tool="map_tiles", summary=summary)
    region["changed"] = summary
    region["write"] = write
    region.update(warning)
    # `changed` becomes `would_change`: "filled 5x5 at (0, 0) with tile 12"
    # is a sentence about something that happened, and on a dry run it did
    # not.
    return write_reply(region, dry_run)
