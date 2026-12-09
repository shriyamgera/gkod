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
- Time: `GKOD_FIGURINE_TIMEOUT` seconds, default 900 (15 minutes). The 9 Dec trial of Hunyuan3D-2mini made one figurine in about 2.5 minutes on the M4.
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

`{input}` (the picture), `{output}` (where the mesh goes; its extension says STL or GLB) and `{workdir}` (scratch space, deleted with the job) are filled in for each job. `{input}` and `{output}` are required. The script does the five steps its own way and prints the `STEP` lines. Any open model fits behind it:

| Engine | Runs on the M4? | Licence and what it means for GKod |
|---|---|---|
| Hunyuan3D-2mini (Tencent) | Yes, MPS fp16 (the 9 Dec trial) | Tencent Hunyuan 3D community licence: not licensed in the EU, UK or South Korea, and its outputs must not be used to train or improve any other AI model. Fine for the owner's own prints; not for a public GKod service. |
| TRELLIS.2 (Microsoft) | Not the official code (it needs an NVIDIA GPU); a community MLX port runs on Apple chips (reviewed 9 Dec, about 13 GB of disk) | The official code and weights are MIT. Check the port's own licence, and the licences of the official code's GPU dependencies, before relying on it. Preferred for anything public. |
| Cut-out | | BiRefNet (MIT) or rembg (MIT) with U2-Net (Apache-2.0). Not BRIA RMBG: its weights are non-commercial. |
| Clean-up | | trimesh (MIT), manifold3d (Apache-2.0). |

For a public version, prefer an MIT or Apache stack end to end. Whatever the engine, figurine meshes are never GKod training data: the training data comes only from GKod's own seeded generator.

## Not in this step

- The website screen (needs an approved mockup first).
- A Server-Sent Events stream of the progress, in the shape `/run` uses; polling is enough for a job of minutes.
- Engine-specific error codes (such as "no subject found in the picture").
