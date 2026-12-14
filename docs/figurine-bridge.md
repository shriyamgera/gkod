# Figurine jobs through the bridge (design note)

The back end of a future "Figurine" mode: the site sends a picture to the [bridge](../bridge/README.md) on the owner's Mac, the bridge runs an image-to-3D engine there, and the site fetches the mesh. This note covers the bridge side; the website's Figurine screen (`app/src/figurine/`, mockup approved 12 Dec 2026) uses it.

## Endpoints

All four need the pairing code, like `/run` and `/stop`. `GET /health` stays open and gains two fields.

| Method and path | What it does | Answer |
|---|---|---|
| `POST /figurine` | Starts a job from a picture | 202 `{"job_id", "state": "running", "status_url", "result_url"}` |
| `GET /figurine/{job_id}` | The job's state and progress, polled by the page | 200 status (below) |
| `GET /figurine/{job_id}/result` | The mesh, once the job is done | 200 binary STL (`model/stl`) or GLB (`model/gltf-binary`) |
| `GET /figurine/{job_id}/result/{view}` | A parts job's `assembled` or `exploded` view, once it is done | 200 binary STL (`model/stl`); 404 `no-view` for any other job |
| `POST /figurine/{job_id}/cancel` | Stops a running job | 200 `{"cancelled": true}`, or `false` if it had already ended |
| `GET /health` | As now, plus `figurine_ready` (an engine is set up and found), `figurine_views` (the public engine also takes extra views), `figurine_busy` and `figurine_engines` (each engine set up and found: `[{"name": "trellis", "views": false}, {"name": "hunyuan", "views": true}]`) | 200 |

Request body for `POST /figurine` (JSON, nothing else allowed):

```json
{ "image": "<base64 JPEG or PNG, or a data: URL of one>", "format": "stl" }
```

`format` is `stl` (default) or `glb`.

### Engine and settings (optional)

The figurine screen sends three more fields; a job without them runs exactly as before, with the engine's own settings:

```json
{ "image": "<...>", "format": "stl", "engine": "trellis", "mode": "plinth", "ink": "off" }
```

- `engine`: `trellis` runs `FIGURINE_COMMAND`, the public engine (TRELLIS.2); `hunyuan` runs `FIGURINE_COMMAND_HUNYUAN`, the owner-only engine (Hunyuan3D-2, whose licence covers the owner's own prints only), a command of the same kind. Left out, a job goes to `hunyuan` when `FIGURINE_COMMAND_HUNYUAN` is set (the owner's Mac, for demos) and to `trellis` otherwise. Asking for an engine that is not set up gets 503 `not-configured`. `GET /health` lists the engines that are set up and found in `figurine_engines`, so the page offers Hunyuan only on the owner's Mac, when it is there, and picks it first there; everywhere else it starts on TRELLIS.2.
- `mode`: `plinth`, `flat` or `parts`, and `ink`: `off` or `engrave`. The bridge hands them to the engine as `GKOD_FIGURINE_MODE` and `GKOD_FIGURINE_INK` in its environment, over the bridge's own; left out, the engine keeps whatever the bridge's shell set. (An engine command that itself has `--mode` overrides the variable, so leave `--mode` out of `FIGURINE_COMMAND`.)
- `height`: mm, 40 to 200, handed on as `GKOD_FIGURINE_HEIGHT`. The page sends it for a parts job, whose pegs and sockets have clearances in millimetres, so its plate must not be rescaled afterwards.
- Anything else in these fields gets 400 `bad-request`.

### Parts jobs

A job with `"mode": "parts"` (or a bridge whose shell sets `GKOD_FIGURINE_MODE=parts`) gets 1800 s more than `GKOD_FIGURINE_TIMEOUT`, for cutting the figure into pieces after the generator (6 to 13 minutes on the owner's Mac), so nothing needs setting for it. Once it is done:

- `GET /figurine/{id}/result` is the plate, every piece laid out on the bed; `GET /figurine/{id}/result/assembled` and `.../exploded` are the figure put together and with its cuts opened (`<output>-assembled.stl` and `<output>-exploded.stl`, which the engine leaves beside the plate; checked like the result).
- The status gains `parts`, read once from the engine's report (`result.json`, its `parts_summary`), with only known fields: each piece's `name`, `kind`, `pose` in words, `size_mm`, `passes`, `sag_area_mm2`, `joints` in words and `plate`; each joint's `cut`, `kind` (peg, dowels or glue), `pieces`, and `carrier`, `peg_mm` and `key` for a peg or `count` and `dowel_mm` for dowels; `plates`, `still_sagging` and `all_pass`. Names must be plain (letters, digits, `-`, `_`) and words plain text; anything else is left out, so no path or other part of the report reaches the page.
- A job that is not a parts job answers exactly as before: no `parts`, no views.

### Extra views (optional)

A job may also bring up to three real pictures of the same subject from other sides, besides the main picture (the front):

```json
{
  "image": "<the front>",
  "format": "stl",
  "views": [
    { "label": "right", "image": "<base64 JPEG or PNG, or a data: URL of one>" },
    { "label": "back", "image": "<...>" }
  ]
}
```

- `label` is `left`, `back` or `right`, each at most once, so at most three views. `left` shows the subject's own left side, so it faces image-left; `right` faces image-right (a character sheet's "Side" drawing that faces image-right is `right`). The order in the list does not matter.
- Each view is checked exactly like the main picture: JPEG or PNG, at most 4 MB, 64 to 4096 px a side. With views the body may be up to 24 MB (the cap for every other request stays 8 MB).
- `views` left out, `null` or `[]`: the job is exactly what it was before views existed.
- Only real pictures help. On GKod's image-to-3D benchmark, Hunyuan3D-2mv fed a character sheet's real front, side and back scored 64.2 (mean of the five turnaround views) against 48.4 for Hunyuan3D-2mini from one picture; fed renders of its own first guess, it scored lower than one picture alone. So the page should send views only when the user has real photos or drawings of the other sides, and never make them up.
- `GET /health` says `"figurine_views": true` when the engine's command takes views (it has `{views}`, see [Which model runs](#which-model-runs)). Otherwise a job with views is refused with 503 `no-views` and nothing runs; the same job without views still works.

Status:

```json
{
  "job_id": "9f1c0d6e2b8a4f37a1d5c3e7b9f20a64",
  "state": "running",
  "step": "shape",
  "pct": 37,
  "steps": [
    { "name": "cutout", "label": "Cutting out the picture", "pct": 100 },
    { "name": "shape", "label": "Making the 3D shape", "pct": 50 },
    { "name": "surface", "label": "Adding the surface", "pct": 0 },
    { "name": "cleanup", "label": "Cleaning up the mesh", "pct": 0 },
    { "name": "check", "label": "Checking it will print", "pct": 0 }
  ],
  "ms": 81234,
  "result": null,
  "error": null
}
```

- `state`: `running`, then `done`, `failed` or `cancelled`.
- `pct` is the whole job (the steps weigh 5, 60, 20, 10 and 5); `step` is the step now running (`null` before the first progress line).
- When done, `result` is `{"format", "bytes"}`. When failed, `error` is `{"problem", "message"}` with a plain message.

Errors are plain JSON `{"error", "message"}`, as elsewhere in the bridge:

| Status | `error` | When |
|---|---|---|
| 400 | `bad-request` | Not base64, not a JPEG or PNG, no size in the header, a side under 64 or over 4096 px, an unknown `format` or field; for views also an unknown or repeated label or more than three views (the message names the view, e.g. "The back view: the picture is too small: ...") |
| 413 | `bad-request` / `too-big` | The picture (or a view) is over 4 MB / the body is over 24 MB (8 MB for every other request) |
| 409 | `busy` | A figurine job is already running |
| 409 | `not-ready` | The result is asked for before the job is done |
| 404 | `no-job` | Unknown, cleaned-up or malformed job id (a path that is not a job at all gets a plain 404) |
| 503 | `not-configured` | No engine is set up, or its command is not found |
| 503 | `no-views` | The job has views, but the engine's command has no `{views}` |
| 401 / 403 | `pairing` / `origin` / `host` | As for every other bridge endpoint |

Problems a failed job can report: `engine-missing`, `engine-failed` (it exited with an error), `timeout`, `out-of-memory`, `no-output`, `bad-output` (not a real STL or GLB, too big, or not a plain file in the job folder).

## Job lifecycle

1. The page sends the picture (and any views). The bridge checks each one (type, 4 MB, 64 to 4096 px a side; for views also the labels and the count), makes a job folder `figurine-<id>/` in its work folder (system temp, owner-only, never inside the repository), saves the picture there as `input.png` or `input.jpg` and each view as `view-<label>.png` or `.jpg` (owner-only files), starts the engine and answers 202 with the job id at once.
2. The engine prints progress lines on its standard output, one per update: `STEP <name> <pct>`, with `<name>` one of `cutout`, `shape`, `surface`, `cleanup`, `check` and `<pct>` 0 to 100. Other lines are ignored. The page polls `GET /figurine/{id}` (every second or two) and shows the steps.
3. The engine writes the mesh to the `{output}` path and exits with 0. Anything it left running in its process group is stopped then, so nothing can change the file afterwards. The bridge then checks the file: a plain file (not a link) inside the job folder, at most 256 MB, and a real binary or ASCII STL (the triangle count matches the size) or GLB (`glTF` header, version 2, the length matches). Then the state is `done`.
4. The page fetches `GET /figurine/{id}/result` and runs the site's own print checks on it, as it does for every part. Nothing the engine says is trusted without that.
5. A failed or cancelled job's folder is deleted at once. A finished one is kept until the next job starts, until an hour after it ended (checked whenever the page asks about a figurine job), or until the bridge starts or stops.

A job shows as ended only once its processes are gone and its folder is tidied, so a page that sees `done`, `failed` or `cancelled` may start the next job at once.

The job does not depend on the page staying open (unlike `/run`): a figurine takes minutes, so the page may poll, go away and come back. It still has the time limit and the memory guard.

## Limits

- One figurine job at a time; a second gets 409. It has its own slot apart from `/run`, because a Claude Code job runs its model in the cloud and barely loads the Mac, while a figurine job is heavy.
- Picture: JPEG or PNG, at most 4 MB, each side 64 to 4096 px (read from the file header, so a tiny file that claims a huge picture is refused before the engine sees it). The same for each of at most three extra views; the whole body at most 24 MB.
- Time: `GKOD_FIGURINE_TIMEOUT` seconds, default 900 (15 minutes). The 9 Dec trial of Hunyuan3D-2mini made one figurine in about 2.5 minutes on the M4; the first real job through the bridge, with the GPU shared, took 6.5 minutes, or about 10 with one stop for memory, so raise it when the GPU is shared.
- Memory guard: every second the bridge adds up the resident memory of the engine's whole process group (`ps`); over `GKOD_FIGURINE_MAX_MB` (default 10240, for a 16 GB Mac) the group is stopped and the job fails with `out-of-memory`. On Apple chips some memory the GPU uses may not show up there, so this is a backstop, not an exact limit.
- Stopping (cancel, timeout, memory, bridge shutdown) sends SIGTERM to the whole process group, then SIGKILL after 3 seconds, as for `/run`.
- Result file: at most 256 MB.

## Security

- Same guard as every bridge endpoint: `127.0.0.1` only, the `Host` check, the `Origin` allow-list, the pairing code on every path but `/health`, the body cap (24 MB for `POST /figurine`, which may carry four pictures; 8 MB for everything else), checked before the body is read.
- The page never names a file. Job ids are 32 random hex characters; anything else is answered 404 before any file is touched. Every path (picture, output, work folder) is chosen by the bridge inside the job folder.
- The result is served only from the job folder, only as a plain file whose real path is inside that folder, so an engine that leaves a link to another file gets `bad-output`, not that file.
- The engine runs without a shell: the command is split into words once, and the placeholders are filled in inside those words, so a path with spaces or quotes cannot add arguments. `{views}` must be a word on its own and becomes exactly one `label=path` word per view (labels from the fixed list, paths the bridge's own), never more. It runs in its own process group, in the job's `work/` folder.
- What the engine prints, other than the `STEP` lines, never reaches the page (it can hold paths and other details). The last 8 KB of its error output is kept in memory and printed in the bridge's terminal when a job fails, for the owner only.
- The picture and the views stay in the job folder and are deleted with it.

## Which model runs

The bridge has no model of its own. The owner sets the engine as a command line:

```sh
FIGURINE_COMMAND='/path/to/hy3d/.venv/bin/python /path/to/hy3d/gkod_figurine.py --image {input} --out {output} --work {workdir}' \
  bridge/.venv/bin/python -m gkod_bridge
```

`{input}` (the picture), `{output}` (where the mesh goes; its extension says STL or GLB) and `{workdir}` (scratch space, deleted with the job) are filled in for each job. `{input}` and `{output}` are required. `{views}` is optional and must be a word on its own: it becomes one word per extra view, `label=path` (for example `right=/…/figurine-<id>/view-right.png back=/…/view-back.jpg`, always in the order left, back, right), and no word at all for a job without views. Only a command with `{views}` gets jobs with views. The script does the five steps its own way and prints the `STEP` lines. GKod has its own such script, `ml/figurine/engine.py`: see [How to turn on the figurine engine on the owner's Mac](#how-to-turn-on-the-figurine-engine-on-the-owners-mac). Any open model fits behind it:

| Engine | Runs on the M4? | Licence and what it means for GKod |
|---|---|---|
| Hunyuan3D-2mini (Tencent) | Yes, MPS fp16 (the 9 Dec trial) | Tencent Hunyuan 3D community licence: not licensed in the EU, UK or South Korea, and its outputs must not be used to train or improve any other AI model. Fine for the owner's own prints; not for a public GKod service. |
| TRELLIS.2 (Microsoft) | Not the official code (it needs an NVIDIA GPU); a community MLX port runs on Apple chips (reviewed 9 Dec, about 13 GB of disk) | The official code and weights are MIT. Check the port's own licence, and the licences of the official code's GPU dependencies, before relying on it. Preferred for anything public. |
| Cut-out | | BiRefNet (MIT) or rembg (MIT) with U2-Net (Apache-2.0). Not BRIA RMBG: its weights are non-commercial. |
| Clean-up | | GKod's own print-ready layer on numpy and scipy (BSD); the face reduction is fast-simplification (MIT, a wrapper of Fast-Quadric-Mesh-Simplification, MIT). Not pymeshlab (GPL). |

For a public version, prefer an MIT or Apache stack end to end. Whatever the engine, figurine meshes are never GKod training data: the training data comes only from GKod's own seeded generator.

## How to turn on the figurine engine on the owner's Mac

`ml/figurine/engine.py` is the glue between the bridge and an image-to-3D model the owner installs outside this repository. For each job it:

1. **cutout**: keeps a PNG that already has a clear background, or cuts the subject out (below); then crops it and centres it on a clear square 1.15 times its size. Each extra view the same way (`cutout-<label>.png` in the work folder); the step's progress moves on once per picture.
2. **shape** and **surface**: runs the owner's generator command (`GKOD_FIGURINE_GENERATOR` for one picture, `GKOD_FIGURINE_GENERATOR_MV` when the job brought views) and turns its progress bars into `STEP` lines (a bar named like "diffusion" is the shape; one named like "decode", "volume" or "mesh" is the surface). A generator that prints no progress gets an estimate from the time taken, which stops at 90%.
3. **cleanup**: the print-ready layer (`ml/figurine/cli.py prep`): keeps the largest piece (with `GKOD_FIGURINE_INK=engrave` it then carves the picture's painted lines into it: [Painted lines](#painted-lines)) and brings it down to about 300,000 faces (below), then scales it to the height, cuts a flat base and stands it upright on a 3 mm oval plinth, the way the picture shows it (the default, for display). With `GKOD_FIGURINE_MODE=flat` it turns it instead to the steady pose with the least overhang (`--orient auto`): fewer supports, but it may lie on its head (the first real job laid the bird on its head with the sled in the air). With `GKOD_FIGURINE_MODE=parts` it cuts the upright figure into pieces that each print with no supports and delivers the plate with all of them on it ([Support-free parts](#support-free-parts)).
4. **check**: GKod's own checks (closed, fits the bed, sits flat, overhangs), through Node as `gkod check` runs them; on a plinth, also whether the figure would tip over ([Will it tip?](#will-it-tip)).

It writes the mesh to `{output}` (an STL as the print-ready layer made it, or a GLB by glTF's rules: metres, Y up) and a JSON report beside it (`result.json`: the cut-out, which pictures were used and by which generator (`views`, for example `{"used": ["front", "back", "right"], "generator": "GKOD_FIGURINE_GENERATOR_MV", "cutouts": {...}}`; one picture: `{"used": ["front"], "generator": "GKOD_FIGURINE_GENERATOR"}`), the generator's time, the print-ready layer's report, the check and any warnings). It prints only `STEP` lines. When a step fails it exits with 1 (2 when something is not set up) and writes the reason, with the generator's last lines, to its error output, which the bridge prints in its terminal for the owner. A print check that fails (overhangs, say) is a warning in the report, not a failure: the page runs its own checks anyway. A mesh that is not closed is a failure. In parts mode `{output}` is the plate (every piece laid out on the bed), and beside it go `<output>-assembled.stl` and `<output>-exploded.stl` (the figure put together, and with its cuts opened), and the report gains `parts_summary`: each piece (`name`, `kind`, `pose` in words, `size_mm`, `passes`, `sag_area_mm2`, its `joints` in words, its `plate`), each joint as one line of the assembly (`cut`, `kind` peg, dowels or glue, the `pieces` it joins, and for a peg its `carrier`, `peg_mm` and `key`; for dowels their `count` and `dowel_mm`), the number of `plates`, what is `still_sagging` and `all_pass`, with no paths in it.

**Upright the way the picture shows it.** The plinth never turns the figure on its own: it stands it with the axis named by `GKOD_FIGURINE_UP` pointing up, so set that to the generator's up axis (Hunyuan3D-2: `y`; the TRELLIS.2 wrapper: `z`). `auto` guesses from the shape, which can stand a figure on its back. `GKOD_FIGURINE_FRONT` names the axis that faces the camera that took the picture; the engine turns the figure about its up axis so that side faces -Y, the front view (`gkod render --view front`; the site's viewer starts from the front right). Hunyuan3D-2's meshes face +Z, which with `UP=y` already faces the front view (`z`, or `keep`); the TRELLIS.2 wrapper's face +X (`x`): without it, the front view sees the figure from behind.

**Lighter meshes.** An image-to-3D model's raw mesh is often a million faces or more (Hunyuan3D-2mini: about 1.1 million, a 55 MB STL), too heavy for the page's viewer and slicer and far finer than a 0.4 mm nozzle prints. Right after cleaning, the print-ready layer brings it down to about `GKOD_FIGURINE_FACES` faces by quadric edge collapse (fast-simplification), which keeps the shape: on a real Hunyuan mesh (1,109,904 faces to 300,000) it took 2.4 s and changed the volume by 0.006%. The base cut, the plinth and every check come after it, so the checks run on the mesh that is delivered. If the result would not be one closed solid, or its volume moved by more than 1%, the reduction is undone, every face is kept and the report warns; the same happens, with a warning, when fast-simplification is not installed.

### Painted lines

A single-colour print cannot show paint, and every image-to-3D engine leaves painted eyes as plain bumps: the picture's black lid lines, pupils and mouth line are paint. `GKOD_FIGURINE_INK=engrave` (off by default) carves them into the mesh, 0.4 mm deep, with a hole 2 mm across and 1 mm deep in each pupil, so they show by shadow on the print. It is the lab's `paint_relief.py` (`--mode engrave --pupil-hole 1.0 --region head`) ported to `ml/figurine/ink.py` with the engine's own libraries (numpy, scipy, Pillow; fast-simplification for quick outline renders), and it runs in the cleanup step right after cleaning, before the face reduction, the plinth and the parts.

1. **Millimetres.** The generator's mesh is scaled to the figure's print height (the height less the plinth), since the depths and walls are in mm; the plinth step scales it again by about 1.
2. **The camera.** The picture is the input and the mesh came from it, so the picture's camera is found from the outline: the mesh is drawn from its front (`GKOD_FIGURINE_UP` up, `GKOD_FIGURINE_FRONT` towards the camera, or the side that ends up facing the front view when it is `keep`), turned up to 45 degrees about its up axis and 30 about the picture's right axis on a coarse grid at 64 px, and the best three are polished on outline overlap at 128 and 256 px (rotation, scale, shift), as bench3d's matched view does.
3. **The ink**, in the cut-out framed as bench3d frames it (2048 px): marks darker than the subject around them (a black top-hat 4 fu wide; 1 fu is 1/100 of the framed picture, about 1.1 mm on a 95 mm figure); each dark region is paint if it is very dark (at most 0.44 of the subject's median luminance) with a clear edge, or small with a crisp edge; soft or mid-grey regions are shading. Only the head (the top 45 % of the outline) keeps its ink.
4. **Alignment.** In the head, the picture is fitted to a grey render of the mesh: a similarity (shift, turn, scale) on edge maps, then a small optical flow (coarse-to-fine Lucas-Kanade in place of the lab's TV-L1), smoothed and capped at 1.05 fu, so a lid line lands on the mesh's lid. Ink on a surface just behind a nearer one (a lash, a lid rim) is dropped.
5. **Carving.** Faces near ink are split to 0.12 mm edges (no T-junctions; new points on the smooth surface), each visible vertex facing the camera takes its weight from the picture and moves in by 0.4 mm times it; the depth is smoothed, never leaves less than a 1.6 mm wall, stays 0.6 mm clear of the lowest point. Where a face would fold over, its corners first slide sideways along the surface, keeping their depth (a raw marching-cubes mesh has slivers that fold at the slightest move); the depth is halved only where a face still folds or crosses another, until none does.

The face reduction comes after it and brings the mesh back to about 300,000 faces; quadric edge collapse takes faces from the flat parts first, and the grooves survive it (the close-ups below are of the reduced mesh). When the picture has no clear background, no paint, an outline that does not match the mesh (overlap under 0.8), or the carved mesh would not be one closed solid, the mesh is left as it was and the report says why (`"the painted lines were not carved: ..."` in its warnings). `result.json` gets an `ink` summary (applied, ink area, pupil holes, faces in and out, deepest cut, volume change, seconds, the camera's overlap); the full report, with the camera's turn from the front, the alignment and the dark regions found, is under `prep.ink`, and the aligned ink map is `print/figurine-ink.png` in the work folder.

**Real run (11 Dec 2026, CPU only; owner-only, never training data).** The Hunyuan 2mini crayon chameleon (bench3d mesh, 299,306 faces) through `engine.py` with a stand-in generator that hands back that mesh for the crayon picture, `GKOD_FIGURINE_UP=z`, `GKOD_FIGURINE_HEIGHT=98` (so the figure is 95 mm above its plinth, the lab run's size):

| | lab `paint_relief.py` (bench3d's camera) | engine `ink.py` (its own camera) |
|---|---|---|
| Camera | bench3d's full-sphere search, overlap 0.957 | from the front: overlap 0.958; 0.9 degrees, 0.15 % scale and about 1 px from bench3d's; 24 degrees to the side, 7 from above |
| Alignment flow (p50 / p95 / max, fu) | 0.20 / 0.51 / 1.05 (TV-L1) | 0.11 / 0.62 / 1.05 (Lucas-Kanade) |
| Ink on the surface | 165.8 mm², 1 pupil hole | 166.0 mm², 1 pupil hole, in the pupil |
| Faces | 299,306 to 458,250 | 299,306 to 449,842, then 300,000 after the face reduction (volume -0.003 %) |
| Volume | -50 mm³ | -49.0 mm³ |
| Time, peak memory | 53 s, 1.7 GB | 27 to 45 s for the ink (33 to 56 s for the whole job, by how busy the Mac was), 1.3 GB |

By eye (`.gkod-out/ink-engine/crayon_eye.png` and `crayon_head.png`: picture, before, lab, engine; light from above) the engine carves the same lines as the lab: the upper and lower lid lines, the pupil's outline arc and its hole, the mouth line and the nostrils, and the 300,000-face reduction keeps them. `gkod check` on the delivered mesh: closed, fits and sits flat pass; overhangs fail, as they do without ink.

**A raw million-face mesh.** The bench3d meshes were already brought down to about 300,000 faces; a real job carves the generator's raw mesh. The first job's Hunyuan bird on the sled at full resolution (1,087,538 faces, turned back upright from that job's output, with the sled picture): camera overlap 0.903 (25 degrees to the side, 8 from above, as bench3d found for its own sled mesh); 247.7 mm² of ink; 1,366,612 faces after carving, 300,000 after the reduction (volume -0.006 %); closed; 94 s for the ink, 106 s for the job, 2.1 GB at the peak. The first try crumpled the grooves (raw meshes have slivers that fold; 10,646 faces had their depth halved, against 0 on the crayon); with the sideways slide, 9,026 folds slide back and 1,123 faces lose depth, and the lid line, brow, lower lid line and the pupil's arc read as lines (`sled_eye.png`, `sled_head.png`), a little rougher than on the crayon. Carving after a first reduction to 300,000 faces (then reducing again) gives slightly cleaner grooves but loses some fine lines; the engine carves the raw mesh, as here. Two fixes came from this run: the camera search now runs on a 12,000-face copy (a 3,000-face copy of the million-face mesh lost the sled's runners and sent the search to the wrong side), and the folds slide before they lose depth.

Its limits are the lab's: only the side the picture shows gets ink; the line between paint and shading is narrow (0.40 against 0.45 of the subject's luminance on the lab's pictures), so a darker picture could flip a shadow into paint; pupils are a hole and an outline, never a dark disc. A figure whose mesh turns more than about 45 degrees away from the picture, or whose outline looks the same from every side (a plain solid of revolution), gets no reliable camera, and is then left uncarved or carved off its lines. It adds about a minute (two on a raw million-face mesh) and takes a job to 1.3 to 2.1 GB of memory. It stays opt-in until a printed test head has been looked at under a lamp.

### Will it tip?

On a plinth, the engine checks that the figure stands (`ml/figurine/tipping.py`). The tipping angle is how far it can lean before the centre of mass of the whole solid (figure and plinth) passes the nearest edge of the footprint (the faces that rest on the bed, as in GKod's `bedFaces`). It stands when that centre of mass lies inside the footprint by 3 mm (or by 10 % of the footprint's narrowest width, when that is more) and the tipping angle is at least 10 degrees, so a bump on a shelf does not knock a tall figure over: a centre of mass h mm up needs h x tan(10 degrees) of margin, 9.6 mm for the chameleon's 55 mm. When the check fails, the oval plinth is rebuilt under the centre of mass: moved and grown as needed, up to 1.6 times its old length and width (or the figure's own shadow plus the plinth margin, when that is more) and never past the bed; the figure itself is not touched, and joins the new plinth as one closed solid as before. If the cap stops it short, the report warns that it may tip. `result.json` gets `check.tipping` (`stands`, `margin_mm`, `needed_mm`, `tipping_angle_deg`, `needed_angle_deg`), the full report under `prep.tipping`, and a warning when the plinth was rebuilt or the figure may still tip.

| Plinth output | Margin (needed), mm | Tipping angle | Changed |
|---|---|---|---|
| Hunyuan bird on the sled (`figurine-e2e/sled-plinth.stl`) | 32.7 (8.0) | 35.7 degrees | no |
| TRELLIS.2 bird on the sled (`sled-trellis-x.stl`) | 32.1 (8.0) | 35.3 degrees | no |
| Hunyuan 2mv Chromi (`sheet-2mv.stl`) | 14.8 (8.3) | 17.6 degrees | no |
| Hunyuan crayon chameleon, carved (`ink-engine/crayon-ink.stl`) | 6.9 (9.6) before, 11.1 (9.6) after | 7.2 before, 11.5 degrees after | yes: moved 3.4 mm, 67.5 x 27.5 to 67.6 x 25.8 mm (the engine now delivers it so, with a warning) |
| The same chameleon with `--plinth-margin 0` | 0.2 (9.6) before, 12.4 (9.3) after | 0.2 before, 13.2 degrees after | yes: moved 5.9 mm, 51.8 x 13.1 to 61.8 x 27.6 mm |

The print-ready layer's own plinth already reaches 5 mm round the centre of mass, so the margin rule alone rarely fails; the 10-degree rule is what catches a tall figure on a narrow plinth, as the carved chameleon was (7.2 degrees). The two birds and Chromi stand well past it.

### Support-free parts

`GKOD_FIGURINE_MODE=parts` (or `cli.py prep --mode parts`) turns the hand-made support-free sets (the Final 3 chameleon and the multi-view Chromi of 10 Dec) into a general method in `ml/figurine/parts.py`. It never prints a support: every piece passes GKod's own overhang check (45 degrees, with the 5 mm reach), or the report says which piece still sags and where.

How it works (v2, 11 Dec 2026; the planner is `ml/figurine/cutplan.py`, the builder `parts.py`):

1. **Loose parts by their stem.** A part hangs free when the thick body reaches it only through parts thinner than 4 mm, touching the body only near its own top, hanging at least 4 mm below it, off the bed and small: an earring's ring comes off with its pendant however thick the pendant is (the test is the stem's thickness, not the part's). Lash bars, a brim's edge or a necklace lying on the chest stay on: they touch along a side or most of their length.
2. **Tilted cut planes.** A cut may be level, tilted 15, 30, 45 or 60 degrees towards any of 8 directions, or fitted to where the figure sits on a prop. A prop is a long straight thin part (voxels on a straight run of at least 35 mm through the parts a 16 mm ball cannot reach into: the crayon, the sled's seat and runners); the figure is the biggest piece left without it, and the fitted plane is the one that best keeps the figure on one side and the prop on the other where they touch (crayon: 6 degrees off level at 26 mm; sled: level at 24 mm). Each cut splits one piece in two; each piece prints on whichever face needs the least fill (any of its cut faces, so it is turned to put that face on the bed; the figure's base; or a side shaved flat by 0.4 to 1.5 mm), and a pose whose centre is not over what rests on the bed costs more.
3. **The fill and its keels.** The fill a piece needs in a pose is the least solid that holds every layer up from the one below at 40 degrees from vertical (5 under GKod's 45) and never thins below a 1.2 mm keel, so nothing starts in mid-air. A part's thickness is judged within 1.5 mm of each point, so a thin fin of fill hanging off a thick part also keeps its keel (judged per separate region, as v1 did, the fin was shrunk away and its fill ended in mid-air, which GKod's check then found sagging). The keel is the part of the fill that has thinned to that width and runs on down: support in all but name.
4. **The cost of a plan:** its fill (volume plus twice its outside area), its keel ten times over (so a few more pieces beat a cage of keels), 600 mm³ a piece, 6 mm³ a mm of seam (half that in a crease, a neck or along a prop's contact), 200 mm³ times the sine of a cut's tilt, and 4,000 mm³ plus 40 a mm for a seam through the face, much more than a piece. Creases are found on the mesh itself: corners where the surface folds inward (each corner's neighbours sit off its tangent plane along its normal; averaged over 3 rings, kept above 0.2 per mm, a groove of radius 2.5 mm or tighter). On Chromi that marks the mouth line, the lid lines, the line under the jaw and the necklace.
5. **The face.** The front quarter of the head (the part above the neck: the highest of the narrowest levels between 40% and 85% of the height, when it is clearly narrower than the head above it; else the top 35%), from a quarter of the head's height up to its top. The front is -y, the side the picture's camera saw once the engine has turned the figure (`GKOD_FIGURINE_FRONT`). A box can be given instead: `cli.py prep --face-box x0,y0,z0,x1,y1,z1` or `GKOD_FIGURINE_FACE_BOX` (mm, in the upright figure). A seam counts as through the face when 4 mm or more of it crosses the box away from a crease: one along a mouth line, a brow fold or a lid line is allowed (with the crease discount), one across a cheek or the bridge between the eyes is not. The report gives the box and, for each cut, how much of its seam is in the box and how much of that is not on a crease.
6. **The search.** Two beam searches over the cut sequence with the same costs, one with level cuts only (v1's kind of plan) and one with every plane (3 plans kept at each step, up to 6 pieces, each plan's 2 costliest pieces split 4 ways). For a piece, every candidate plane is screened at every offset at once: in the plane's own frame (1 mm grid) one fill pass from the top gives the fill of the upper side printed on its new cut for every offset, one pass from the bottom the lower side's, and the piece's own fill, split by the plane, stands in for a side that keeps the piece's pose. The best 10 are worked out exactly in every pose of both sides. The best 6 plans of the full search and the best 2 level plans are worked out again on the 0.5 mm grid (which sees thin runners and claws the 1 mm grid blurs). Of those, the clean ones (every piece's keel at most 3% of it, no seam through the face) are compared by what they leave to see: 600 a piece, the fill as before, a keel left counted twice (under 3% it is no cage, so like fill), 300 for lying on a shaved side, and 30 mm³ a mm of seam not hidden in a crease, a neck or along a prop (five times the search's 6), with the tilt's cost. So a long all-round seam loses to two shorter level cuts when both are clean, and a tilted plan is only taken when it shows less than the best clean level plan; only when no plan is clean does the full cost decide. A cut that nearly lies on a flat face is moved onto it, so no piece keeps a sliver. Both searches together: 2,000 to 3,600 fill passes, 2 to 6 minutes for a real figure on a busy Mac.
7. **Build each piece in its own print frame** as a signed distance field on a 0.25 mm grid, exact near the surface (`ml/figurine/field.py`): cut on every plane round it, filled where it needs it (the fill's edge set back 1.5 mm under an overhang, since GKod lets a lip reach 5 mm from what holds it; near the surface the fill's outline is read from the field between grid points; no fill passes through a loose part or its hole, so a ring can go back on), joined to each neighbour by a round peg and a key half its size along the cut's normal, sized to the shared face (radius 1 to 3 mm, 1.2 mm of wall round the 0.2 mm-clearance socket) on the piece whose face points up within 37 degrees in its print, else two dowels; re-meshed closed by marching tetrahedra. Loose pieces lie flat (their thinnest axis up), their back cut flat by 0.4-1.2 mm until 20 mm² rests on the bed; they are glued back where they met the figure.
8. **GKod's check decides.** A piece that still sags is rebuilt with the full fill within 6 mm of the spots the check names, then the full fill everywhere at 35 degrees (a flat wall just past 45 degrees gets only a sliver of a 40-degree fill), then thin keels under what still sags (one per 3 mm cell, not one per 0.5 mm spot), then wider keels and a gentler slope. Up to four mm² of slivers the mesher left are smoothed away in place. Each piece's report has its fill and keel volume (`keel_mm3`, `keel_share`) and `keel_flag` when the keel is more than 3% of the piece (`keel_flagged` lists them).
9. **Planning again.** The plan's fill can still miss what the check finds on the 0.25 mm piece. When a piece still sags or is flagged, the planner is told what that piece really cost and searches again (one round, while half the budget is left); the new plan is built and the better of the two kept (all passing first, then the fewest flagged pieces, then the least keel).
10. **One plate.** Every piece (about 150,000 faces; `--parts-faces`) is laid out on the 220 x 220 mm bed, 5 mm clear of its edges; the report lists the pieces, how each prints and how it goes back into the figure (`to_figure`), its joints, fill, keel and check, and what still sags. `out-assembled.stl` and `out-exploded.stl` show the figure put together, the second with each piece moved out from the middle to show the seams.

The earlier automatic attempt (`--decompose`, greedy cuts scored by steep area) missed: only its smallest part passed, because cutting alone rarely removes every overhang on an organic shape. The parts mode differs in three ways that made the hand-made sets work: the fill is part of the plan (cuts go where they save the most fill), a slab may print upside down, and GKod's own check is the stopping rule, with remedies aimed at the spots it names.

**v1 results on three real meshes (11 Dec 2026, horizontal cuts only; CPU only, `cli.py prep --mode parts --up z --height 95`, bench3d meshes; owner-only, never training data).** Every piece of all three passes `gkod check` (closed, fits, sits flat, no area that would sag), on one plate each:

| Mesh | Cuts (mm) | Pieces | Upside down | Sag left | Plate (mm) | Time, peak memory |
|---|---|---|---|---|---|---|
| Hunyuan 2mv sheet Chromi | 53 (neck), 71 (under the brim) | 7: body, face, brim top, 2 earrings, 2 dowels | the face slab | 0 | 210 x 64 | 221 s, 1.5 GB |
| Hunyuan 2mini crayon chameleon | 72 (eye line) | 4: head top, body with crayon and tail, 2 dowels | the body | 0 | 183 x 53 | 661 s, 3.8 GB |
| Hunyuan 2mini bird on the sled | 20, 29, 77 | 7: sled, seat with feet, body, head top, 3 dowels | sled and body | 0 | 207 x 127 | 394 s, 3.4 GB |

By eye (v1 renders in `.gkod-out/parts-mode/<mesh>/`, all three in `parts-mode-plates.png`):

- **Chromi** comes close to the hand-made set: the same piece count, the neck cut at 53.0 mm (the hand set: 52.75), both earrings found on their own and laid flat as open rings to glue back, and almost no fill on the face and brim pieces. It differs in the second seam (under the brim, where the hand set cut the mouth line) and in the body, which keeps a thin keel from the necklace pendant to the bed and small keels under the haunches and tail, to snip off.
- **Crayon chameleon** passes only by printing the whole body, crayon and tail upside down from a cut through the eyes, with a cage of 1.2 mm keels under the crayon and tail: support material in all but name. The earrings stay on (their star pendants are thick, so they do not read as free thin parts).
- **Bird on the sled** passes the same way: keel cages between the sled's runners and behind the bird's back, and a seam through the eyes at 77 mm.

So horizontal cuts and fills were enough for a figure shaped like Chromi (a body, a narrow neck, a head with a brim) but not for one that wraps round a prop. That is what v2 changed.

**v2 results on the same three meshes (11 Dec 2026, CPU only, same command plus `--parts-budget 3600 --parts-faces 60000`, on a Mac shared with other heavy jobs).** Every piece of all three passes `gkod check`, on one plate each, and no piece's keel is over 3% of it:

| Mesh | Cuts (level mm, tilt) | Pieces | Keel (measured) | Plate (mm) | Time, peak memory |
|---|---|---|---|---|---|
| Hunyuan 2mv sheet Chromi | 53 and 63, both level (the neck and the mouth line) | 7: head with the brim, jaw slab, body, 2 earrings, 2 dowels (and a peg) | 118 mm³ | 205 x 64 | 383 s, 1.9 GB |
| Hunyuan 2mini crayon chameleon | 41.6, tilted 30° | 5: the head, back and left flank; the crayon with the tail, chest and legs (upside down); the right earring with its star; 2 dowels | 276 mm³ | 145 x 105 | 656 s, 2.9 GB |
| Hunyuan 2mini bird on the sled | 14, 18.6, 28, 59 and 64, all level | 18: 2 runners, 4 post stubs, the seat with the feet, body, neck slab, head; 8 dowels (and 4 pegs) | 126 mm³ | 201 x 140 | 765 s, 3.1 GB |

v1 against v2, measured the same way for both (the printed piece minus the figure, voxelised at 0.25 mm in its print frame; keel = the fill's parts no wider than 1.8 mm in their layer; seams checked on the mesh, inside the pieces each cut separates, against v2's face box with 0.5 mm slack):

| Mesh | Pieces v1 / v2 | Keel v1 / v2 | Seams through the face v1 / v2 | All pass v1 / v2 | Pieces over 3% keel v1 / v2 |
|---|---|---|---|---|---|
| Chromi | 7 / 7 | 34 / 118 mm³ | yes (71 mm: across the bridge between the eyes) / no (the mouth line, at 63 mm, is just under the box) | yes / yes | none / none |
| Crayon chameleon | 4 / 5 | 1,472 / 276 mm³ | yes (72 mm: through the eyes) / no (the tilted seam grazes the box's lower edge, below the eyes, within the slack) | yes / yes | none / none |
| Bird on the sled | 7 / 18 | 1,878 / 126 mm³ | yes (77 mm: through the eyes) / no | yes / yes | the sled (10%) / none |

By eye (renders in `.gkod-out/parts-mode/v2/<mesh>/`, all three in `v2/parts-mode-v2-plates.png`, side by side with v1 in `v2/v1-vs-v2.png`):

- **Chromi** now comes apart the way the hand-made set did: at the neck (53 mm, in its crease) and along the mouth line (63 mm; the hand set: 52.75 mm and the mouth). Both level plans and tilted ones were scored; a 60-degree front-from-back split needs less fill, but its 259 mm seam round the whole silhouette shows more than the two level seams (49 and 142 mm), so it lost once seams counted five times over among clean plans. The price: the head prints upright on the mouth cut, so the brim's lashes and rim stand on a ring of thin keels (91 mm³) to snip off, where v1's brow cut left the brim flat on the bed.
- **Crayon chameleon**: no cage. One 30-degree cut takes the head, back and left flank off the crayon, tail, chest and legs, which print upside down on the cut; a few strips of fill under the chest and the left earring remain. The face is untouched; the seam runs from under the right earring, below the eye, diagonally down to the tail. The right earring comes off with its star pendant; the left ring lies against the neck and stays on. Fewer pieces and a shorter seam (217 mm) than the first v2 run's two 45-degree cuts (11 pieces, 487 mm of seam, 102 mm³ of keel).
- **Bird on the sled**: no cage, and the bird does come off the sled now, at its seat (28 mm). All cuts are level: the runners, post stubs and seat each print flat; the head comes off at 64 mm under the beak and a thin neck slab above 59 mm; no seam near the eye. It takes 18 pieces, and 6 small crossings (posts, toes) are glued rather than keyed.

What the numbers mean: keel cages are gone on all three (1,472 and 1,878 mm³ down to 276 and 126) and no seam crosses the eyes, at the price of more pieces on the sled. Three changes found while running the real meshes made that work, as much as the tilted planes did: the keel rule judged locally (fill under a thin fin used to end in mid-air), the fill outline read from the field between grid points, and a 35-degree full fill before any keel (a flat wall just past 45 degrees gets only a sliver of a 40-degree fill). Scoring level plans next to tilted ones, with visible seam counted heavily once plans are clean, is what keeps v2 from losing to a simpler plan (Chromi): two of the three meshes ended up with level cuts only.

Its limits: the seam still goes wherever the plan's cost says; seam length is weighed by hand (30 mm³ a visible mm among clean plans), which suits these three but is not learned; the face is a box, estimated from the front the picture saw, so a figure that faces sideways in its picture (the bird) needs `--face-box` to protect its real face; creases are found on the mesh at one scale; the prop is found only when it is straight and long; thin crossings of a cut are glued, not keyed, and a loose part is glued; the plan can still miss what GKod's check finds (the second planning round fired once on the crayon while it was tuned). A collapse that makes two thin sheets share an edge is split apart (`unpinch`), and a piece that still will not lighten (the crayon's lower piece kept 1.78 million faces) is checked as it is, up to 2.5 million faces, so its plate STL goes over 50 MB (the 3MF is 27 MB). A parts job took 6 to 13 minutes after the generator on the shared Mac and up to 3.1 GB of memory, so raise `GKOD_FIGURINE_TIMEOUT` to 1800 s for it.

**v3 (12 Dec 2026): every piece closed and light, and a thin stand off on its own.** The first real parts job through the screen (TRELLIS.2 on the sample bird) failed at the engine's last check: its bottom piece (the sled with the lower body, lying on its side on 1.2 to 2.8 cm³ of keels) kept 1.9 million faces and was not closed once the STL was read with GKod's weld. Three changes:

- **Finishing (`parts.finish`).** A built piece is reduced to its share of the plate's faces and must come out one closed solid *as GKod reads the STL* (`gkod_closed`: corners rounded to 32-bit floats, those within 0.0001 mm joined). When the reduction cannot get there, the piece is rebuilt from its own distance field on a 0.3 mm grid (then 0.4, 0.5, 0.6, as memory allows), re-meshed by marching tetrahedra and reduced. Its joints are **cut again after** the rebuild from their exact fields (`_Builder.cut_joints`, the same code that cut them first) and its base flattened again, so a peg, a socket or a dowel hole is as exact as before, not a voxel copy of one: the piece's own field is the only one at hand by then (the build's field is gone), and re-cutting is the same few lines either way. A piece still open, or a plate more than 1.5 times over its faces, is refused by the engine with the pieces named.
- **The plate's faces.** `GKOD_FIGURINE_PLATE_FACES` (600,000) is shared out after the dowels by piece size (volume to the 2/3 power), at least 8,000 and at most 150,000 a piece, so the plate is about 30 MB and the figure put together and pulled apart about 20 MB each. Dowels are meshed on a 0.25 mm grid (12,660 faces for a 4 mm dowel, not 87,000).
- **A thin stand comes off on its own.** TRELLIS.2 made the drawn sled a sheet 3 mm thick, 0.66% of the figure: under the old least piece (2% of the body) it could not be a piece at all, and the screen's rough costs (upright, or keeping the parent's pose) missed that it costs almost nothing lying on its side, so no cut ever freed the bird. The prop rule did not see it either (its straight runs are broken up). Now the least piece is 0.5%, and `stand_levels` finds where a thin stand meets the figure (the first layer at least 5 mm deep and twice as deep as anything below) and that level cut is always worked out exactly, glued where the posts have no room for a peg. A small curved loose piece may also shave up to 45% of its thickness to sit flat (the bird's third crest tip did not).

Results, the same code throughout (`cli.py prep --mode parts --height 95`, owner-only meshes, never training data):

| Mesh | Cuts (level mm, tilt) | Pieces | All closed and pass GKod's checks | Keel | Plate | Put together | Parts step, peak memory |
|---|---|---|---|---|---|---|---|
| TRELLIS.2 sample bird, real job through the bridge and the screen | 14.2 (the stand), 16.1 at 15°, 22.7 at 45°, 50.6 at 15°, 62.0 | 12: the sled sheet, 5 body pieces, 3 crest tips, 3 dowels | yes | 585 mm³ (521 of it under the sled sheet, which lies flat on a thin bed of fill: flagged) | 30.4 MB, 607,524 faces | 20.4 MB | 480 s in the job (generator 573 s); 829 s alone on a busy Mac, 2.5 GB |
| Hunyuan3D-2mini bird on the sled | 14, 23.2, 28, 67, all level | 16 | yes | 145 mm³, none flagged | 28.6 MB, 571,544 faces | 15.0 MB | 289 s, 3.5 GB |
| Hunyuan3D-2mini crayon chameleon | 41.6 at 30° | 5 | yes (both body pieces rebuilt at 0.3 mm) | 199 mm³, none flagged | 16.8 MB, 335,640 faces | 9.0 MB | 564 s, 2.8 GB |

The real job's screen: put together, pulled apart and the plate in the viewer, "Prints with no supports" from the site's own checks, the plate sliced in the browser in 11 s (about 6 h 51 min, 16.8 m of filament). The face box was the default (the front quarter of the head, by the side the picture's camera saw): the bird faces sideways in its picture, so the box sits on the side of the head where its eye is drawn, not round the beak (+x); no seam crossed it (the top cut is at 62 mm, under the head). Still open: the sled sheet's thin bed of fill (a generator's warped sheet does not lie flat), and a figure facing sideways may want `--face-box` round the beak.

None of the owner's paths are in the repository: everything comes from these environment variables, set in the shell that starts the bridge.

| Variable | What it is | Default |
|---|---|---|
| `FIGURINE_COMMAND` | The bridge's engine command (below) | none: figurine jobs are off |
| `FIGURINE_COMMAND_HUNYUAN` | The owner-only engine's command, the same kind as `FIGURINE_COMMAND` (for jobs that ask for `"engine": "hunyuan"`). Its generator settings differ from TRELLIS.2's, so give them in the command, for example `env GKOD_FIGURINE_GENERATOR=... GKOD_FIGURINE_UP=y GKOD_FIGURINE_FRONT=z '$GKOD/ml/.venv/bin/python' '$GKOD/ml/figurine/engine.py' --input {input} --output {output} --workdir {workdir} --views {views}` (the bridge runs `env` without a shell) | none: only `FIGURINE_COMMAND` runs |
| `GKOD_FIGURINE_GENERATOR` | The image-to-3D command, with `{image}` (the cut-out PNG) and `{mesh}` (where it writes the mesh); `{workdir}` may be used too. Used for every job with one picture | none: the engine exits with 2 |
| `GKOD_FIGURINE_GENERATOR_MV` | The multi-view command, used only for a job with extra views: `{image}` (the front cut-out), `{mesh}` and `{views}`, a word on its own that becomes one `label=cut-out` word per view (left, back, right order); `{workdir}` may be used too. It must write the same axes as `GKOD_FIGURINE_GENERATOR` (`GKOD_FIGURINE_UP` and `GKOD_FIGURINE_FRONT` apply to both) | none: a job with views exits with 2; jobs with one picture are not affected |
| `GKOD_FIGURINE_MESH_EXT` | The file type the generator writes: `stl`, `obj` or `3mf` | `stl` |
| `GKOD_FIGURINE_CUTOUT` | A cut-out command with `{image}` and `{cutout}`, for pictures without a clear background | rembg in the engine's own Python, if it is there |
| `GKOD_FIGURINE_MODE` | `plinth` (upright on a 3 mm oval plinth, for display), `flat` (laid in its best print pose) or `parts` (cut into pieces that each print with no supports, all on one plate; see [Support-free parts](#support-free-parts)) | `plinth` |
| `GKOD_FIGURINE_ORIENT` | `auto` or `upright` (flat mode only; a plinth is always upright) | `auto` |
| `GKOD_FIGURINE_UP` | Which axis of the generator's mesh points up: `auto`, `z`, `-z`, `y`, `-y`, `x`, `-x`. On a plinth it is the way the figure stands | `auto` |
| `GKOD_FIGURINE_FRONT` | Which axis of the generator's mesh faces the picture's camera: `keep`, or `z`, `-z`, `y`, `-y`, `x`, `-x` square to the up axis. It is turned to face the front view (-Y) | `keep` |
| `GKOD_FIGURINE_FACE_BOX` | Parts mode: where the face is, `x0,y0,z0,x1,y1,z1` in mm in the upright figure (base at z = 0, front facing -y); seams are kept off it. A box that is not six numbers with each 0 below its 1 is refused (exit 2) | none: the front quarter of the head |
| `GKOD_FIGURINE_HEIGHT` | Height in mm, the plinth included | `95` |
| `GKOD_FIGURINE_FACES` | About how many faces the mesh keeps (reduced before the base cut and the checks); `0` keeps every face | `300000` |
| `GKOD_FIGURINE_PLATE_FACES` | Parts mode: faces for the whole plate (`cli.py prep --plate-faces`), shared out by piece size after the dowels, so the plate, the figure put together and the one pulled apart each stay near 30 MB for the page's viewer and slicer; at least 50000. A piece the face reduction cannot bring to its share as one closed solid is rebuilt from its own distance field on a 0.3 mm grid (then 0.4, 0.5, 0.6), its joints cut again exactly; the report names any piece that still could not be (`over_share`, `open`) | `600000` |
| `GKOD_FIGURINE_INK` | `engrave` carves the picture's painted lines (eyes, lid lines, mouth) 0.4 mm into the mesh before the face reduction ([Painted lines](#painted-lines)); one to two minutes more per job, up to about 2.1 GB | `off` |
| `GKOD_FIGURINE_EXPECT_S` | Seconds the generator usually takes, for the estimate when it prints no progress | `150` |
| `GKOD_FIGURINE_TIMEOUT`, `GKOD_FIGURINE_MAX_MB` | The bridge's time limit and memory guard for the whole job (see Limits) | 900 s, 10240 MB |

`--mode`, `--orient`, `--height` and `--faces` on the engine's command line override the variables of the same name. `--views label=picture ...` gives the extra views (the bridge's `{views}`; nothing after it, or no `--views` at all, means one picture). The engine refuses (exit 2, before anything runs) an unknown or repeated label, more than three views, a view that is not there, or views without `GKOD_FIGURINE_GENERATOR_MV`.

### The engine command

Paths with spaces need quotes inside the variable; the bridge splits it like a shell would, but never runs a shell.

```sh
GKOD="/path/to/gkod"     # this checkout
export FIGURINE_COMMAND="'$GKOD/ml/.venv/bin/python' '$GKOD/ml/figurine/engine.py' --input {input} --output {output} --workdir {workdir} --views {views}"
```

Leave out `--views {views}` to keep figurine jobs to one picture (`/health` then says `"figurine_views": false`).

The ml virtualenv already has what the engine needs (numpy, scipy, Pillow, and fast-simplification for the face reduction, all pinned in `ml/requirements.txt`); the check step also needs Node 22.18 or later on the `PATH` (without it the report says the check was skipped).

### Generator option 1: Hunyuan3D-2mini (owner-only)

Set up by its own `SETUP.md`, outside this repository. Run its `scripts/gen.py` through a small wrapper script kept beside it (also outside this repository) that takes `{image}` and `{mesh}`:

```sh
export GKOD_FIGURINE_GENERATOR="'/path/to/engines/hunyuan-2mini.sh' {image} {mesh}"
export GKOD_FIGURINE_UP=y               # its meshes have Y up
export GKOD_FIGURINE_FRONT=z            # and face +Z, which with Y up already faces the front view
export GKOD_FIGURINE_TIMEOUT=1800       # 900 s can be too short when the GPU is shared (below)
```

The wrapper runs `gen.py --model-dir <Hunyuan3D-2mini> --image {image} --out {mesh} --steps 50 --octree 384 --chunks 8000 --q32 --stream-dit --floor 20 --resume`, and the first real job (10 Dec) showed why each of these is needed:

- It sets `DYLD_LIBRARY_PATH=/opt/homebrew/opt/expat/lib` itself (its Homebrew Python needs it for pyexpat). macOS drops `DYLD_*` variables when a protected program such as `/bin/bash` starts, so a value set only in the bridge's shell does not reach a Python started from a script.
- It passes `gen.py`'s `diffusion` bar on (the shape step; one tick per step, and real, since each step saves a checkpoint) but not its `decode r…` bars. On MPS the decoder only queues its work, so those bars all reach 100% within a second of the decode starting, and the real decode (about 2 minutes) comes after: passed on as they are, the page showed the surface step at 100% for the whole decode. Instead it turns `gen.py`'s decode log lines (`[dbg] coarse logits`, `[dbg] level r193`, `[dbg] level r385`, `[dbg] filled`, `[mem] decoded`) into a `decode: N%|` bar, which becomes the surface step.
- `gen.py` stops itself with exit code 3 when free memory falls under `--floor` percent, and exits with 4 when there is too little to start; run directly, either fails the job as `engine-failed`. The wrapper waits until there is room and runs it again with `--resume` from its own checkpoint (at most 3 runs). In the first real job the floor stopped the decode once beside another GPU job, and the wrapper resumed it about 2 minutes later.
- `gen.py` writes its checkpoints (`*.ckpt.pt`, `*.latents.pt`, `*.gen.json`) next to `{mesh}`, in the job's work folder, so they go with the job.
- Timings: the first real job through the bridge (a 1932 px JPEG of a clay bird on a sled, cut out by rembg, the GPU shared with a scoring job) took 386 s: cut-out 4 s, diffusion 170 s, decode 129 s, print-ready layer 76 s, check 8 s. With one stop for memory it took about 10 minutes. With the GPU free, 50 steps at octree 384 took 143 s and 2.2 GB of GPU memory.
- Its raw mesh is about 1.1 million faces (a 55 MB STL). The first job kept that count (a 54 MB STL, laid on the bird's head in flat mode). With the face reduction and the plinth default (the same picture, engine.py run directly, the GPU shared again) the job took 341 s: cut-out 6 s, diffusion 176 s, decode 129 s, print-ready layer 14 s instead of 76 s (the reduction itself 2.4 s), check 2.5 s. The result is a 15 MB STL (298,344 faces with the base and the plinth), 99.7 x 68.4 x 95 mm, the bird upright on its sled on a 68 x 95 mm oval plinth, as the picture shows it (the front view matches the picture). `gkod check`: closed, fits and sits flat pass; overhangs fail (4,398 mm², the biggest area the underside of the sled's seat about 22 mm up), so it prints with supports.

### Generator option 2: TRELLIS.2 (MLX port; MIT weights, preferred for anything public)

Run it through a wrapper script kept beside the Hunyuan one (outside this repository) that takes `{image}` and `{mesh}`:

```sh
export GKOD_FIGURINE_GENERATOR="'/path/to/engines/trellis2-512.sh' {image} {mesh}"
export GKOD_FIGURINE_UP=z               # the wrapper writes Z up
export GKOD_FIGURINE_FRONT=x            # and the side the picture shows facing +X
export TRELLIS_EXPECT_S=1300            # the wrapper's time estimate for the shape bar, with the GPU shared
export GKOD_FIGURINE_TIMEOUT=3000       # the first real job took 24.5 minutes, after up to 10 minutes' wait for room
```

- Do not point the engine at TRELLIS.2's own `run_one.sh` with `GKOD_FIGURINE_MESH_EXT=obj`. Its shape-only OBJ is the raw decoder mesh: the shape is good, but its faces are wound both ways and it is not closed (on one bench picture, 4 million faces in 71,000 pieces), so the print-ready layer refuses it ("the input is not a closed surface").
- The wrapper runs `run_one.sh` for the shape (512 pipeline, 8-bit, MLX cache capped at 256 MB for a shared GPU: `TRELLIS_CACHE_LIMIT_MB`, its default), then a watertight voxel remesh (512 cells along the longest side), then the bench clean-up (largest piece, holes closed, 300,000 faces, Z up, facing +X, 95 mm), and writes a closed STL (`GKOD_FIGURINE_MESH_EXT=stl`, the default).
- It prints its own progress: a `sampling` bar estimated from `TRELLIS_EXPECT_S` (default 720 s; TRELLIS.2 prints none), held at 95% until the shape is written, which becomes the shape step; then a `remesh` bar for the surface step (50% after the remesh, 100% after the clean-up). With the default, the first real job's shape bar sat at 95% for 10 minutes, hence 1300 when the GPU is shared.
- Like the Hunyuan wrapper, it waits (up to 10 minutes) for 40% free memory and 12 GB of free disk before it starts. `run_one.sh` also refuses while an MLX training job runs, and takes only an RGBA cut-out with real transparency (the engine always gives it one).
- First real job (10 Dec, 12:07, the same bird picture, engine.py run directly beside the run 10 scoring job, free memory 45% at the start and never under 19%): 1,465 s: cut-out 7 s, shape 1,293 s, remesh 81 s, the wrapper's clean-up 74 s, GKod's print-ready layer 7 s, check 3 s. The wrapper's mesh came in closed, in one piece and at 300,000 faces, so GKod's reduction had nothing to do. The result is a 15 MB STL (295,654 faces), 109.9 x 66.4 x 95 mm on a 107 x 66 mm oval plinth: the bird upright on its sled, smoother than Hunyuan's. `gkod check`: closed, fits and sits flat pass; overhangs fail (5,078 mm² in 148 areas, the biggest about 1,432 mm² at 25 to 46 mm: the underside of the body above the seat), so it prints with supports.
- That job ran with the front left as it was: its front view showed the bird from behind (the side view matched the picture). The same mesh made print-ready with `GKOD_FIGURINE_FRONT=x` faces the front view as the picture shows it, as Hunyuan's does, with the same checks.
- The wrapper's clean-up step uses pymeshlab (GPL-3) in the owner's lab Python, outside this repository. Before any public use, drop it: GKod's own print-ready layer now reduces the faces itself.

### Multi-view generator: Hunyuan3D-2mv-turbo for real extra views (owner-only)

Why a second variable and not a `{views}` placeholder in `GKOD_FIGURINE_GENERATOR`: one picture and several pictures need different models. With the front picture alone, 2mv-turbo scored 69.4 against 78.4 for 2mini (bench3d crayon), so a job with one picture must keep going to 2mini; only real extra views make 2mv worth running. With a separate `GKOD_FIGURINE_GENERATOR_MV`, a job without views never looks at it, so the single-picture command, its arguments and its output are byte for byte what they were, and each wrapper runs one model with fixed settings instead of one wrapper choosing a model by its argument count. A placeholder in the single command would also have made every existing `GKOD_FIGURINE_GENERATOR` either wrong for views or in need of a dispatching wrapper.

```sh
export GKOD_FIGURINE_GENERATOR_MV="'/path/to/engines/hunyuan-2mv.sh' {image} {mesh} {views}"
# with the 2mini settings above: GKOD_FIGURINE_UP=y, GKOD_FIGURINE_FRONT=z (2mv writes the same axes)
```

- The wrapper (outside this repository, beside the 2mini one) runs `gen.py --model-dir <Hunyuan3D-2mv-turbo> --cond-file <the 2mini weights> --view front={image} --view <label>=<cut-out> ... --steps 10 --octree 384 --chunks 4000 --q32 --chunk-attn --stream-dit --floor 20 --resume`: the bench3d sheet run's settings (only the turbo DiT and VAE were downloaded; its image encoder is byte-identical to 2mini's, so it is read from the 2mini file). `gen.py`'s image processor re-centres each view on white at 512 px itself.
- Same progress, waits and resume as the 2mini wrapper (`hy_progress.py`); it waits for 40% free memory (2mv peaks at about 3.4 GB of GPU memory) and 12 GB of disk.
- It refuses to run without at least one extra view (exit 64), so a misconfiguration cannot quietly send one picture to the weaker model.

- First real multi-view job (10 Dec 2026, 17:04, engine.py run directly with the 2mini settings plus `GKOD_FIGURINE_GENERATOR_MV` and `--views right=sheet_tside.png back=sheet_tback.png`, front `sheet_tfront.png`: the character sheet's turnaround, plinth default; GPU shared with the run 10 scoring job, free memory 46% at the start, lowest 26%). All three pictures were already cut out, so they were kept and only centred. Engine `STEP` lines (seconds since it started):

```
+  0.3 cutout 0     +  0.4 cutout 33    +  0.4 cutout 66    +  0.4 cutout 100   +  0.4 shape 0
+ 67.1 shape 10     (one tick per turbo step, every ~22 s)  +242.3 shape 100    +245.2 surface 0
+274.8 surface 12   +299.8 surface 27   +442.4 surface 85   +448.5 surface 100  +448.5 cleanup 0
+468.7 cleanup 100  +468.7 check 0      +476.2 check 100    exit 0
```

- `gen.py`: encode 13.3 s (four pictures), diffusion 220.1 s (10 steps), decode 203.7 s, peak 2.18 GB GPU, 2.61 GB RSS, in one run (no memory stop). result.json: `views.used` `["front", "back", "right"]`, generator `GKOD_FIGURINE_GENERATOR_MV`.
- A 44 MB STL (887,030 faces), 56.1 x 68.3 x 95 mm on a 37.5 x 45.2 mm oval plinth. `gkod check`: closed, fits and sits flat pass; overhangs fail (179 areas, the biggest about 1,265 mm² at 54 to 65 mm: under the head), so it needs supports. The front view faces the front picture with the same axes as 2mini (`UP=y`, `FRONT=z`).
- The face reduction was undone ("the result was not closed"), so every face was kept: fast-simplification at its default aggressiveness left 2 bad half-edges in about 900,000 faces. Run again by hand on the same raw mesh, `agg=5` or `agg=3` gives one closed piece at 300,000 faces (volume -0.006%). Not changed in this step.
- By eye, against the three pictures: the sitting pose, both hoop earrings, the necklace with its pendant, the casque crest and the lash fringes are there. The coiled tail shows on the right side as in the Side drawing, and the back is a smooth spine with the tail down the middle, both hoops and the necklace band, as in the Back drawing. Soft spots: the eyes are closed bumps (the pictures paint them), the lashes stick out sideways in a flat fringe, the head is wider than drawn in the front view, and the second earring's sun charm from the Side drawing is missing. Hunyuan3D-2mini from the single hero picture (a different pose, on a brush) guesses its back as a lumpy dome and its head as a thin rim.
- bench3d, scored on the sheet's five turnaround views (front, side, back, 3/4 front, 3/4 back): the raw mesh cleaned the way the bench's own 2mv row was (bench clean-up, no plinth) scores 72.7 / 58.4 / 63.2 / 62.0 / 63.4, mean **64.0**, against 64.2 for the same model run directly from the bench earlier (a re-run with the views re-centred by the engine first) and 48.4 for 2mini from one picture. The file as delivered (plinth, every face) scores a mean of 58.8: the bench does not expect a plinth, which costs silhouette and edge points, so compare engines on the 64.0.
- Outputs (owner-only, never training data): `projects/gkod/.gkod-out/figurine-e2e/sheet-2mv.stl`, `.json`, `.gen.json`, renders `sheet-2mv-iso.png` (overhangs marked), `-front.png`, `-right.png`, `-left.png`, `-back.png`, and `sheet-2mv-vs-2mini.png` (pictures / this run / 2mini from one picture). Bench rows: `hunyuan-2mv-gkod` and `hunyuan-2mv-gkod@plinth`.

### The cut-out

- A PNG with a clear background is used as it is (only cropped and centred).
- Otherwise, with rembg in the engine's own Python, it cuts the subject out with U2-Net. The ml virtualenv does not have rembg, so instead point `GKOD_FIGURINE_CUTOUT` at `ml/figurine/cutout.py` run by a Python that has it, such as the Hunyuan venv:

```sh
export U2NET_HOME="$HY/u2net"           # the folder that already holds u2net/u2net.onnx, so nothing is downloaded
export GKOD_FIGURINE_CUTOUT="'$HY/venv/bin/python' '$GKOD/ml/figurine/cutout.py' {image} {cutout}"
```

- With neither, a picture without a clear background fails at once with a plain message (exit 2).

Then start the bridge from the same shell (`bridge/.venv/bin/python -m gkod_bridge`). `GET /health` shows `"figurine_ready": true` once `FIGURINE_COMMAND`'s program is found.

### Licence notes

- **Hunyuan3D-2** (Tencent Hunyuan 3D 2.0 Community License): for the owner's own prints only. Not licensed in the EU, UK or South Korea. Its outputs must never train or improve any AI model, so Hunyuan meshes are never GKod training data. Never commit its weights or its meshes to this repository, and do not put it behind a public GKod service.
- **TRELLIS.2**: Microsoft's code and weights are MIT, and the MLX port (`mlx-spatial`) is MIT, so prefer it for anything public. Its bundle also carries Meta's DINOv3 image encoder, under the DINOv3 License (read its redistribution and trade-control terms before any public use).
- **The TRELLIS bundle's RMBG-2.0 (BRIA, CC BY-NC 4.0, non-commercial) must never run.** Always hand TRELLIS an RGBA cut-out (the engine always does) and never pass `--rmbg-root` (`run_one.sh` does not), so an opaque picture is refused instead of going through RMBG.
- **Cut-out**: rembg (MIT) with U2-Net (Apache-2.0).
- Whatever made it, a figurine mesh is never GKod training data.

## Not in this step

- Separate axes for the multi-view generator: `GKOD_FIGURINE_UP` and `GKOD_FIGURINE_FRONT` apply to both generators, so pair Hunyuan3D-2mv with Hunyuan3D-2mini (same axes), not with TRELLIS.2.
- A Server-Sent Events stream of the progress, in the shape `/run` uses; polling is enough for a job of minutes.
- Engine-specific error codes (such as "no subject found in the picture").
