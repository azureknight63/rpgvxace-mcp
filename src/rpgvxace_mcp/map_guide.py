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

## 4. Make it uneven

Real ground is irregular, cluttered and lopsided. A map planned as rectangles
round a middle axis looks assembled however good its tiles are, so plan the
unevenness first instead of adding a few stones at the end.

* No axis. Put the main feature off the centre, let the way in and the way
  out sit on different columns, and make the two sides differ in size, in
  what stands there and in how full they are. Never write one half and
  mirror it, and never pair things left and right of a path.
* No ruled edges. The border of a path, wood, shore or cliff steps by a cell
  or two every one to four cells, with steps of unequal length, and turns
  back on itself now and then. Six straight cells in a row is already long.
* Paths wander, narrow and widen, and wear out: let one break off into bare
  patches and pick up again. Leave stray patches of one to six cells of the
  other ground beside it and out in the grass.
* Water bulges, pinches and has an odd islet or an overgrown corner. A cliff
  climbs in short flights of different lengths. Cave rooms are lumps, not
  boxes with a corridor between their middles.
* Clutter, and plenty of it: in a wood about half of all cells hold
  something, in a meadow one in six. Use ten or more kinds of small things
  (stumps, logs, stones, tufts, flowers, mushrooms), few of each in sight.
* Uneven density: thick in the corners and against edges, thinning towards
  the way, with a bare spot or two. Gaps between neighbours all differ. The
  same thing three times at the same distance is a row.
* Clutter has a reason: stumps and logs near trees, stones under cliffs and
  in the shallows, lilies in still corners, tools and barrels by the door
  that uses them.
* Houses differ in size and stand on different rows, at different distances
  from the way, with yards that are full on one side and empty on the other.
* Built places are straight by right. Break them with use instead: a chair
  pulled out, a rug off the middle, a crate left in the way, a missing plank.

Drawing by script tempts to rectangles and loops. Write terrain out row by
row, or walk its edge with random steps, then look at the picture and change
by hand whatever still lines up. A pure random scatter is even all over,
which is the other way to look artificial.

## 5. Avoid the look of a grid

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

## 6. Check the finished map

1. `map_objects op=check map_id=..` lists every tile whose object is cut off,
   the side, and the piece it needs. `map_critique scopes=["cut_objects"]`
   does it for the whole project. Writes with `map_tiles` and `map_stamp`
   warn about the area they touched.
2. The same reply has `layout`: `straight_edges_share` is how much of the
   ground's edges runs six cells or more without a step, `mirrored_share` how
   much of the map finds the same thing opposite. Outdoors and in caves keep
   the first under 0.3 and the second under 0.6, and start with the edges it
   lists. `map_critique scopes=["layout"]` lists every map that is ruled.
3. `map_render` at tile_size 32, in windows small enough to come back as a
   picture, until you have looked at every part of the map. Look for straight
   edges through trees and rocks, tops without bottoms, floating doors,
   repeated blocks, and things that make no sense where they stand.
4. Fix, and repeat all of it until nothing shows anything you cannot explain.

The check reads outlines and colours. It does not see a misplaced door, a
square crate that belongs to a stack, very thin branches, or a dull layout,
so a clean check never replaces looking.
"""
