# room_recon: room reconstruction (module A)

Turns a phone video of a room into hand-off files **in metres, z up, floor at z = 0**, plus a
quality report. Built on VGGT (`vggt/`: its model code, unmodified, without the training and demo code).

The web UI reaches it through the Module A service (`module_a/service`, see `module_a/README.md`).
On its own, from `module_a/pipeline` with Module A's environment:

```bash
python -m room_recon.pipeline --video room.mp4 --out output/myroom [--frames 60] [--phone-height 1.4]
```

## What you get

| File (in the run folder) | For | Content |
|---|---|---|
| `room_for_spatiallm.zip` | SpatialLM | `room_filled.ply`: surface points (`inferred` = 0) + flat patches over unseen floor/wall/furniture and small holes closed from their rim (1) + larger holes closed by a smooth surface, an approximation (2); `scale.json`, `quality.json`, `README.txt` |
| `room_for_3dgs.zip` | 3D Gaussian Splatting | `colmap/`: full-resolution frames + COLMAP text model (one PINHOLE camera per frame) |
| `room_all.zip` | everything | the above plus `room_fused.ply` (measured points only) |
| `room_dense.zip` | showing the room | `room_dense.ply`: the same completed surface sampled every ~1 cm (about 5x the points), measured points coloured from the sharpest photo, same `inferred` field (`dense.py`; its own zip so `room_all.zip` stays under 25 MB) |
| `quality.json` | you | see below |

Send the zips as they are: mail programs rename `.ply` to `.bin`, and Gmail takes 25 MB.

**Scale**: from an A4 sheet lying on the floor when one is filmed (about 1-2 %; film it for 2-3 s
at the start, `a4_scale.py`), else from the phone height (default 1.4 m; 5-6 % off on three TUM
sequences with ground truth).

**Quality report** (`quality.py`, no ground truth needed; each graded good / fair / poor):

| Metric | Meaning | Good | Poor |
|---|---|---|---|
| consistency | how far apart different frames put the same surface, share of distance | < 0.22 % | > 0.4 % |
| coverage | share of the room's surfaces seen | > 80 % | < 50 % |
| floor | spread of floor points | < 1.5 cm | > 2.5 cm |
| scale | A4 or phone height | A4 | — |

Consistency ranked three TUM sequences in the same order as their true camera error
(0.16 % / 1.9 cm, 0.21 % / 3.1 cm, 0.28 % / 5.6 cm); an office video that looked broken scored 0.46 %.
The limits come from these few runs; revisit them with more data.

## Pipeline

Main steps, in `pipeline.reconstruct` (each module also runs on its own, `python -m room_recon.<module> -h`):

| Step | Module | What it does |
|---|---|---|
| frames | `extract_frames` | sharp, non-redundant frames from the video |
| VGGT | `run_vggt` | cameras, depth per frame |
| floor | `align_floor` | finds the floor (RANSAC), z up, floor at 0 |
| clean | `clean_walls` | drops edge streaks, low-confidence, below-floor, floating, far-duplicate and seen-through points; turns walls onto x/y |
| fuse | `fuse`, `mesh_holes` | all frames' depth averaged in a 2 cm TSDF, one surface (marching cubes; gaps of a few cm in what the frames observed are bridged where points were measured), coloured from the nearest view; holes closed from their rim as densely and evenly as the surface: up to ~25 cm across, flat ones (floor, wall, desk top) up to ~1.2 m, unless a surface already lies over or under the opening (flagged `inferred`); their colour comes from the frames that filmed the spot when there are any, else from a shifted copy of the surface around the hole (so tiles and stripes run on), else mirrored from the rim |
| holes | `fill_holes` (analysis), `plane_fill`, `reshoot.guide` | finds unseen surfaces and the holes still open in the fused surface, patches floor and walls, plans a walk to film the rest. Patches stay inside the room's outline (reached from where the cameras stood without crossing a wall; the box between the walls is not the room when it is not a rectangle), each wall or floor patch must be framed by measured surface on its plane, and the floor runs on under tables and chairs and about 7 cm under a sofa's or bed's edge. `wall_fill` completes the walls along the room's outline (any shape, walls along x / y), from the floor up to one height (where the walls' measured tops mostly end): the foot of the wall behind a bed or cabinet, ragged tops, holes, and cells the shown wall only partly covers (its jagged edge); stretches of one wall a cell apart share one plane; only stretches of outline with wall measured above 1 m (bridging up to 1.2 m between them), never where a camera saw through (an open door stays open). `box_fill` closes the unseen faces of box-shaped furniture square to the walls (a sofa's or cabinet's back, the rest of a desk top): tops only when most of the top was seen, sides only when the sides were mostly seen solid (not a table on legs) and not against a wall, never where a camera saw through |
| smooth fill | `smooth_fill` | the holes still left in what is shown (on furniture, beside a partition) closed for display with Poisson surface reconstruction (FFT on a ~3 cm grid): only the parts inside a hole are kept (surface met in at least 6 of 8 directions within 1 m, beside the shown surface, not over it), coloured from the nearest shown points; last, gaps still seen through from above (beside a chair's foot) and enclosed by surface, up to 0.25 m², are closed flat at the height and colour of the lowest surface around them, and so is the floor under furniture whose side was not filmed (floor-layer gaps enclosed by floor, walls' and furniture's feet but for openings up to 10 cm, up to 3 m²); `holes/smooth_fill.ply` (yellow when marked), and as points in `room_filled.ply` with `inferred` = 2 |
| export | `a4_scale`, `export`, `dense`, `quality` | metres, COLMAP model, the dense cloud for showing the room, zips, quality report |

`pipeline.finish` (fuse onwards) also runs after the two optional steps below.

Optional, on a run folder made by the command line:
- **自動補洞** (`fill_holes.run`): adds frames of the same video that see holes from a new
  direction, rebuilds, keeps the result if clearly better.
- **補拍** (`reshoot.merge`, `refine`): a re-filmed clip or photos (any time, any order). Its frames
  are located with one VGGT pass against the run's frames, those that do not fit the room are
  dropped, those that see the most holes are kept, snapped onto the existing surfaces, and only
  add points inside the run's holes (including holes of its fused surface where only scattered
  points were measured): nothing beyond them, so the room's edge does not grow and
  no new holes appear (`hole_limit.npz` in the re-film's folder; later hole counts only cover
  those holes). Accepted when it fills some of the original holes; the log says how many.
  Frames added by earlier re-films are kept as they are too, so re-films add up.
  Re-filmed points lying over an existing surface (within 15 cm in front of or behind it) are
  dropped as copies: VGGT places a clip filmed at another time a few cm off, and those copies
  stacked a second floor or wall; points beside the surface, in the hole, are kept.
  The run's own frames are never changed (rebuilding jointly laid shifted second copies of
  desks over the original ones).

Tools: `eval_tum` (accuracy against TUM RGB-D ground truth; needs the extracted sequence),
`viz` (3D view files), `geometry` (shared maths).

## Coordinate frame

- z up, floor at z = 0, right-handed; origin on the floor below the first camera, first camera facing +y.
- Files inside the run folder are in VGGT's units; `export/` and the zips are in metres.
- `.glb` view files are y up, as glTF requires: (x, y, z) → (x, z, −y).

## Recording tips

Landscape, walk slowly, keep the floor in view, avoid fast turns; for metres, put an A4 sheet on
the floor and film it first. White walls, glass and reflective screens reconstruct worst.

## Tests

```bash
for t in room_recon/tests/test_*.py; do python -m room_recon.tests.$(basename $t .py); done
```

| Test | Checks |
|---|---|
| `test_extract_frames` | blur, pauses, coverage on a synthetic video |
| `test_align_floor` | floor found under a bed larger than the visible floor |
| `test_clean_walls` | wall direction, floaters, edge streaks |
| `test_holes_scene` | ray-traced room: sofa, table, chair holes; floor/wall patches on their planes, none deep under the sofa, floor- and wall-coloured |
| `test_fill_holes` | pose interpolation, frame choice |
| `test_reshoot` | reshoot spots and direction words |
| `test_refine` | re-filmed frames snapped back, misplaced ones dropped; they add points in a hole, none beyond |
| `test_fuse` | fused surface on the true one, a mid-air blob voted away |
| `test_wall_fill` | ray-traced room with a bed against a wall and an open door: the wall's foot behind the bed is closed, squares lie on wall planes, the door stays open, walls go up to one height |
| `test_smooth_fill` | a 40 cm hole in a floor is closed on its plane; nothing added over the floor or wall, or past the wall's open top; its points go into `room_filled.ply` flagged 2, once |
| `test_box_fill` | the sofa's unseen back is closed on its plane; the table on legs is not boxed in; nothing where a camera saw through |
| `test_mesh_holes` | a small hole is closed flat with matching winding; a large one only if flat; a separate piece is not capped; rims through a shared corner are traced; a striped floor's stripes run on into the hole, evenly spaced |
| `test_a4_scale` | A4 on the floor gives the scale; a white square does not |
| `test_export` | COLMAP model reprojects exactly, in metres |
| `test_quality` | a perfect room scores good; misplaced frames score worse |
