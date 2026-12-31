"""map_objects: the trees, statues and tents that are several tiles each.

`map_tiles` writes ids and `map_paint` writes terrain; neither knows that id
93 is the top of a bush whose trunk is id 101. This tool reads that from the
tileset's picture (`render.objects`) and offers the three things building
with objects needs: seeing a sheet with its ids and its objects framed,
placing an object whole wherever it should stand, and finding the pieces on a
map that stand without the rest.
"""

from __future__ import annotations

from typing import Any

from ..map_guide import MAP_GUIDE
from ..project import MAX_MAP_ID
from ..render import png
from ..render.canvas import (
    blend_rect,
    blit,
    draw_number,
    new_surface,
    resize_nearest,
    to_rgb,
)
from ..render.objects import (
    SheetPieces,
    TILES_PER_SHEET,
    cell_of,
    index_at,
)
from ..render.tiles import TILE
from ..rubytypes import RubyObject, Table
from ..schema import TILE_LAYER_COUNT, on_map
from .map_graphics import (
    MAX_INLINE_IMAGE_BYTES,
    OBJECT_SHEETS,
    _ObjectSheets,
    _cut_rows,
    _cut_warning,
    _layout_figures,
    _map_cuts,
    _tileset_of,
    _write_picture,
)
from .registry import (
    ARR,
    BOOL,
    Context,
    DRY_RUN,
    INT,
    ImageReply,
    STR,
    ToolError,
    as_int,
    check_op_args,
    decoded,
    need_int,
    one_of,
    opt_bool,
    opt_int,
    opt_int_default,
    opt_list,
    partial,
    prop,
    schema,
    tool,
    write_reply,
)


# How many copies of an object one call places.
MAX_PLACEMENTS = 200
# How many tiles an object's rectangle may be on a side: a whole sheet half.
MAX_OBJECT_SIDE = 16
# How many occupied cells a refusal names.
_NAMED_CELLS = 10

# How much larger than the game a sheet is shown, so that an id fits on a tile.
_SHEET_SCALE = 2
_SHEET_BACKGROUND = (150, 120, 160, 255)
_FRAME = (255, 235, 60)
_GRID = (70, 60, 80)


OBJECT_OP_ARGS = {
    "guide": {"op"},
    "sheet": {"op", "map_id", "tileset_id", "sheet"},
    "place": {"op", "map_id", "tile_id", "at", "columns", "rows", "z",
              "overwrite", "dry_run"},
    "check": {"op", "map_id"},
}


def _tileset_arg(ctx: Context, args: dict[str, Any]
                 ) -> "tuple[int, RubyObject]":
    """The tileset asked for, by its own id or by a map that uses it."""
    tileset_id = opt_int(args, "tileset_id", minimum=1)
    map_id = opt_int(args, "map_id", minimum=1, maximum=MAX_MAP_ID)
    if (tileset_id is None) == (map_id is None):
        raise ToolError("sheet needs a map_id or a tileset_id, and not both")
    if map_id is not None:
        return _tileset_of(ctx, ctx.project.load_map(map_id), False)
    entry = ctx.project.get_entry("tilesets", tileset_id)
    if not isinstance(entry, RubyObject):
        raise ToolError("there is no tileset %d" % tileset_id)
    return tileset_id, entry


def _one_sheet(ctx: Context, tileset: RubyObject, number: int) -> SheetPieces:
    sheets = _ObjectSheets(ctx, tileset)
    pieces = sheets.get(number)
    if pieces is None:
        raise ToolError("sheet %s of this tileset cannot be read: %s"
                        % (OBJECT_SHEETS[number],
                           sheets.not_read[OBJECT_SHEETS[number]]))
    return pieces


def _sheet_picture(pieces: SheetPieces, base: int) -> png.Image:
    """The sheet enlarged, with ids on its tiles and frames on its objects."""
    image = pieces.image
    # Cropped to the 16 x 16 tiles an id can name: a larger file is accepted
    # by the reader, and the rest of it is on no map.
    width = min(image.width, 16 * TILE)
    height = min(image.height, 16 * TILE)
    flat = new_surface(width, height, _SHEET_BACKGROUND)
    blit(flat, image, 0, 0, width, height, 0, 0)
    big = resize_nearest(flat, width * _SHEET_SCALE, height * _SHEET_SCALE)
    side = TILE * _SHEET_SCALE
    for at in range(0, big.width, side):
        blend_rect(big, at, 0, 1, big.height, _GRID, 160)
    for at in range(0, big.height, side):
        blend_rect(big, 0, at, big.width, 1, _GRID, 160)
    for found in pieces.objects():
        x, y = found.column * side + 1, found.row * side + 1
        w, h = len(found.rows[0]) * side - 2, len(found.rows) * side - 2
        for rect in ((x, y, w, 3), (x, y + h - 3, w, 3), (x, y, 3, h),
                     (x + w - 3, y, 3, h)):
            blend_rect(big, *rect, _FRAME, 255)
    for index in range(TILES_PER_SHEET):
        if not pieces.empty(index):
            column, row = cell_of(index)
            draw_number(big, column * side + 4, row * side + 4, base + index)
    return big


def _op_sheet(ctx: Context, args: dict[str, Any]) -> "dict | ImageReply":
    tileset_id, tileset = _tileset_arg(ctx, args)
    letter = one_of(args, "sheet", list(OBJECT_SHEETS), OBJECT_SHEETS[0])
    number = OBJECT_SHEETS.index(letter)
    base = number * TILES_PER_SHEET
    pieces = _one_sheet(ctx, tileset, number)
    picture = _sheet_picture(pieces, base)
    encoded = png.encode(picture.width, picture.height, to_rgb(picture), 3)
    path = _write_picture(ctx, encoded, tileset_id, "sheet")
    inline = len(encoded) <= MAX_INLINE_IMAGE_BYTES
    reply: dict[str, Any] = {
        "tileset": {"id": tileset_id, "name": decoded(ctx, tileset.get("name"))},
        "sheet": letter, "first_tile_id": base,
        "image": {"path": str(path), "width": picture.width,
                  "height": picture.height, "bytes": len(encoded),
                  "inline": inline},
        "objects": [{"tiles": [[0 if t is None else base + t for t in row]
                               for row in found.rows]}
                    for found in pieces.objects()],
    }
    reply.update(partial("objects", notes=(
        "Each is one object as rows of tile ids, 0 where it is empty; the "
        "picture frames them. Read from the art, so check against the "
        "picture: a tile in no object stands alone.",)))
    if not inline:
        reply.update(partial("image", notes=(
            "the PNG is over the %d bytes a reply carries; read it from path."
            % MAX_INLINE_IMAGE_BYTES,)))
        return reply
    return ImageReply(reply, encoded)


def _object_rows(pieces: SheetPieces, tile_id: int, columns: "int | None",
                 rows: "int | None") -> "list[list[int | None]]":
    """The tile ids to place: a named rectangle, or the whole object."""
    index = tile_id % TILES_PER_SHEET
    base = tile_id - index
    if columns is None and rows is None:
        found: "Any" = pieces.object_of(index).rows
    else:
        left, top = cell_of(index)
        found = [[index_at(left + dx, top + dy) for dx in range(columns or 1)]
                 for dy in range(rows or 1)]
        if any(tile is None for row in found for tile in row):
            raise ToolError(
                "%d x %d tiles from tile %d run off the sheet, which is 16 "
                "tiles each way; tile %d is at column %d, row %d of it"
                % (columns or 1, rows or 1, tile_id, tile_id, left, top))
    placed = [[None if tile is None or pieces.empty(tile) else base + tile
               for tile in row] for row in found]
    if not any(tile is not None for row in placed for tile in row):
        raise ToolError("tile %d is empty on its sheet, so there is nothing "
                        "to place" % tile_id)
    return placed


def _positions(args: dict[str, Any]) -> "list[tuple[int, int]]":
    at = opt_list(args, "at")
    if not at or len(at) > MAX_PLACEMENTS:
        raise ToolError("place needs at: 1 to %d [x, y] pairs, the cell each "
                        "copy's top-left tile goes to; got %d"
                        % (MAX_PLACEMENTS, len(at)))
    out = []
    for i, pair in enumerate(at):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ToolError("at[%d] must be a pair [x, y]" % i)
        out.append((as_int(pair[0], "at[%d][0]" % i),
                    as_int(pair[1], "at[%d][1]" % i)))
    return out


def _op_place(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    map_id = need_int(args, "map_id", minimum=1, maximum=MAX_MAP_ID)
    tile_id = need_int(args, "tile_id", minimum=1,
                       maximum=len(OBJECT_SHEETS) * TILES_PER_SHEET - 1)
    positions = _positions(args)
    columns = opt_int(args, "columns", minimum=1, maximum=MAX_OBJECT_SIDE)
    rows = opt_int(args, "rows", minimum=1, maximum=MAX_OBJECT_SIDE)
    z = opt_int_default(args, "z", TILE_LAYER_COUNT - 1, 0,
                        TILE_LAYER_COUNT - 1)
    overwrite = opt_bool(args, "overwrite")
    dry_run = opt_bool(args, "dry_run")

    game_map = ctx.project.load_map(map_id)
    data = game_map.get("data")
    if not isinstance(data, Table) or z >= data.zsize:
        raise ToolError("map %d has no tile layer %d" % (map_id, z))
    _, tileset = _tileset_of(ctx, game_map, False)
    pieces = _one_sheet(ctx, tileset, tile_id // TILES_PER_SHEET)
    shape = _object_rows(pieces, tile_id, columns, rows)

    # Everything is decided before the first cell is written, so a refusal
    # leaves the cached map as it was.
    writes: dict[tuple[int, int], int] = {}
    occupied, off_map = [], 0
    for i, (left, top) in enumerate(positions):
        landed = 0
        for dy, row in enumerate(shape):
            for dx, tile in enumerate(row):
                if tile is None:
                    continue
                x, y = left + dx, top + dy
                if not on_map(x, y, data.xsize, data.ysize):
                    off_map += 1
                    continue
                landed += 1
                if (x, y) in writes or data.get(x, y, z):
                    occupied.append((x, y))
                writes[x, y] = tile
        if not landed:
            raise ToolError("at[%d] = [%d, %d] puts the whole object outside "
                            "this %d x %d map" % (i, left, top, data.xsize,
                                                  data.ysize))
    if occupied and not overwrite:
        raise ToolError(
            "%d cells on layer %d already hold a tile or are wanted by two "
            "copies: %s%s. Writing there would cut whatever they belong to. "
            "Move the object, put it on another layer (z=1 behind, z=2 in "
            "front) to overlap, clear the old one whole with map_tiles fill "
            "tile_id=0, or pass overwrite=true."
            % (len(occupied), z,
               ", ".join("(%d, %d)" % cell for cell in occupied[:_NAMED_CELLS]),
               " ..." if len(occupied) > _NAMED_CELLS else ""))

    summary = "placed %d of the %d x %d object with tile %d on layer %d" % (
        len(positions), len(shape[0]), len(shape), tile_id, z)
    filename = ctx.project.map_file(map_id)
    with ctx.staged(filename) as landed_write:
        for (x, y), tile in writes.items():
            data.set(x, y, z, tile)
        warning = _cut_warning(ctx, game_map, *(
            (x, y, len(shape[0]), len(shape)) for x, y in positions))
        write = landed_write.save(filename, dry_run=dry_run,
                                  tool="map_objects", summary=summary)
    reply: dict[str, Any] = {
        "map_id": map_id, "z": z,
        "object": [[tile or 0 for tile in row] for row in shape],
        "copies": len(positions), "cells_written": len(writes),
        "changed": summary, "write": write,
    }
    reply.update(partial("cells", notes=(
        "%d tiles fell outside the map and were not written; an object may "
        "run off the map's edge." % off_map if off_map else "",
        "%d occupied cells were overwritten." % len(occupied)
        if occupied else "")))
    reply.update(warning)
    return write_reply(reply, dry_run)


LAYOUT_NOTE = (
    "This layout is ruled or mirrored. Right for a room, a pier or a temple; "
    "wrong for a wood, a shore, a cave or a village. Step and bend the "
    "longest edges and make the two sides differ: section 4 of op=guide.")


def _op_check(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from ..analysis import map_regularity

    map_id = need_int(args, "map_id", minimum=1, maximum=MAX_MAP_ID)
    game_map = ctx.project.load_map(map_id)
    report = _map_cuts(ctx, game_map)
    rows, more = _cut_rows(report.cuts)
    reply: dict[str, Any] = {
        "map_id": map_id,
        "cut_sides": len(report.cuts),
        "cut_tiles": len({(c.x, c.y, c.z) for c in report.cuts}),
    }
    reply["cut_objects"] = rows
    reply.update(partial(
        "cut_objects", truncated=more, stopped=report.stopped, notes=(
        "Each row is one mistake and the cells [x, y, layer] it is on: the "
        "tile is a piece of a larger object, and nothing on its cut_side "
        "carries it on. needs_one_of names the pieces that would. Read from "
        "the art, so look at the cells with map_render before changing a map "
        "you did not build." if report.cuts else
        "No cut-off piece found among the B-E tiles. Thin or busy art, "
        "square tiles and event graphics are not judged; look at the map "
        "with map_render too.",)))
    reply.update(partial("sheets", not_read=report.not_read))
    layout = map_regularity(game_map.get("data"))
    if layout is None:
        reply.update(partial("layout", stopped="this map holds no tiles"))
    else:
        reply["layout"] = _layout_figures(layout)
        reply.update(partial("layout", notes=(
            LAYOUT_NOTE if layout.worth_a_look else "",)))
    return reply


@tool(
    "map_objects",
    "See, place and check whole tileset objects",
    "Work with trees, statues, tents and everything else on the B-E sheets "
    "that is several tiles. VX Ace. op=guide returns the rules for building "
    "a map that looks right: read it before building or decorating one. "
    "op=sheet draws a tileset sheet with the id on every tile and a frame "
    "round every multi-tile object, and lists the objects: look at it before "
    "using ids from it. op=place puts whole objects on a map: name any one "
    "tile of the object and the cells the copies go to (up to %d); "
    "a cell already in use is refused unless overwrite. op=check lists the "
    "tiles on a map that are pieces of an object cut off on some side -- a "
    "tree without its top, half a rock -- with the piece each needs, and "
    "gives the share of ground edges that run dead straight and of the map "
    "that is mirrored left to right. Which "
    "tiles belong together is read from the pixels at tile borders: reliable "
    "on outlined objects, silent on square tiles, sometimes wrong on very "
    "thin or busy art." % MAX_PLACEMENTS,
    schema({
        "op": prop(STR, "guide, sheet, place or check.",
                   enum=list(OBJECT_OP_ARGS)),
        "map_id": prop(INT, "The map to place on or check; for sheet, a map "
                            "whose tileset to show.",
                       minimum=1, maximum=MAX_MAP_ID),
        "tileset_id": prop(INT, "For sheet: the tileset, instead of a "
                                "map_id.", minimum=1),
        "sheet": prop(STR, "For sheet: which one (default B). Ids 0-255 are "
                           "B, 256-511 C, 512-767 D, 768-1023 E.",
                      enum=list(OBJECT_SHEETS)),
        "tile_id": prop(INT, "For place: any tile of the object; with columns "
                             "or rows, the top-left tile of the rectangle.",
                        minimum=1,
                        maximum=len(OBJECT_SHEETS) * TILES_PER_SHEET - 1),
        "at": prop(ARR, "For place: [x, y] for each copy, the cell its "
                        "top-left tile goes to. May be off the map (even "
                        "negative) when part of the object still lands on "
                        "it. At most %d." % MAX_PLACEMENTS,
                   items={"type": ARR, "items": {"type": INT}},
                   maxItems=MAX_PLACEMENTS),
        "columns": prop(INT, "For place: the object's width in tiles, when "
                             "the frame on the sheet is wrong (default: "
                             "read from the art).",
                        minimum=1, maximum=MAX_OBJECT_SIDE),
        "rows": prop(INT, "For place: its height, likewise.",
                     minimum=1, maximum=MAX_OBJECT_SIDE),
        "z": prop(INT, "For place: the tile layer (default 2, the upper one).",
                  minimum=0, maximum=TILE_LAYER_COUNT - 1),
        "overwrite": prop(BOOL, "For place: replace tiles already on that "
                                "layer (default false)."),
        "dry_run": DRY_RUN,
    }, ["op"]),
    writes=True,
)
def map_objects(ctx: Context, args: dict[str, Any]) -> "dict[str, Any] | ImageReply":
    """Whole objects: the guide, a sheet, a placement, or a check."""
    op = one_of(args, "op", list(OBJECT_OP_ARGS))
    check_op_args(op, args, OBJECT_OP_ARGS, "map_objects")
    if op == "guide":
        return {"guide": MAP_GUIDE}
    if ctx.project.engine != "vx_ace":
        raise ToolError(
            "map_objects reads VX Ace tilesets, and this is a %s project: how "
            "its tile ids map to its sheets is not verified here. op=guide "
            "works on any engine." % ctx.project.profile.label)
    return {"sheet": _op_sheet, "place": _op_place,
            "check": _op_check}[op](ctx, args)
