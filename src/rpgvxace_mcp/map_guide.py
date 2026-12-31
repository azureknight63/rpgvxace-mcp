"""How to build a map that looks made rather than assembled, as one text.

The rules a map has to meet that its data cannot state: an id with the rest
of its tree missing is a valid map. `map_objects op=guide` returns this text,
the server offers it as a resource, and `skills/map-building/SKILL.md`
carries it for a client that loads skills; a test holds the copies equal.
"""

from __future__ import annotations


MAP_GUIDE = """\
# Building a map

A tile id says nothing about what the tile shows. Most mistakes on a map come
from placing ids without having looked at the sheet they are cut from, so
look first, place whole objects, and look again.

## 1. Look at the tileset before using it

* `map_objects op=sheet map_id=.. sheet=B` returns a picture of the sheet with
  the id on every tile and a frame round every object of more than one tile,
  and lists those objects. Do this for each of B, C, D and E you will use.
* Write down the ids you mean to use and what each one shows. Never guess an
  id from its number, from another tileset, or from a sheet that looks alike.
* The frames are read from the pixels and can be wrong where the art is very
  thin or busy, or where square pieces touch. The picture decides.

## 2. Place whole objects

* A tree, tall bush, statue, tent, bed or lamp post is several tiles. Place
  it with `map_objects op=place tile_id=.. at=[[x, y], ...]`: any one of its
  ids brings all the others. If the frame is wrong, name the rectangle
  yourself with `columns` and `rows`, starting from its top-left tile.
* Never fill, scatter or pick at random from a list of ids unless every id in
  that list is an object of one tile. Scatter objects, not tiles.
* Do not take one figure out of a larger picture: a statue that shares its
  tiles with a wall or a fountain will show a slice of it. Pick another.
* Tall stacks (hedges, columns, waterfalls) need a top, any number of middles
  and a bottom. A middle or a top alone ends in a straight cut.
* `place` refuses a cell that already holds a tile on that layer. Move the
  object instead of overwriting: what is under it is part of something else.
* Runs need their ends too: a pier, a fence, a bridge or a ship's side stops
  with its end piece or against something, not in the middle of a plank.
* An object may run off the edge of the map, and nowhere else.

## 3. Put things where they belong

* A door stands on the ground: on the lowest row of the wall, with a floor
  cell the player can walk on directly below. Windows and signs go higher.
* Stairs and ladders join two heights and reach both. They are not
  decoration.
* A wall has a top and a face, and a roof rests on a wall. Paint terrain,
  walls, water and paths with `map_paint`, which joins their edges.
* Furniture stands against a wall or round something. Wall hangings go on a
  wall face, never on the floor.
* Leave every path at least as wide as the party needs, and check it with the
  `passability` overlay of `map_render`.

## 4. Avoid the look of a grid

* A large picture repeated side by side shows its edges as blocks, unless it
  was drawn to repeat. For water, waves, hedges and cliffs use an autotile or
  pieces that join, and end each run with an end piece.
* Group plants: a few large, some small beside them, then open ground. Not
  one per cell, not in rows, not evenly spread, not a random mix.
* Vary neighbours: two of the same tree side by side read as a copy. Offset
  them by a row and mix in another kind.
* Shores and forest edges run in long uneven curves. A border that steps one
  cell in, one cell out looks jagged; so does a perfectly straight one.
* Keep one style and one season per map.

A wood is not a park: whole trees standing apart, each in its own clearing,
still look wrong. In a wood the crowns overlap and the ground hardly shows.
A cell shows one picture per layer, so there are two ways to get there:

* Two rows deep: `place` the rear trees with `z=1` and the front ones with
  `z=2`, the front ones a row or two lower and shifted sideways.
* Deeper: compose the wood as one picture outside the game (whole trees,
  back row first, on the 32-pixel grid), cut it into tiles, keep each
  different tile once on a spare B-E sheet, and lay them out with
  `map_tiles`. Give the tiles their passage flags: trunks block, crowns are
  drawn above the player. Such a sheet holds slices of many trees, so the
  check below may report its edges; judge that map by eye.

## 5. Check the finished map

1. `map_objects op=check map_id=..` lists every tile whose object is cut off,
   the side, and the piece it needs. `map_critique scopes=["cut_objects"]`
   does it for the whole project. Writes with `map_tiles` and `map_stamp`
   warn about the area they touched.
2. `map_render` at tile_size 32, in windows small enough to come back as a
   picture, until you have looked at every part of the map. Look for straight
   edges through trees and rocks, tops without bottoms, floating doors,
   repeated blocks, and things that make no sense where they stand.
3. Fix, and repeat both until neither shows anything you cannot explain.

The check reads outlines and colours. It does not see a misplaced door, a
square crate that belongs to a stack, very thin branches, or a dull layout,
so a clean check never replaces looking.
"""
