"""Whole objects: reading them off a sheet, placing them, finding cut ones."""

import sys
import unittest
from pathlib import Path
from unittest import mock


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

from tool_case import ToolTest  # noqa: E402

from rpgvxace_mcp.analysis import (  # noqa: E402
    LONG_EDGE,
    MIRRORED_SHARE,
    STRAIGHT_SHARE,
    map_regularity,
    regular_maps,
)
from rpgvxace_mcp.analysis.regularity import _folds  # noqa: E402
from rpgvxace_mcp.docs import RESOURCES, server_instructions  # noqa: E402
from rpgvxace_mcp.map_guide import MAP_GUIDE  # noqa: E402
from rpgvxace_mcp.render import png  # noqa: E402
from rpgvxace_mcp.render.objects import (  # noqa: E402
    SheetPieces,
    cell_of,
    find_cuts,
    index_at,
)
from rpgvxace_mcp.rubytypes import Table  # noqa: E402
from rpgvxace_mcp.tools import (  # noqa: E402
    map_critique_tools,
    map_graphics,
)
from rpgvxace_mcp.tools.registry import (  # noqa: E402
    ImageReply,
    ToolError,
)

# The painted sheet, in tile ids of B. A 2 x 2 tree, a tall bush of a top, a
# bottom and (elsewhere) a middle, two solid crates side by side, and a stone
# that is one tile.
TREE = [[16, 17], [24, 25]]
BUSH_TOP, BUSH_BOTTOM, BUSH_MIDDLE = 20, 28, 40
CRATE, CRATE_BESIDE = 50, 51
STONE = 60
# A tile holding only a faint shadow, right of a solid one.
SHADOW = 71
# Two posts of a pier, joined by a beam six pixels high.
POST = 32
# The same, with a beam that is ten pixels high on the left side only.
TALL_POST = 34


def _leaf(x, y):
    """A leafy green, rough from pixel to pixel but even on the whole."""
    return (30 + (x * 7 + y * 13) % 17, 110 + (x * 5 + y * 11) % 23, 40, 255)


def paint_sheet():
    """The sheet as an Image: one function so every test reads one picture."""
    data = bytearray(512 * 512 * 4)

    def put(x, y, colour):
        at = (y * 512 + x) * 4
        data[at:at + 4] = bytes(colour)

    # The tree: a disc across four tiles, with a faint shadow under it.
    left, top = 0, 2 * 32
    for y in range(64):
        for x in range(64):
            if (x - 31.5) ** 2 + (y - 31.5) ** 2 < 30 ** 2:
                put(left + x, top + y, _leaf(x, y))
            elif y > 50:
                put(left + x, top + y, (0, 0, 0, 90))
    # The bush: 24 pixels wide where its pieces meet.
    column, row = cell_of(BUSH_TOP)
    for y in range(64):
        half = min(12, y // 2) if y < 32 else (12 if y < 56 else 0)
        for x in range(16 - half, 16 + half):
            put(column * 32 + x, row * 32 + y, _leaf(x, y))
    column, row = cell_of(BUSH_MIDDLE)
    for y in range(32):
        for x in range(4, 28):
            put(column * 32 + x, row * 32 + y, _leaf(x, y + 32))
    for crate in (CRATE, CRATE_BESIDE):
        column, row = cell_of(crate)
        for y in range(32):
            for x in range(32):
                rim = x in (0, 31) or y in (0, 31)
                put(column * 32 + x, row * 32 + y,
                    (60, 40, 20, 255) if rim else (160, 120, 60, 255))
    column, row = cell_of(STONE)
    for y in range(8, 24):
        for x in range(8, 24):
            put(column * 32 + x, row * 32 + y, (120, 120, 120, 255))
    for tile, colour in ((SHADOW - 1, (90, 90, 90, 255)),
                         (SHADOW, (0, 0, 0, 90))):
        column, row = cell_of(tile)
        for y in range(10, 20):
            for x in range(10, 20):
                put(column * 32 + x, row * 32 + y, colour)
    for post, beam in ((POST, 6), (POST + 1, 6), (TALL_POST, 10),
                       (TALL_POST + 1, 6)):
        column, row = cell_of(post)
        for y in range(28):
            for x in range(32):
                if y < beam or 12 <= x < 20:
                    put(column * 32 + x, row * 32 + y, (110, 70, 40, 255))
    return png.Image(512, 512, data)


SHEET = paint_sheet()


class RefusalMixin:
    """`refused`: a call that must raise, and what it must say."""

    def refused(self, tool, pattern, **arguments):
        with self.assertRaisesRegex(ToolError, pattern):
            self.call(tool, **arguments)


class TestReadingASheet(unittest.TestCase):
    def setUp(self):
        self.pieces = SheetPieces(SHEET)

    def test_a_tile_index_and_its_cell_are_each_others_reverse(self):
        for index in range(256):
            self.assertEqual(index_at(*cell_of(index)), index)
        self.assertIsNone(index_at(16, 0))
        self.assertIsNone(index_at(0, -1))

    def test_a_disc_over_four_tiles_is_one_object(self):
        for tile in (16, 17, 24, 25):
            self.assertEqual([list(r) for r in self.pieces.object_of(tile).rows],
                             TREE)

    def test_two_pieces_drawn_one_over_the_other_are_one_object(self):
        self.assertEqual(self.pieces.object_of(BUSH_TOP).rows,
                         ((BUSH_TOP,), (BUSH_BOTTOM,)))

    def test_solid_squares_side_by_side_are_not_one_object(self):
        self.assertIsNone(self.pieces.partner(CRATE, "right"))
        self.assertEqual(self.pieces.object_of(CRATE).rows, ((CRATE,),))

    def test_a_small_thing_inside_its_tile_stands_alone(self):
        self.assertEqual(self.pieces.object_of(STONE).rows, ((STONE,),))

    def test_a_middle_piece_drawn_elsewhere_knows_its_ends(self):
        self.assertIn(BUSH_TOP, self.pieces.enders(BUSH_MIDDLE, "above"))
        self.assertIn(BUSH_BOTTOM, self.pieces.enders(BUSH_MIDDLE, "below"))
        self.assertEqual(self.pieces.enders(BUSH_MIDDLE, "left"), ())

    def test_a_sheet_smaller_than_its_grid_is_read_without_a_crash(self):
        small = SheetPieces(png.Image(64, 64, bytearray(64 * 64 * 4)))
        self.assertEqual(small.objects(), [])
        self.assertTrue(small.empty(255))


class TestFindingCuts(unittest.TestCase):
    pieces = SheetPieces(SHEET)

    def cuts(self, rows):
        height, width = len(rows), len(rows[0])
        return [(c.x, c.y, c.side, c.needs) for c in find_cuts(
            [(x, y, 2, t) for y, row in enumerate(rows)
             for x, t in enumerate(row)],
            lambda x, y: [rows[y][x]] if 0 <= x < width and 0 <= y < height
            else None, {0: self.pieces})]

    def framed(self, rows):
        """The rows with an empty cell all round, so no side is the map's."""
        width = len(rows[0]) + 2
        return ([[0] * width] + [[0] + list(r) + [0] for r in rows]
                + [[0] * width])

    def test_whole_objects_have_no_cuts(self):
        self.assertEqual(self.cuts(self.framed(TREE)), [])
        self.assertEqual(
            self.cuts(self.framed([[BUSH_TOP], [BUSH_BOTTOM]])), [])
        self.assertEqual(self.cuts(self.framed([[CRATE, 0, STONE]])), [])

    def test_a_beam_may_end_beside_the_post_that_joins_it(self):
        self.assertEqual(self.pieces.partner(POST, "right"), POST + 1)
        self.assertEqual(self.cuts(self.framed([[POST], [POST + 1]])), [])

    def test_only_the_pixels_that_meet_count_as_contact(self):
        # The left post's side is ten pixels tall, and six of them touch.
        self.assertEqual(self.pieces.partner(TALL_POST, "right"),
                         TALL_POST + 1)
        self.assertGreater(self.pieces.edge(TALL_POST, "right").opaque, 8)
        self.assertEqual(self.cuts(self.framed([[TALL_POST]])), [])

    def test_a_top_without_its_bottom_is_cut_below(self):
        self.assertEqual(self.cuts(self.framed([[BUSH_TOP]])),
                         [(1, 1, "below", (BUSH_BOTTOM,))])

    def test_a_bottom_without_its_top_is_cut_above(self):
        self.assertEqual(self.cuts(self.framed([[BUSH_BOTTOM]])),
                         [(1, 1, "above", (BUSH_TOP,))])

    def test_half_a_tree_is_cut_down_its_middle(self):
        found = self.cuts(self.framed([[16], [24]]))
        self.assertEqual({(x, y, side) for x, y, side, _ in found},
                         {(1, 1, "right"), (1, 2, "right")})

    def test_a_stack_may_have_any_number_of_middles(self):
        self.assertEqual(self.cuts(self.framed(
            [[BUSH_TOP], [BUSH_MIDDLE], [BUSH_MIDDLE], [BUSH_BOTTOM]])), [])

    def test_a_middle_alone_is_cut_at_both_ends(self):
        found = self.cuts(self.framed([[BUSH_MIDDLE]]))
        self.assertEqual({side for _, _, side, _ in found},
                         {"above", "below"})

    def test_the_map_edge_cuts_nothing(self):
        self.assertEqual(self.cuts([[BUSH_BOTTOM]]), [])

    def test_a_tile_of_a_sheet_that_was_not_read_is_not_judged(self):
        self.assertEqual(list(find_cuts([(0, 0, 2, 256 + BUSH_TOP)],
                                        lambda x, y: [0], {})), [])


class MapObjectsTest(RefusalMixin, ToolTest):
    def setUp(self):
        super().setUp()
        folder = self.tmp / "project" / "Graphics" / "Tilesets"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "World_B.png").write_bytes(_encoded())
        map_graphics._SHEETS.clear()
        self.call("map_tiles", op="fill", map_id=1, z=2, tile_id=0)
        self.call("map_tiles", op="fill", map_id=1, z=1, tile_id=0)

    def tiles(self, x, y, width, height, z=2):
        return self.call("map_tiles", map_id=1, x=x, y=y, width=width,
                         height=height, z=z)["rows"]


_PNG = {}


def _encoded():
    """The sheet as an RGBA PNG, written by hand: the encoder writes RGB."""
    if "sheet" not in _PNG:
        import struct
        import zlib

        def chunk(kind, body):
            return (struct.pack(">I", len(body)) + kind + body
                    + struct.pack(">I", zlib.crc32(kind + body)))
        raw = b"".join(b"\0" + bytes(SHEET.data[y * 2048:(y + 1) * 2048])
                       for y in range(512))
        _PNG["sheet"] = (
            png.SIGNATURE
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 512, 512, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return _PNG["sheet"]


class TestShowingASheet(MapObjectsTest):
    def test_the_sheet_comes_back_as_a_picture_with_its_objects(self):
        reply = self.call("map_objects", op="sheet", map_id=1)
        self.assertIsInstance(reply, ImageReply)
        body = reply.body
        self.assertEqual((body["image"]["width"], body["image"]["height"]),
                         (1024, 1024))
        self.assertEqual(Path(body["image"]["path"]).read_bytes(), reply.png)
        self.assertIn({"tiles": TREE}, body["objects"])
        by_id = self.call("map_objects", op="sheet",
                          tileset_id=body["tileset"]["id"])
        self.assertEqual(by_id.body["objects"], body["objects"])

    def test_a_sheet_the_tileset_does_not_have_is_refused(self):
        self.refused("map_objects", "names no file", op="sheet", map_id=1,
                     sheet="E")

    def test_exactly_one_of_map_and_tileset(self):
        self.refused("map_objects", "not both", op="sheet")
        self.refused("map_objects", "not both", op="sheet", map_id=1,
                     tileset_id=1)


class TestPlacing(MapObjectsTest):
    def test_any_tile_of_an_object_places_all_of_it(self):
        reply = self.call("map_objects", op="place", map_id=1, tile_id=25,
                          at=[[3, 4], [8, 4]])
        self.assertEqual(self.tiles(3, 4, 2, 2), TREE)
        self.assertEqual(self.tiles(8, 4, 2, 2), TREE)
        self.assertEqual(reply["cells_written"], 8)
        self.assertNotIn("cut_objects_warning", reply)

    def test_an_occupied_cell_is_refused_and_nothing_is_written(self):
        self.call("map_objects", op="place", map_id=1, tile_id=16,
                  at=[[3, 4]])
        self.refused("map_objects", r"\(4, 5\)", op="place", map_id=1,
                     tile_id=16, at=[[10, 4], [4, 5]])
        self.assertEqual(self.tiles(10, 4, 2, 2), [[0, 0], [0, 0]])

    def test_overwriting_half_a_tree_warns_about_the_half_that_stayed(self):
        self.call("map_objects", op="place", map_id=1, tile_id=16,
                  at=[[3, 4]])
        reply = self.call("map_objects", op="place", map_id=1, tile_id=STONE,
                          at=[[4, 5]], overwrite=True)
        self.assertIn("cut_objects_warning", reply)

    def test_two_copies_may_overlap_on_two_layers(self):
        self.call("map_objects", op="place", map_id=1, tile_id=16, z=1,
                  at=[[3, 4]])
        self.call("map_objects", op="place", map_id=1, tile_id=16,
                  at=[[4, 5]])
        self.assertEqual(self.tiles(3, 4, 2, 2, z=1), TREE)
        self.assertEqual(self.tiles(4, 5, 2, 2), TREE)

    def test_an_object_may_run_off_the_map_but_not_miss_it(self):
        reply = self.call("map_objects", op="place", map_id=1, tile_id=16,
                          at=[[-1, 4]])
        self.assertEqual(self.tiles(0, 4, 1, 2), [[17], [25]])
        self.assertIn("2 tiles fell outside", reply["cells_note"])
        self.assertNotIn("cut_objects_warning", reply)
        self.refused("map_objects", "whole object outside", op="place",
                     map_id=1, tile_id=16, at=[[-2, 4]])

    def test_a_rectangle_can_be_named_when_the_frame_is_wrong(self):
        reply = self.call("map_objects", op="place", map_id=1, tile_id=CRATE,
                          columns=2, at=[[3, 4]])
        self.assertEqual(reply["object"], [[CRATE, CRATE_BESIDE]])
        self.refused("map_objects", "run off the sheet", op="place",
                     map_id=1, tile_id=255, columns=2, at=[[3, 4]])

    def test_a_tile_of_only_shadow_is_placed_with_its_object(self):
        pieces = map_graphics._pieces_of(map_graphics._load_graphic(
            self.ctx, "tilesets", "World_B"))
        self.assertTrue(pieces.blank(SHADOW))
        self.assertFalse(pieces.empty(SHADOW))
        reply = self.call("map_objects", op="place", map_id=1,
                          tile_id=SHADOW - 1, columns=2, at=[[3, 4]])
        self.assertEqual(reply["object"], [[SHADOW - 1, SHADOW]])

    def test_an_empty_tile_places_nothing(self):
        self.refused("map_objects", "empty on its sheet", op="place",
                     map_id=1, tile_id=200, at=[[3, 4]])

    def test_positions_are_checked(self):
        for at in ([], [[1]], [[1, 2, 3]], [["a", 1]]):
            with self.subTest(at=at):
                self.refused("map_objects", "", op="place", map_id=1,
                             tile_id=16, at=at)

    def test_a_dry_run_writes_nothing(self):
        reply = self.call("map_objects", op="place", map_id=1, tile_id=16,
                          at=[[3, 4]], dry_run=True)
        self.assertEqual(next(iter(reply)), "dry_run")
        self.assertIn("would_change", reply)
        self.assertNotIn("changed", reply)
        self.assertEqual(self.tiles(3, 4, 2, 2), [[0, 0], [0, 0]])


class TestChecking(MapObjectsTest):
    def test_the_check_names_the_tile_the_side_and_the_missing_piece(self):
        self.call("map_tiles", op="fill", map_id=1, x=3, y=4, width=3,
                  height=1, z=2, tile_id=BUSH_TOP)
        reply = self.call("map_objects", op="check", map_id=1)
        self.assertEqual(reply["cut_tiles"], 3)
        self.assertEqual(reply["cut_objects"], [
            {"tile_id": BUSH_TOP, "cut_side": "below",
             "needs_one_of": [BUSH_BOTTOM], "cells_total": 3,
             "cells": [[3, 4, 2], [4, 4, 2], [5, 4, 2]]}])

    def test_a_clean_map_says_what_was_not_judged(self):
        reply = self.call("map_objects", op="check", map_id=1)
        self.assertEqual(reply["cut_objects"], [])
        self.assertIn("map_render", reply["cut_objects_note"])

    def test_the_other_half_may_be_an_event(self):
        self.call("map_tiles", op="fill", map_id=1, x=3, y=4, width=1,
                  height=1, z=2, tile_id=BUSH_TOP)
        self.call("event_edit", map_id=1, ops=[
            {"op": "create", "x": 3, "y": 5, "name": "Trunk",
             "patch": {"graphic": {"tile_id": BUSH_BOTTOM}}}])
        reply = self.call("map_objects", op="check", map_id=1)
        self.assertEqual(reply["cut_sides"], 0)

    def test_a_sheet_that_cannot_be_read_is_named(self):
        (self.tmp / "project" / "Graphics" / "Tilesets"
         / "World_B.png").write_bytes(b"not a picture")
        map_graphics._SHEETS.clear()
        self.call("map_tiles", op="fill", map_id=1, x=3, y=4, width=1,
                  height=1, z=2, tile_id=BUSH_TOP)
        reply = self.call("map_objects", op="check", map_id=1)
        self.assertIn("B", reply["sheets_not_read"])

    def cut_one(self):
        """One write that leaves a cut, whatever else is wrong."""
        return self.call("map_tiles", op="fill", map_id=1, x=3, y=4,
                         width=1, height=1, z=2, tile_id=BUSH_TOP)

    def test_a_write_lands_when_the_tilesets_cannot_be_read(self):
        (self.ctx.project.data_dir / "Tilesets.rvdata2").write_bytes(b"\x00")
        self.ctx.project.forget_cached()
        reply = self.cut_one()
        self.assertNotIn("cut_objects", reply)
        self.assertEqual(self.tiles(3, 4, 1, 1), [[BUSH_TOP]])
        scope = self.call("map_critique", scopes=["cut_objects"])
        self.assertIn("map 1", scope["cut_objects"]["maps_not_read"])

    def test_a_write_lands_beside_an_event_without_a_place(self):
        self.call("event_edit", map_id=1, ops=[
            {"op": "create", "x": 3, "y": 5, "name": "Trunk",
             "patch": {"graphic": {"tile_id": BUSH_BOTTOM}}}])
        events = self.ctx.project.load_map(1).get("events")
        for _, event in events.sorted_items():
            event.set("x", [3])
        self.assertIn("cut_objects_warning", self.cut_one())

    def test_the_other_half_may_be_on_another_sheet(self):
        # The tileset's C is given B's picture, so C's bush bottom carries
        # on B's bush top as well as B's own does.
        tileset = self.ctx.project.load_file("Tilesets.rvdata2")[1]
        tileset.get("tileset_names")[6] = tileset.get("tileset_names")[5]
        self.call("event_edit", map_id=1, ops=[
            {"op": "create", "x": 3, "y": 5, "name": "Trunk",
             "patch": {"graphic": {"tile_id": 256 + BUSH_BOTTOM}}}])
        self.assertNotIn("cut_objects_warning", self.cut_one())

    def test_a_row_that_leaves_cells_out_says_so(self):
        self.call("map_tiles", op="fill", map_id=1, x=3, y=4, width=4,
                  height=1, z=2, tile_id=BUSH_TOP)
        with mock.patch.object(map_graphics._cut_rows, "__defaults__",
                               (map_graphics.MAX_CUT_ROWS, 3)):
            row = self.call("map_objects", op="check",
                            map_id=1)["cut_objects"][0]
        self.assertEqual((row["cells_total"], len(row["cells"])), (4, 3))
        self.assertTrue(row["cells_truncated"])

    def test_the_work_of_one_check_is_bounded(self):
        self.call("map_tiles", op="fill", map_id=1, x=3, y=4, width=4,
                  height=1, z=2, tile_id=BUSH_TOP)
        with mock.patch.object(map_graphics, "MAX_CUTS", 1):
            reply = self.call("map_objects", op="check", map_id=1)
        self.assertEqual(reply["cut_sides"], 1)
        self.assertIn("stopped at 1", reply["cut_objects_stopped"])
        with mock.patch.object(map_graphics, "MAX_CUT_MAP_CELLS", 10):
            self.refused("map_objects", "above the 10 one check reads",
                         op="check", map_id=1)
        with mock.patch.object(map_graphics, "MAX_WARNING_CELLS", 2):
            self.assertIn("op=check", self.cut_one()["cut_objects_stopped"])
        with mock.patch.object(map_critique_tools, "MAX_CUT_PROJECT_CELLS",
                               10):
            scope = self.call("map_critique", scopes=["cut_objects"])
        self.assertIn("used up", scope["cut_objects"]["maps_not_read"]["map 1"])

    def test_a_warning_that_leaves_something_out_says_so(self):
        with mock.patch.object(map_graphics, "MAX_CUTS", 1):
            self.assertIn("cut_objects_stopped", self.cut_one())
        with mock.patch.object(map_graphics, "_WARNING_ROWS", 0):
            self.assertTrue(self.cut_one()["cut_objects_truncated"])
        with mock.patch.multiple(map_critique_tools, MAX_CUT_PROJECT_CELLS=10,
                                 MAX_CUT_MAPS=0):
            scope = self.call("map_critique", scopes=["cut_objects"])
        self.assertTrue(scope["cut_objects"]["maps_not_read_truncated"])

    def test_two_copies_far_apart_do_not_check_what_lies_between(self):
        self.call("map_tiles", op="fill", map_id=1, x=6, y=5, width=1,
                  height=1, z=2, tile_id=BUSH_TOP)
        reply = self.call("map_objects", op="place", map_id=1, tile_id=STONE,
                          at=[[0, 0], [12, 9]])
        self.assertNotIn("cut_objects_warning", reply)

    def test_a_tile_write_that_cuts_an_object_warns(self):
        reply = self.call("map_tiles", op="fill", map_id=1, x=3, y=4,
                          width=1, height=1, z=2, tile_id=BUSH_TOP)
        self.assertIn("cut_objects_warning", reply)
        reply = self.call("map_tiles", op="fill", map_id=1, x=3, y=5,
                          width=1, height=1, z=2, tile_id=BUSH_BOTTOM)
        self.assertNotIn("cut_objects_warning", reply)

    def test_the_project_wide_scope_lists_the_map(self):
        self.call("map_tiles", op="fill", map_id=1, x=3, y=4, width=1,
                  height=1, z=2, tile_id=BUSH_TOP)
        found = self.call("map_critique", scopes=["cut_objects"])["cut_objects"]
        self.assertEqual([m["map_id"] for m in found["maps"]], [1])
        self.assertEqual(found["maps"][0]["cut_tiles"], 1)


GRASS, PATH = 2048 + 16 * 48, 2048 + 17 * 48


def ground(*rows, objects=()):
    """A map drawn as text: `.` is grass and `#` is path."""
    table = Table(len(rows[0]), len(rows), 4)
    for y, row in enumerate(rows):
        for x, mark in enumerate(row):
            # The shape differs from cell to cell, as it does on a real map.
            table.set(x, y, 0, (PATH if mark == "#" else GRASS) + (x + y) % 5)
    for x, y in objects:
        table.set(x, y, 2, STONE)
    return table


class TestRuledAndMirroredMaps(ToolTest):
    RULED = ("............", "............", "############", "............")
    WINDING = ("........###.", "..###..##...", ".##.####....", "##....#.....")

    def test_a_band_across_the_map_is_all_straight_edges(self):
        found = map_regularity(ground(*self.RULED))
        self.assertEqual(found.straight_share, 1.0)
        self.assertEqual([tuple(e) for e in found.longest],
                         [(0, 1, "right", 12), (0, 2, "right", 12)])
        self.assertTrue(found.worth_a_look)

    def test_a_winding_path_has_no_straight_edge(self):
        found = map_regularity(ground(*self.WINDING))
        self.assertEqual(found.straight_share, 0.0)
        self.assertLess(found.mirrored, MIRRORED_SHARE)
        self.assertFalse(found.worth_a_look)

    def test_an_edge_one_cell_short_is_not_ruled(self):
        row = "#" * (LONG_EDGE - 1)
        found = map_regularity(ground(row + ".", "." * LONG_EDGE))
        self.assertEqual(found.longest, ())
        found = map_regularity(ground(row + "#", "." * LONG_EDGE))
        self.assertGreaterEqual(found.straight_share, STRAIGHT_SHARE)

    def test_a_left_side_turned_over_is_mirrored(self):
        half = ("#..#.", ".##..", "..#.#", "#.#..")
        found = map_regularity(ground(*(r + r[::-1] for r in half)))
        self.assertEqual(found.mirrored, 1.0)
        self.assertEqual(found.mirror_x, 4.5)

    def test_objects_count_in_the_fold(self):
        field = ("..........",) * 4
        left = [(0, 0), (1, 2), (2, 1), (3, 3), (2, 3)]
        both = left + [(9 - x, y) for x, y in left]
        self.assertEqual(
            map_regularity(ground(*field, objects=both)).mirrored, 1.0)
        self.assertLess(
            map_regularity(ground(*field, objects=left)).mirrored,
            MIRRORED_SHARE)

    def test_an_empty_field_is_not_called_symmetrical(self):
        found = map_regularity(ground(*("..........",) * 6))
        self.assertIsNone(found.mirrored)
        self.assertFalse(found.worth_a_look)

    def test_a_cell_is_folded_a_bounded_number_of_times(self):
        self.assertLessEqual(len(_folds(65535)), 25)
        self.assertIn(65534, _folds(65535))
        self.assertEqual(list(_folds(1)), [-1, 0, 1])
        self.assertIsNone(map_regularity(ground(".")).mirrored)

    def test_two_columns_of_posts_are_enough_to_fold(self):
        posts = [(x, y) for x in (0, 9) for y in range(10)]
        found = map_regularity(ground(*("." * 10,) * 10, objects=posts))
        self.assertEqual(found.mirrored, 1.0)

    def test_a_map_without_tiles_is_said_to_be_unmeasured(self):
        self.ctx.project.load_map(1).set("data", Table(0, 0, 0))
        self.assertIn("layout_stopped",
                      self.call("map_objects", op="check", map_id=1))
        self.assertIn(1, regular_maps(self.ctx.project)[1])

    def test_the_check_and_the_scope_name_a_ruled_map(self):
        clean = self.call("map_objects", op="check", map_id=1)
        self.assertIn("straight_edges_share", clean["layout"])
        table = self.ctx.project.load_map(1).get("data")
        for z in range(3):
            self.call("map_tiles", op="fill", map_id=1, x=0, y=0, z=z,
                      width=table.xsize, height=table.ysize, tile_id=0)
        self.call("map_tiles", op="fill", map_id=1, x=0, y=0, z=0,
                  width=table.xsize, height=2, tile_id=GRASS)
        reply = self.call("map_objects", op="check", map_id=1)
        self.assertEqual(reply["layout"]["straight_edges_share"], 1.0)
        self.assertIn("ruled or mirrored", reply["layout_note"])
        scope = self.call("map_critique", scopes=["layout"])["layout"]
        self.assertIn(1, [entry["map_id"] for entry in scope["maps"]])

    def test_the_walk_of_the_project_is_bounded(self):
        found, unmeasured = regular_maps(self.ctx.project, max_cells=0)
        self.assertEqual(found, {})
        self.assertIn(1, unmeasured)

    def test_a_default_critique_does_not_list_every_room(self):
        self.assertNotIn("layout", self.call("map_critique"))


class TestTheGuide(ToolTest):
    def test_every_copy_of_the_guide_is_the_same_text(self):
        skill = (HERE.parent / "skills" / "map-building" / "SKILL.md"
                 ).read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: map-building\n"))
        self.assertEqual(skill.split("---\n", 2)[2].strip(),
                         MAP_GUIDE.strip())
        self.assertEqual(self.call("map_objects", op="guide")["guide"],
                         MAP_GUIDE)
        resource = next(r for r in RESOURCES
                        if r["uri"] == "rpgvxace://guide/map-building")
        self.assertEqual(resource["builder"](self.ctx.project), MAP_GUIDE)

    def test_the_drawing_in_the_guide_keeps_the_guides_own_rules(self):
        lines = [line.strip() for line in MAP_GUIDE.splitlines()
                 if line.startswith("       ")
                 and set(line.strip()) <= set(".,#~")]
        self.assertEqual({len(line) for line in lines}, {24})
        found = map_regularity(ground(*lines))
        self.assertLess(found.straight_share, STRAIGHT_SHARE)
        self.assertLess(found.mirrored, 0.6)

    def test_the_server_points_at_the_guide(self):
        self.assertIn("map_objects op=guide",
                      server_instructions(self.ctx.project))


class TestOtherEngines(RefusalMixin, ToolTest):
    engine = "vx"

    def test_only_the_guide_works_off_vx_ace(self):
        self.assertIn("guide", self.call("map_objects", op="guide"))
        self.refused("map_objects", "VX Ace", op="check", map_id=1)


if __name__ == "__main__":
    unittest.main()
