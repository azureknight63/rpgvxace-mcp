"""Graphics the map tools share: sheets read, pictures written, pieces checked.

Registers no tool. `map_render` draws maps from these sheets, `map_objects`
reads whole objects off them, and `map_tiles`, `map_stamp` and `map_critique`
ask the same question of a map: does it hold a piece of an object without the
rest of it. One decoded-sheet cache and one render folder serve them all.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, NamedTuple

from ..project import _contained
from ..render import png
from ..render.objects import (
    Cut,
    SheetPieces,
    TILES_PER_SHEET,
    find_cuts,
)
from ..rubytypes import RubyHash, RubyObject, Table, as_list
from ..schema import TILE_LAYER_COUNT, on_map
from .registry import Context, ToolError, decoded


# The largest PNG a reply also carries inline, as an MCP image block. The
# server refuses a reply whose text and base64 image pass its own budget, so
# this sits well under it (base64 is four characters for three bytes) and a
# render that worked is never turned into an error by its size; a larger
# picture is still written and its path returned. The same as the live
# screenshot's ceiling, so one size of picture comes back the same way.
MAX_INLINE_IMAGE_BYTES = 1_000_000


# How many pictures `.rpgvxace-mcp/renders/` keeps; the oldest go first. A
# render's name is a hash of its bytes, so an unchanged map re-renders to the
# file it already has and only a changed one adds to the folder.
MAX_KEPT_RENDERS = 40


# Decoded sheets, shared by every render this process makes. Keyed by file,
# modification time and size so an edited tileset is not served stale. A
# tileset is nine sheets of at most a few megabytes decoded.
MAX_CACHED_SHEETS = 24
_SHEETS: "OrderedDict[tuple[str, int, int], png.Image]" = OrderedDict()


def _read_sheet(path: Path) -> png.Image:
    """One decoded PNG, from the cache when the file has not changed."""
    info = path.stat()
    if info.st_size > png.MAX_PNG_BYTES:
        raise png.PngError("the file is %d bytes, above the %d this reader "
                           "opens" % (info.st_size, png.MAX_PNG_BYTES))
    key = (str(path), info.st_mtime_ns, info.st_size)
    cached = _SHEETS.get(key)
    if cached is not None:
        _SHEETS.move_to_end(key)
        return cached
    image = png.decode(path.read_bytes())
    _SHEETS[key] = image
    while len(_SHEETS) > MAX_CACHED_SHEETS:
        _SHEETS.popitem(last=False)
    return image


def _load_graphic(ctx: Context, kind: str, name: str) -> png.Image:
    """A PNG from the project or its RTP, or an error saying why not."""
    path = ctx.project.asset_file(kind, name)
    if path is None:
        raise ToolError("no file named \"%s\" in Graphics/%s or any RTP"
                        % (name, kind.capitalize()))
    if path.suffix.lower() != ".png":
        raise ToolError("%s is not a PNG, which is the only format this "
                        "renderer reads" % path.name)
    try:
        return _read_sheet(path)
    except (png.PngError, OSError) as exc:
        raise ToolError("%s: %s" % (path.name, exc)) from exc


def _tileset_of(ctx: Context, game_map: RubyObject, refresh: bool
                ) -> tuple[int, RubyObject]:
    tileset_id = game_map.get("tileset_id")
    if isinstance(tileset_id, bool) or not isinstance(tileset_id, int):
        raise ToolError("this map's tileset_id is not a number, so there is "
                        "no tileset to draw it with")
    entry = ctx.project.get_entry("tilesets", tileset_id, refresh)
    if not isinstance(entry, RubyObject):
        raise ToolError("this map uses tileset %d, which Tilesets does not "
                        "have, so its tiles have no sheets to be cut from"
                        % tileset_id)
    return tileset_id, entry


# The names `_write_picture` makes: `?` in the glob matches any character, so
# a person's `map-0001-holidaypic.png` in a shared folder looked like ours.
_OWN_PICTURE = re.compile(r"(?:map|sheet)-[0-9]{4}-[0-9a-f]{10}\.png")


def _write_picture(ctx: Context, data: bytes, number: int,
                   kind: str = "map") -> Path:
    """Put the PNG in the render folder, and trim the folder to its ceiling."""
    folder = ctx.project.render_dir()
    # Checked before it is made: a link planted as the work folder carried
    # the `mkdir` outside the project before the check below refused.
    if ctx.project.render_dir_override is None:
        _contained(folder, ctx.project.root, "the render folder")
    folder.mkdir(parents=True, exist_ok=True)
    name = "%s-%04d-%s.png" % (kind, number, hashlib.sha1(data).hexdigest()[:10])
    target = folder / name
    # A render folder inside the project is held to the project, so a link
    # planted there cannot carry the write somewhere else.
    if ctx.project.render_dir_override is None:
        _contained(target, ctx.project.root, "the render file")
    # A temp file made new, under a name of its own. `<picture>.tmp` was a
    # name an attacker could predict (the picture is named by a hash of its
    # bytes), and `write_bytes` follows a link planted there.
    descriptor, temporary_name = tempfile.mkstemp(
        dir=folder, prefix=name + ".", suffix=".tmp")
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temporary, target)
    except BaseException:
        # The trim below never matches a `.tmp`, so one left here stays.
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    # Only names this function writes: `map-*.png` also took the pictures a
    # person kept in a shared `--render-dir`.
    kept = sorted((p for p in folder.glob("*-????-??????????.png")
                   if p.is_file() and _OWN_PICTURE.fullmatch(p.name)),
                  key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for stale in kept[MAX_KEPT_RENDERS:]:
        try:
            stale.unlink()
        except OSError:
            pass
    return target


# The B-E sheets, which hold the objects; index 0-3 is their place in a tile
# id (id // 256), and 5 more is their place in a tileset's nine names.
OBJECT_SHEETS = ("B", "C", "D", "E")
_FIRST_OBJECT_SHEET = 5


# What the tiles of each decoded sheet are pieces of, kept beside the decoded
# picture it was read from and dropped with it.
_PIECES: "OrderedDict[int, SheetPieces]" = OrderedDict()


def _pieces_of(image: png.Image) -> SheetPieces:
    """The pieces of one decoded sheet, read once per decode.

    Keyed by identity, and each entry holds its image, so an id cannot be
    reused by another picture while the entry lives.
    """
    key = id(image)
    if key not in _PIECES:
        _PIECES[key] = SheetPieces(image)
        while len(_PIECES) > MAX_CACHED_SHEETS:
            _PIECES.popitem(last=False)
    _PIECES.move_to_end(key)
    return _PIECES[key]


def _object_sheets(ctx: Context, tileset: RubyObject, wanted: "set[int]"
                   ) -> "tuple[dict[int, SheetPieces], dict[str, str]]":
    """The wanted B-E sheets of a tileset, and why any could not be read."""
    names = as_list(tileset.get("tileset_names"))
    sheets: dict[int, SheetPieces] = {}
    unread: dict[str, str] = {}
    for number in sorted(wanted):
        place = _FIRST_OBJECT_SHEET + number
        name = decoded(ctx, names[place]) if place < len(names) else ""
        letter = OBJECT_SHEETS[number]
        if not name:
            unread[letter] = "the tileset names no file for this sheet"
            continue
        try:
            sheets[number] = _pieces_of(_load_graphic(ctx, "tilesets", name))
        except ToolError as exc:
            unread[letter] = "%s: %s" % (name, exc)
    return sheets, unread


def _event_tiles(game_map: RubyObject) -> "dict[tuple[int, int], list[int]]":
    """Tile ids that events draw, by cell, from every page.

    A door or a lid is often half of an object whose other half is an event,
    and which page shows it is a question for play, so any page counts.
    """
    out: dict[tuple[int, int], list[int]] = {}
    events = game_map.get("events")
    if not isinstance(events, RubyHash):
        return out
    for _, event in events.sorted_items():
        if not isinstance(event, RubyObject):
            continue
        for page in as_list(event.get("pages")):
            graphic = page.get("graphic") if isinstance(page, RubyObject) \
                else None
            tile_id = graphic.get("tile_id") \
                if isinstance(graphic, RubyObject) else None
            if type(tile_id) is int and tile_id > 0:
                out.setdefault((event.get("x"), event.get("y")),
                               []).append(tile_id)
    return out


class CutReport(NamedTuple):
    """The cuts on a map, and the sheets that could not be judged."""

    cuts: "list[Cut]"
    not_read: "dict[str, str]"


def _map_cuts(ctx: Context, game_map: RubyObject,
              window: "tuple[int, int, int, int] | None" = None) -> CutReport:
    """Every cut-off piece on a VX Ace map, or in one ``(x, y, w, h)`` of it.

    Only tiles in the window are judged; what they stand beside is read from
    the whole map.
    """
    data = game_map.get("data")
    if not isinstance(data, Table):
        raise ToolError("this map's tile data is a %s rather than a Table"
                        % type(data).__name__)
    width, height = data.xsize, data.ysize
    left, top, wide, tall = window or (0, 0, width, height)
    plane = width * height
    layers = min(data.zsize, TILE_LAYER_COUNT)
    cells = []
    for z in range(layers):
        for y in range(top, top + tall):
            start = z * plane + y * width
            for x, tile_id in enumerate(
                    data.data[start + left:start + left + wide], left):
                if 0 < tile_id < len(OBJECT_SHEETS) * TILES_PER_SHEET:
                    cells.append((x, y, z, tile_id))
    if not cells:
        return CutReport([], {})
    from_events = _event_tiles(game_map)

    def drawn_at(x: int, y: int) -> "list[int] | None":
        if not on_map(x, y, width, height):
            return None
        return ([data.data[z * plane + y * width + x] for z in range(layers)]
                + from_events.get((x, y), []))

    _, tileset = _tileset_of(ctx, game_map, False)
    sheets, unread = _object_sheets(
        ctx, tileset, {cell[3] // TILES_PER_SHEET for cell in cells})
    return CutReport(find_cuts(cells, drawn_at, sheets), unread)


# How many cells one row of a cut report lists; `cells_total` is the whole.
MAX_CUT_CELLS = 60
# How many different faults one map's report lists, the most repeated first.
MAX_CUT_ROWS = 20
# How many of them a write's warning carries.
_WARNING_ROWS = 5


def _cut_rows(cuts: "list[Cut]", limit: int = MAX_CUT_ROWS
              ) -> "tuple[list[dict[str, Any]], bool]":
    """Cuts gathered by what is wrong, since one mistake is usually repeated.

    At most ``limit`` rows, and whether there were more.
    """
    grouped: dict[tuple, list[Cut]] = {}
    for cut in cuts:
        grouped.setdefault((cut.tile_id, cut.side, cut.needs), []).append(cut)
    rows = []
    for (tile_id, side, needs), found in sorted(
            grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        rows.append({
            "tile_id": tile_id, "cut_side": side,
            "needs_one_of": list(needs[:8]), "cells_total": len(found),
            "cells": [[c.x, c.y, c.z] for c in found[:MAX_CUT_CELLS]]})
    return rows[:limit], len(rows) > limit


def _cut_warning(ctx: Context, game_map: RubyObject,
                 window: "tuple[int, int, int, int]") -> dict[str, Any]:
    """What a write reply says about pieces cut in or beside what it wrote.

    Never an error: the write is good data whatever the picture looks like,
    and a tileset that cannot be read is not the write's fault. The window
    grows by one cell, because overwriting half of a tree leaves the cut on
    the half that stayed.
    """
    data = game_map.get("data")
    if ctx.project.engine != "vx_ace" or not isinstance(data, Table):
        return {}
    x, y, width, height = window
    left, top = max(x - 1, 0), max(y - 1, 0)
    right = min(x + width + 1, data.xsize)
    bottom = min(y + height + 1, data.ysize)
    try:
        cuts = _map_cuts(ctx, game_map,
                         (left, top, right - left, bottom - top)).cuts
    except ToolError:
        return {}
    if not cuts:
        return {}
    return {"cut_objects": _cut_rows(cuts, _WARNING_ROWS)[0],
            "cut_objects_warning": (
                "%d sides of placed tiles in or beside this area are cut "
                "off: each tile is one piece of a larger object and the "
                "piece it needs on that side is missing. Place whole objects "
                "with map_objects op=place, and look with map_render."
                % len(cuts))}
