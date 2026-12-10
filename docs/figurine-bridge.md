# Figurine jobs through the bridge (design note)

The back end of a future "Figurine" mode: the site sends a picture to the [bridge](../bridge/README.md) on the owner's Mac, the bridge runs an image-to-3D engine there, and the site fetches the mesh. This note covers only the bridge side. The website screen comes later, after a mockup is approved.

## Endpoints

All four need the pairing code, like `/run` and `/stop`. `GET /health` stays open and gains two fields.

| Method and path | What it does | Answer |
|---|---|---|
| `POST /figurine` | Starts a job from a picture | 202 `{"job_id", "state": "running", "status_url", "result_url"}` |
| `GET /figurine/{job_id}` | The job's state and progress, polled by the page | 200 status (below) |
| `GET /figurine/{job_id}/result` | The mesh, once the job is done | 200 binary STL (`model/stl`) or GLB (`model/gltf-binary`) |
| `POST /figurine/{job_id}/cancel` | Stops a running job | 200 `{"cancelled": true}`, or `false` if it had already ended |
| `GET /health` | As now, plus `figurine_ready` (an engine is set up and found) and `figurine_busy` | 200 |

Request body for `POST /figurine` (JSON, nothing else allowed):

```json
{ "image": "<base64 JPEG or PNG, or a data: URL of one>", "format": "stl" }
```

`format` is `stl` (default) or `glb`.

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
| 400 | `bad-request` | Not base64, not a JPEG or PNG, no size in the header, a side under 64 or over 4096 px, an unknown `format` or field |
| 413 | `bad-request` / `too-big` | The picture is over 4 MB / the body is over 8 MB |
| 409 | `busy` | A figurine job is already running |
| 409 | `not-ready` | The result is asked for before the job is done |
| 404 | `no-job` | Unknown, cleaned-up or malformed job id (a path that is not a job at all gets a plain 404) |
| 503 | `not-configured` | No engine is set up, or its command is not found |
| 401 / 403 | `pairing` / `origin` / `host` | As for every other bridge endpoint |

Problems a failed job can report: `engine-missing`, `engine-failed` (it exited with an error), `timeout`, `out-of-memory`, `no-output`, `bad-output` (not a real STL or GLB, too big, or not a plain file in the job folder).

## Job lifecycle

1. The page sends the picture. The bridge checks it (type, 4 MB, 64 to 4096 px a side), makes a job folder `figurine-<id>/` in its work folder (system temp, owner-only, never inside the repository), saves the picture there as `input.png` or `input.jpg`, starts the engine and answers 202 with the job id at once.
2. The engine prints progress lines on its standard output, one per update: `STEP <name> <pct>`, with `<name>` one of `cutout`, `shape`, `surface`, `cleanup`, `check` and `<pct>` 0 to 100. Other lines are ignored. The page polls `GET /figurine/{id}` (every second or two) and shows the steps.
3. The engine writes the mesh to the `{output}` path and exits with 0. Anything it left running in its process group is stopped then, so nothing can change the file afterwards. The bridge then checks the file: a plain file (not a link) inside the job folder, at most 256 MB, and a real binary or ASCII STL (the triangle count matches the size) or GLB (`glTF` header, version 2, the length matches). Then the state is `done`.
4. The page fetches `GET /figurine/{id}/result` and runs the site's own print checks on it, as it does for every part. Nothing the engine says is trusted without that.
5. A failed or cancelled job's folder is deleted at once. A finished one is kept until the next job starts, until an hour after it ended (checked whenever the page asks about a figurine job), or until the bridge starts or stops.

A job shows as ended only once its processes are gone and its folder is tidied, so a page that sees `done`, `failed` or `cancelled` may start the next job at once.

The job does not depend on the page staying open (unlike `/run`): a figurine takes minutes, so the page may poll, go away and come back. It still has the time limit and the memory guard.

## Limits

- One figurine job at a time; a second gets 409. It has its own slot apart from `/run`, because a Claude Code job runs its model in the cloud and barely loads the Mac, while a figurine job is heavy.
- Picture: JPEG or PNG, at most 4 MB, each side 64 to 4096 px (read from the file header, so a tiny file that claims a huge picture is refused before the engine sees it).
- Time: `GKOD_FIGURINE_TIMEOUT` seconds, default 900 (15 minutes). The 9 Dec trial of Hunyuan3D-2mini made one figurine in about 2.5 minutes on the M4; the first real job through the bridge, with the GPU shared, took 6.5 minutes, or about 10 with one stop for memory, so raise it when the GPU is shared.
- Memory guard: every second the bridge adds up the resident memory of the engine's whole process group (`ps`); over `GKOD_FIGURINE_MAX_MB` (default 10240, for a 16 GB Mac) the group is stopped and the job fails with `out-of-memory`. On Apple chips some memory the GPU uses may not show up there, so this is a backstop, not an exact limit.
- Stopping (cancel, timeout, memory, bridge shutdown) sends SIGTERM to the whole process group, then SIGKILL after 3 seconds, as for `/run`.
- Result file: at most 256 MB.

## Security

- Same guard as every bridge endpoint: `127.0.0.1` only, the `Host` check, the `Origin` allow-list, the pairing code on every path but `/health`, the 8 MB body cap.
- The page never names a file. Job ids are 32 random hex characters; anything else is answered 404 before any file is touched. Every path (picture, output, work folder) is chosen by the bridge inside the job folder.
- The result is served only from the job folder, only as a plain file whose real path is inside that folder, so an engine that leaves a link to another file gets `bad-output`, not that file.
- The engine runs without a shell: the command is split into words once, and the placeholders are filled in inside those words, so a path with spaces or quotes cannot add arguments. It runs in its own process group, in the job's `work/` folder.
- What the engine prints, other than the `STEP` lines, never reaches the page (it can hold paths and other details). The last 8 KB of its error output is kept in memory and printed in the bridge's terminal when a job fails, for the owner only.
- The picture stays in the job folder and is deleted with it.

## Which model runs

The bridge has no model of its own. The owner sets the engine as a command line:

```sh
FIGURINE_COMMAND='/path/to/hy3d/.venv/bin/python /path/to/hy3d/gkod_figurine.py --image {input} --out {output} --work {workdir}' \
  bridge/.venv/bin/python -m gkod_bridge
```

`{input}` (the picture), `{output}` (where the mesh goes; its extension says STL or GLB) and `{workdir}` (scratch space, deleted with the job) are filled in for each job. `{input}` and `{output}` are required. The script does the five steps its own way and prints the `STEP` lines. GKod has its own such script, `ml/figurine/engine.py`: see [How to turn on the figurine engine on the owner's Mac](#how-to-turn-on-the-figurine-engine-on-the-owners-mac). Any open model fits behind it:

| Engine | Runs on the M4? | Licence and what it means for GKod |
|---|---|---|
| Hunyuan3D-2mini (Tencent) | Yes, MPS fp16 (the 9 Dec trial) | Tencent Hunyuan 3D community licence: not licensed in the EU, UK or South Korea, and its outputs must not be used to train or improve any other AI model. Fine for the owner's own prints; not for a public GKod service. |
| TRELLIS.2 (Microsoft) | Not the official code (it needs an NVIDIA GPU); a community MLX port runs on Apple chips (reviewed 9 Dec, about 13 GB of disk) | The official code and weights are MIT. Check the port's own licence, and the licences of the official code's GPU dependencies, before relying on it. Preferred for anything public. |
| Cut-out | | BiRefNet (MIT) or rembg (MIT) with U2-Net (Apache-2.0). Not BRIA RMBG: its weights are non-commercial. |
| Clean-up | | GKod's own print-ready layer on numpy and scipy (BSD); the face reduction is fast-simplification (MIT, a wrapper of Fast-Quadric-Mesh-Simplification, MIT). Not pymeshlab (GPL). |

For a public version, prefer an MIT or Apache stack end to end. Whatever the engine, figurine meshes are never GKod training data: the training data comes only from GKod's own seeded generator.

## How to turn on the figurine engine on the owner's Mac

`ml/figurine/engine.py` is the glue between the bridge and an image-to-3D model the owner installs outside this repository. For each job it:

1. **cutout**: keeps a PNG that already has a clear background, or cuts the subject out (below); then crops it and centres it on a clear square 1.15 times its size.
2. **shape** and **surface**: runs the owner's generator command and turns its progress bars into `STEP` lines (a bar named like "diffusion" is the shape; one named like "decode", "volume" or "mesh" is the surface). A generator that prints no progress gets an estimate from the time taken, which stops at 90%.
3. **cleanup**: the print-ready layer (`ml/figurine/cli.py prep`): keeps the largest piece and brings it down to about 300,000 faces (below), then scales it to the height, cuts a flat base and stands it upright on a 3 mm oval plinth, the way the picture shows it (the default, for display). With `GKOD_FIGURINE_MODE=flat` it turns it instead to the steady pose with the least overhang (`--orient auto`): fewer supports, but it may lie on its head (the first real job laid the bird on its head with the sled in the air).
4. **check**: GKod's own checks (closed, fits the bed, sits flat, overhangs), through Node as `gkod check` runs them.

It writes the mesh to `{output}` (an STL as the print-ready layer made it, or a GLB by glTF's rules: metres, Y up) and a JSON report beside it (`result.json`: the cut-out, the generator's time, the print-ready layer's report, the check and any warnings). It prints only `STEP` lines. When a step fails it exits with 1 (2 when something is not set up) and writes the reason, with the generator's last lines, to its error output, which the bridge prints in its terminal for the owner. A print check that fails (overhangs, say) is a warning in the report, not a failure: the page runs its own checks anyway. A mesh that is not closed is a failure.

**Upright the way the picture shows it.** The plinth never turns the figure on its own: it stands it with the axis named by `GKOD_FIGURINE_UP` pointing up, so set that to the generator's up axis (Hunyuan3D-2: `y`; the TRELLIS.2 wrapper: `z`). `auto` guesses from the shape, which can stand a figure on its back. `GKOD_FIGURINE_FRONT` names the axis that faces the camera that took the picture; the engine turns the figure about its up axis so that side faces -Y, the front view (`gkod render --view front`; the site's viewer starts from the front right). Hunyuan3D-2's meshes face +Z, which with `UP=y` already faces the front view (`z`, or `keep`); the TRELLIS.2 wrapper's face +X (`x`): without it, the front view sees the figure from behind.

**Lighter meshes.** An image-to-3D model's raw mesh is often a million faces or more (Hunyuan3D-2mini: about 1.1 million, a 55 MB STL), too heavy for the page's viewer and slicer and far finer than a 0.4 mm nozzle prints. Right after cleaning, the print-ready layer brings it down to about `GKOD_FIGURINE_FACES` faces by quadric edge collapse (fast-simplification), which keeps the shape: on a real Hunyuan mesh (1,109,904 faces to 300,000) it took 2.4 s and changed the volume by 0.006%. The base cut, the plinth and every check come after it, so the checks run on the mesh that is delivered. If the result would not be one closed solid, or its volume moved by more than 1%, the reduction is undone, every face is kept and the report warns; the same happens, with a warning, when fast-simplification is not installed.

None of the owner's paths are in the repository: everything comes from these environment variables, set in the shell that starts the bridge.

| Variable | What it is | Default |
|---|---|---|
| `FIGURINE_COMMAND` | The bridge's engine command (below) | none: figurine jobs are off |
| `GKOD_FIGURINE_GENERATOR` | The image-to-3D command, with `{image}` (the cut-out PNG) and `{mesh}` (where it writes the mesh); `{workdir}` may be used too | none: the engine exits with 2 |
| `GKOD_FIGURINE_MESH_EXT` | The file type the generator writes: `stl`, `obj` or `3mf` | `stl` |
| `GKOD_FIGURINE_CUTOUT` | A cut-out command with `{image}` and `{cutout}`, for pictures without a clear background | rembg in the engine's own Python, if it is there |
| `GKOD_FIGURINE_MODE` | `plinth` (upright on a 3 mm oval plinth, for display) or `flat` (laid in its best print pose) | `plinth` |
| `GKOD_FIGURINE_ORIENT` | `auto` or `upright` (flat mode only; a plinth is always upright) | `auto` |
| `GKOD_FIGURINE_UP` | Which axis of the generator's mesh points up: `auto`, `z`, `-z`, `y`, `-y`, `x`, `-x`. On a plinth it is the way the figure stands | `auto` |
| `GKOD_FIGURINE_FRONT` | Which axis of the generator's mesh faces the picture's camera: `keep`, or `z`, `-z`, `y`, `-y`, `x`, `-x` square to the up axis. It is turned to face the front view (-Y) | `keep` |
| `GKOD_FIGURINE_HEIGHT` | Height in mm, the plinth included | `95` |
| `GKOD_FIGURINE_FACES` | About how many faces the mesh keeps (reduced before the base cut and the checks); `0` keeps every face | `300000` |
| `GKOD_FIGURINE_EXPECT_S` | Seconds the generator usually takes, for the estimate when it prints no progress | `150` |
| `GKOD_FIGURINE_TIMEOUT`, `GKOD_FIGURINE_MAX_MB` | The bridge's time limit and memory guard for the whole job (see Limits) | 900 s, 10240 MB |

`--mode`, `--orient`, `--height` and `--faces` on the engine's command line override the variables of the same name.

### The engine command

Paths with spaces need quotes inside the variable; the bridge splits it like a shell would, but never runs a shell.

```sh
GKOD="/path/to/gkod"     # this checkout
export FIGURINE_COMMAND="'$GKOD/ml/.venv/bin/python' '$GKOD/ml/figurine/engine.py' --input {input} --output {output} --workdir {workdir}"
```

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

- The website screen (needs an approved mockup first).
- A Server-Sent Events stream of the progress, in the shape `/run` uses; polling is enough for a job of minutes.
- Engine-specific error codes (such as "no subject found in the picture").
