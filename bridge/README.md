# GKod bridge for Claude Code

A small local service that lets the GKod site hand a request to Claude Code on the owner's own Mac. The site sends the request to the bridge; the bridge runs `claude` headless with GKod's MCP tools, streams its progress back, and returns the OpenSCAD code. The site then compiles the code, runs the print checks and makes a version, exactly as it does for any engine, so nothing from Claude Code is trusted without being checked.

It is a Python 3.12 package (`gkod_bridge`, FastAPI and uvicorn). It runs natively, not in Docker, because it starts the owner's own `claude` command with the owner's own login.

## Start it

Needs Claude Code installed and logged in (run `claude` once in a terminal), and the [MCP server](../mcp/README.md) set up in `mcp/.venv`.

```sh
python3.12 -m venv bridge/.venv
bridge/.venv/bin/python -m pip install -r bridge/requirements.txt -e bridge
bridge/.venv/bin/python -m gkod_bridge
```

It prints the pairing code, whether Claude Code was found and is logged in, and where the GKod tools are. Leave it running; Ctrl+C stops it.

If making the virtualenv or running pip fails with `Symbol not found: _XML_SetAllocTrackerActivationThreshold`, put `DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib"` in front of those two commands, as for the MCP server.

Settings, all optional:

| Variable | What it does |
|---|---|
| `GKOD_CLAUDE` | Path of the `claude` command. Without it the bridge looks on the `PATH`, then in `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. |
| `GKOD_MCP_PYTHON` | The MCP server's Python. Default: `mcp/.venv/bin/python` in this checkout, or, in a linked git worktree without one, in the main checkout. |
| `GKOD_BRIDGE_WORK` | Where job folders go. Default: `gkod-bridge` in the system temp folder. A folder inside the repository is refused. |
| `GKOD_BRIDGE_PAIRING_FILE` | Where the pairing code is kept. Default: `bridge/.pairing` (git-ignored). |
| `FIGURINE_COMMAND` | The figurine engine's command line, with `{input}`, `{output}` and `{workdir}`, and `{views}` (a word on its own) if it takes extra views (see [Figurine jobs](#figurine-jobs-picture-to-mesh)). Without it, figurine jobs are refused. |
| `FIGURINE_COMMAND_HUNYUAN` | The owner-only figurine engine (Hunyuan3D-2), a command of the same kind, run for jobs that ask for `"engine": "hunyuan"`. `FIGURINE_COMMAND` is then the public engine (TRELLIS.2). |
| `GKOD_FIGURINE_TIMEOUT` | A figurine job's time limit in seconds. Default: 900. |
| `GKOD_FIGURINE_MAX_MB` | The most memory, in MB, the figurine engine's processes may hold together. Default: 10240. |

`--new-code` makes a new pairing code; pages that remembered the old one must pair again.

## Pairing and who may call it

- It listens on `127.0.0.1:8765` only, so nothing else on the network can reach it, and it refuses any `Host` other than `127.0.0.1:8765` or `localhost:8765` (no DNS rebinding).
- On first start it makes a random pairing code, such as `K7QX-M2PD-9HTR`, and keeps it in `bridge/.pairing` (owner-only file, git-ignored), so a restart keeps the same code. Every request except `GET /health` must send it in the `X-GKod-Pairing` header. Case, spaces and dashes do not matter.
- Pages may call it only from `https://shriyamgera.github.io` and the local dev and preview servers (`http://localhost:5173`, `http://localhost:4173`, `http://127.0.0.1:5173`, `http://127.0.0.1:4173`). Any other `Origin` gets 403. Preflights are answered, including Chrome's Private Network Access header (`Access-Control-Allow-Private-Network: true`).
- An origin is a whole web address, so every page on it passes this check: every GitHub Pages site on `shriyamgera.github.io`, and any project served on `localhost:5173` or `:4173`. The pairing code is what keeps them out. The site therefore keeps the code in memory, or with "Keep it until I close this tab" in that tab's `sessionStorage`, never in `localStorage`, which every page on the origin shares. Serving GKod from its own domain and allowing only that would narrow it further.

## What a job runs

`POST /run` with a JSON body: `kind` (`create`, `edit` or `repair`), and `prompt`, `instruction`, `code`, `error`, `request`, `image` (base64 JPEG or PNG, at most 4 MB, new parts only), `session_id` and `model` (`sonnet`, `opus`, `haiku`, `fable` or a full `claude-...` name) as that kind needs.

One job runs at a time; a second one gets 409. Each runs in a fresh folder in the system temp folder, outside the repository, as:

```
claude -p --input-format stream-json --output-format stream-json --verbose
  --system-prompt <GKod's prompt> --setting-sources ""
  --strict-mcp-config --mcp-config <only the GKod MCP server>
  --tools "" --allowedTools mcp__gkod__list_examples,...,mcp__gkod__preview_example
  --disallowedTools Bash,Edit,Write,Read,WebFetch,WebSearch,Task,Agent,...
  --permission-mode dontAsk [--model <model>] [--resume <session_id>]
```

- `--tools ""` switches off every built-in tool (no shell, files, web or agents), and the allow-list holds only GKod's five MCP tools. `dontAsk` refuses anything else without asking.
- `--setting-sources ""` loads none of the owner's settings files, so their memory, CLAUDE.md files, hooks and plugins stay out. The owner's normal login still works. (`--bare` would also skip them, but it only accepts an API key, not a Claude plan login.)
- The MCP server is started with `GKOD_OUT` set to the job folder's `out/`, so the code, STL files and pictures it makes stay in that job's folder, apart from other jobs, and are deleted with it. Nothing goes to the repository's `.gkod-out`.
- The request goes in on stdin as one stream-json message. A picture goes in as an image block in that message, so no file tool is needed.
- The system prompt is in [gkod_bridge/prompts.py](gkod_bridge/prompts.py): the site's own code rules (a test keeps them the same as `app/src/engine/prompts.ts`), the Kobra 2 Neo's 220 x 220 x 250 mm build space, and how to test: compile, check, look at the picture, fix, at most 4 rounds. The answer ends with one OpenSCAD code block and one "Assumptions:" line.
- An edit sends `session_id`, and the job runs `--resume` in the folder that session was made in, so the same Claude Code session continues. Only a session the bridge made itself (one listed in its `sessions.json`) is continued; any other id starts a new session, so a page can never continue another of the owner's Claude Code sessions. If the session is gone, a new one starts (the edit holds the whole current code, so nothing is lost) and the answer says `resumed: false`. Job folders older than 7 days are deleted when the bridge starts.
- The time limit is 300 seconds. When it runs out, when the page goes away or on `POST /stop`, the whole process group (claude, the MCP server and what it started) gets SIGTERM, then SIGKILL 3 seconds later.

The answer is a stream of Server-Sent Events:

- `progress` `{"step": ...}`: plain steps from the tool calls: "Writing the part", "Compiling", "Checking", "Looking at the picture", "Fixing" (a compile after a failed compile or check), "Looking at the examples", "Starting a new session".
- `final` `{"code", "assumptions", "session_id", "resumed", "model", "ms", "turns"}`.
- `error` `{"problem", "message"}`, with `problem` one of `claude-missing`, `tools-missing`, `tools-failed`, `not-logged-in`, `usage-limit`, `timeout`, `no-code`, `stopped`, `failed`, and a plain message.

A job never runs without GKod's tools, since Claude Code would then answer without compiling, checking or looking at the part. If the MCP server's Python is missing, the job is refused at once (`tools-missing`). If Claude Code's first line says the `gkod` server did not connect (`failed`, `needs-auth`, or not listed), the job is stopped there (`tools-failed`).

`GET /health` answers `{"ok", "bridge", "claude_found", "claude_version", "logged_in", "tools_found", "busy", "figurine_ready", "figurine_views", "figurine_busy", "figurine_engines"}`; `tools_found` says whether the MCP server's Python is there. Only the logged-in flag is read from `claude auth status`; nothing about the account is passed on.

## Figurine jobs (picture to mesh)

The back end of a future Figurine mode; the design is in [docs/figurine-bridge.md](../docs/figurine-bridge.md). The bridge has no model of its own: it runs the owner's engine command (`FIGURINE_COMMAND`, for example a Hunyuan3D-2mini or TRELLIS.2 script), without a shell, in the job's own folder in the work folder. GKod's own engine is [ml/figurine/engine.py](../ml/figurine/engine.py), which wraps the owner's image-to-3D model with the cut-out, the print-ready layer and GKod's checks; how to turn it on is in [the design note](../docs/figurine-bridge.md#how-to-turn-on-the-figurine-engine-on-the-owners-mac).

- `POST /figurine` with `{"image", "format"}` (a JPEG or PNG of at most 4 MB and 64 to 4096 px a side; `stl` or `glb`) answers 202 `{"job_id", ...}` at once. 409 while another figurine job runs (Claude Code jobs have their own slot), 503 without a usable engine.
- Optional `"views": [{"label", "image"}, ...]`: up to 3 real pictures of the same subject, labelled `left`, `back` or `right` (one each), checked like the main picture (the body may then be up to 24 MB). The bridge saves them in the job folder and puts one `label=path` word per view where `FIGURINE_COMMAND` has `{views}` (no word at all without views). `GET /health` says `figurine_views: true` when the engine's command has `{views}`; otherwise a job with views gets 503 `no-views`.
- Optional `"engine"` (`trellis` runs `FIGURINE_COMMAND`; `hunyuan` runs `FIGURINE_COMMAND_HUNYUAN`; left out, `hunyuan` when `FIGURINE_COMMAND_HUNYUAN` is set, for the owner's demos, else `trellis`), `"mode"` (`plinth`, `flat` or `parts`) and `"ink"` (`off` or `engrave`): the last two reach the engine as `GKOD_FIGURINE_MODE` and `GKOD_FIGURINE_INK` in its environment. `GET /health` lists the engines set up in `figurine_engines`, each with whether it takes views.
- A parts job (`"mode": "parts"`, with the figurine's `"height"` chosen before making) gets 1800 s more than its time limit; once done, `GET /figurine/{job_id}/result/assembled` and `.../exploded` give the figure put together and opened up, and its status carries `parts`, a summary of the pieces and joints read from the engine's report (plain names and words only).
- `GET /figurine/{job_id}` gives the state (`running`, `done`, `failed`, `cancelled`), the step and the progress. The engine reports progress with lines such as `STEP shape 40` on its standard output, for the steps `cutout`, `shape`, `surface`, `cleanup` and `check`.
- `GET /figurine/{job_id}/result` gives the mesh (binary, `model/stl` or `model/gltf-binary`), only once it is done and only as a plain file in the job's folder.
- `POST /figurine/{job_id}/cancel` stops it.

The page does not have to stay open while a job runs. A job is stopped (its whole process group) at the time limit, when its processes hold more than `GKOD_FIGURINE_MAX_MB`, on cancel and when the bridge stops. The page never names a file: job ids are 32 random hex characters and every path is the bridge's own. What the engine prints, other than the `STEP` lines, stays out of the answers; when a job fails, the end of its error output is printed in the bridge's terminal. A failed or cancelled job's folder is deleted at once, a finished one when the next job starts, an hour after it ended, or when the bridge starts or stops.

## Privacy and training

The request, the code and any picture go only to the owner's own Claude Code, under the owner's own plan. The bridge keeps no copy beyond the job folder (the request goes in on stdin, and the tools' files go in the folder's `out/`); Claude Code keeps its session as it does for any session. Claude Code's output is shown to the owner only. It is never used to train the GKod model: the training data comes only from GKod's own seeded generator.

## Tests

```sh
bridge/.venv/bin/python -m pip install -r bridge/requirements-dev.txt
bridge/.venv/bin/python -m pytest bridge
```

The tests start the bridge on a free port with a fake `claude` ([tests/fake_claude.py](tests/fake_claude.py)) that prints hand-written stream-json lines, records how it was started and calls no model. They cover pairing, CORS and the preflight, the Host check, bad requests and length limits, the body cap (also for a chunked body), progress steps, the code and Assumptions line, sessions (and that only the bridge's own are continued), each job's own `GKOD_OUT`, pictures, 409 when busy, stop, the time limit (killing a process that ignores SIGTERM, and its child), the page going away, missing or failed GKod tools, and each error message.

The figurine tests use a fake engine ([tests/fake_figurine.py](tests/fake_figurine.py)) that prints `STEP` lines and writes a small STL or GLB. They cover a job from start to mesh, progress, naming the engine and passing its settings, 409 when busy, bad pictures, extra views (passed one word each, left out when there are none, bad labels, too many, bad pictures, an engine without `{views}`, the 24 MB body), cancel, the time limit, the memory guard, engine failures, a missing engine, pairing and origins, and paths outside the job folder (malformed ids, an engine that leaves a link to another file). [tests/test_figurine_engine.py](tests/test_figurine_engine.py) runs a job through the real engine with a fake image-to-3D generator; it needs the ml virtualenv (`GKOD_ML_PYTHON`, or `ml/.venv` here or in the main checkout) and is skipped without it.

One test uses the real `claude`, the real GKod tools and the owner's plan, so it only runs when asked. It also checks that the tools' files end up in the job's own folder:

```sh
GKOD_REAL_CLAUDE=1 bridge/.venv/bin/python -m pytest bridge/tests/test_real.py
```
