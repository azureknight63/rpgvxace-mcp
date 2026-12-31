# Whole objects (`map_objects`)

A tree on a B-E sheet is four, nine or sixteen tiles. The project stores tile
ids only, so a map holding the top of a tree and not its trunk is valid data,
passes `validate`, and looks broken. This tool reads which tiles belong
together from the sheet's picture.

Code: `render/objects.py` (the reading, pure pixels and ids),
`tools/map_graphics.py` (sheets, the check of a map, the warning a write
carries), `tools/map_objects_tools.py` (the tool), `map_guide.py` (the rules).
Tests: `tests/test_map_objects.py`.

| op | reads | does |
| --- | --- | --- |
| `guide` | | the rules for building a map, also a resource and `skills/map-building` |
| `sheet` | `map_id` or `tileset_id`, `sheet` | a picture of a sheet with ids and framed objects, and the objects as rows of ids |
| `place` | `map_id`, `tile_id`, `at`, `columns`, `rows`, `z`, `overwrite`, `dry_run` | whole copies of the object any one tile belongs to |
| `check` | `map_id` | the tiles whose object is cut off, the side, and the pieces that would carry it on; and `layout`, how ruled and how mirrored the map is |

`map_critique` has the check for every map (`cut_objects`), and a `map_tiles`,
`map_stamp` or `map_objects` write that leaves a cut in or beside the area it
touched carries `cut_objects` and `cut_objects_warning`. The write still lands.

## How two tiles are judged to be one object

Their facing borders are compared: how many opaque pixels line up, the colour
step across the border against the texture just inside it, and the overall
colour of the first four pixels on each side. The last is what joins leaves,
which differ pixel by pixel and not on the whole. Groups whose rectangles
overlap are merged.

- A side **with a partner beside it on the sheet** is cut when neither the
  partner nor anything that matches as well is next to it on the map.
- A side **with no partner** that some other tile of the sheet matches almost
  exactly (the middle of a hedge, drawn away from its ends) is cut when
  nothing next to it carries it on. A tile that matches only itself is a
  repeating pattern and may stop anywhere.
- A side to the left or right that joins by fewer than eight pixels is never
  cut: the beam of a pier's post reaches the next post in a long run and ends
  in a short one.
- The edge of the map cuts nothing. Tile graphics of events, on any page,
  count as part of the map.

## Ruled and mirrored maps

`analysis/regularity.py` gives a map two figures, returned as `layout` by
`check` and, for every map past a threshold, by the opt-in `map_critique`
scope `layout`.

- `straight_edges_share`: of all borders between one ground and another, the
  part in stretches of six cells or more without a step. Worth a look from 0.3.
- `mirrored_share`: the map is folded on every line near its middle; the best
  share of cells that find the same ground opposite, and an object against an
  object. Bare cells of the commonest ground are left out. Worth a look
  from 0.7, and null when too little stands on the map.

Rooms, piers and temples pass both thresholds by right. The figures say
nothing about clutter or how evenly it is spread; the guide does.

## What it does not see

- Square tiles that fill their cell (crates, planks, shelves in a row) have no
  outline to compare, so two solid ones are never called one object.
- Very thin or busy art (bare branches under snow) may split into parts; name
  the rectangle with `columns` and `rows` when placing it.
- Two stock pieces that merely look alike at their borders can be called one
  object. That is why every reply is a prompt to look.
- A5 and the autotile sheets, and character graphics of events.
- Anything about where an object stands: floating doors, stairs to nowhere,
  trees in a grid. The guide has rules for those; `map_render` shows them.
- VX and XP: how their ids map to sheets is not verified here, so every op but
  `guide` refuses.
