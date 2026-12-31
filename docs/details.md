# GKod in detail

The long version of the [README](../README.md): every feature, how it was measured, and the limits.

Describe a part in words. GKod writes it as editable code, shows it in 3D, checks that it will print, and slices it for your printer, all in the browser.

The name is a short form of G-code, the file a 3D printer runs.

![A saved answer of GKod's own model opens with no download, two sizes change by slider, the print checks pass, and the part is sliced for a Kobra 2 Neo](demo.gif)

The built site, recorded by `npm run demo:video` at its real speed ([MP4](demo.mp4)): a battery organizer our own model wrote opens with no download, the socket columns and rows change by slider and recompile in the browser, the print checks pass, and it is sliced for the printer.

## Status

Updated 8 December 2026. The 12 build days are done, and the final test has been run once, so the model numbers below are final.

**Our own fine-tuned model is working.** On 400 test requests scored once at the end, it makes exactly the right part 27.3% of the time (the untrained model: 13.0%) and a part ready to print 86.8% of the time (untrained: 31.8%). On 200 real requests from Thingiverse, 64% of its answers are ready to print (untrained: 17%), but none is exactly the part asked for. The numbers and the method are under [The fine-tuned model](#the-fine-tuned-model). You can open 13 of its saved answers on the live site under "13 parts the GKod model made" in the maker, with no download and no server, and the home page shows six requests answered by both models.

What works today:

- **Make a part from words.** Type a request, such as "Phone stand, 80 mm wide", and our own fine-tuned model writes it as OpenSCAD code with named sizes. If the code does not compile, the compiler's error goes back once for a fix.
- **Our model runs in your browser.** The default engine, "GKod model (in this browser)", is an 8-bit copy of the fine-tuned model that runs on WebGPU (recent Chrome, Edge or Safari). It downloads once, about 1.9 GB, when you make your first part, and the browser keeps it for the next visit. Nothing you type leaves the computer. It reads words only.
- **Home page: what the training did.** The site opens on one request answered before and after training, side by side, then the locked test's two numbers (ready to print 31.8% → 86.8%, exactly right 13.0% → 27.3%). Chips show five more saved pairs. The six are practice requests picked to show the range of what goes wrong, not a random sample; `node scripts/saved-pairs.mjs` compiles and checks every saved answer with the site's own compiler and print checks and writes what came out (and the pictures) for the page, so the statuses shown are measured. Under "Try it yourself" a visitor types a request for the GKod model (about 1.9 GB, once), which opens in the maker, or picks "Compare with the untrained model": both browser models download (about 3.8 GB, once) and answer it one after the other, compiled and checked like the saved ones. "How it works" is closed until asked for: the data, the training, the test and the tools. Old links to `#/compare` still open the before and after screen, which also shows the saved answers in a browser without WebGPU.
- **The maker at `#/make`.** "Make a part" in the header opens it: the prompt, the examples and, closed at first, the model's saved answers. The part or figurine choice shows only where figurines can be made: on the owner's Mac, or with `?bridge` in the address.
- **Engine picker in the maker.** Above the prompt. A visitor sees one line, as there is one engine; on the owner's Mac the engines found there are offered as a choice.
- **Photo or sketch.** Claude Code on the owner's Mac reads a picture added to the request; it is shrunk in the browser before it is sent. The picture button shows only while Claude Code is the engine, as our own model reads words only (a picture of a character can go to the Figurine screen instead).
- **Change it by typing.** "Make it 10 mm wider" sends the current code back and makes a new version. Every version is listed, with the model that wrote it. Undo and Redo (or Ctrl+Z and Shift+Ctrl+Z) move between them.
- **Sizes.** A slider and a number box for each named size. The part recompiles as you change them.
- **On your device.** The code compiles in a Web Worker (10 second limit) and is shown in a 3D viewer that works with the mouse or the keyboard. The STL file can be downloaded.
- **Print checks.** After every compile, four checks run on the mesh in the same worker. They take about a millisecond for the examples and about 70 ms for a 160,000-triangle part:
  - the surface is closed, with no holes;
  - it fits the bed of the printer chosen in the Print panel (the Anycubic Kobra 2 Neo, 220 x 220 x 250 mm, until you choose another);
  - it sits flat on the bed;
  - nothing underneath leans more than 45 degrees from vertical over an area that would sag. An area counts only if it is at least 20 mm² and reaches more than 5 mm from a wall that holds it up, so small holes and short bridges pass. A wall that hangs from another overhang only holds with what is left of that overhang's 5 mm, so steps that each reach out a little cannot add up to a flat overhang. An area with nothing holding it up, such as the bottom of a piece floating in the air, fails at any size.

  The box beside the part says "Ready to print" or names what to fix, the viewer marks where it would sag, and "What we checked" lists every check with a word and an icon. The details are in [checks/](../checks/).
- **Fix it for me.** Sends our own instruction for each failed check (never model text) to the chosen engine as a change of the code on screen. The result is a new version, checked again; if it still fails, the page says so and keeps both versions. On a built-in example, the fix becomes a new part of your own. "Print with supports instead" is remembered on that version and is the same choice as "Print with supports" in the Print panel: the part is then sliced with supports, and the viewer keeps marking where they go.
- **Slice for your printer, in the browser.** The Print panel under the status box slices the part with the [Kiri:Moto](https://github.com/GridSpace/grid-apps) engine in a Web Worker (2 minute limit, with Stop) and offers the G-code file. Nothing is sent to a server.
  - Printers: Anycubic Kobra 2 Neo (the default), Anycubic Kobra 2, Creality Ender-3 V2, Creality Ender-3 S1 Plus, and "Other printer, 220 x 220 mm, Marlin". Bed sizes come from the makers' own firmware source. Start and end code come from Anycubic Slicer Next or Cura for that printer. Bambu Lab and Prusa printers are not offered: their makers' start code moves outside the bed or saves settings, which the safety check refuses.
  - Settings come from our code only, never from a model: PLA at 205 °C nozzle and 60 °C bed, Normal (0.2 mm layers) or Fine (0.12 mm), infill 10, 15, 20 or 30 %, supports on or off.
  - The print time is the slicer's estimate and is labelled so; at our deliberately slow speeds it runs long. Filament is shown in metres. Grams are not shown, because the flow is not calibrated yet.
  - **Every G-code file is checked before it can be downloaded:** every move inside the bed and above zero height, homing before the first move, no move across the bed or filament pushed before the position is known again after homing, temperatures inside the PLA ranges (heater lines may only use S, R and T0, so no presets or automatic temperature), only commands on an allow-list (nothing that saves settings or changes firmware), the extruder mode stated before the first extrusion, filament that matches the total the slicer states, and the part fan at half speed or more by layer 3. Lines are read the way Marlin reads them from an SD card: a lone carriage return ends a line, and control characters, non-ASCII text before a comment, numbers with exponents and lines over 95 characters fail. A file that fails is not offered.
  - No skirt is drawn (as in Anycubic's own Kobra 2 Neo profile), and the print checks measure a part against the space the slicer can use: the bed, less the room above the part for the nozzle to lift at the end. So a part that "fits your printer" is never refused by the slicer.
  - **One real print so far:** a 40 mm knob, on the owner's Kobra 2 Neo (31 December 2026). Its sizes have not been measured, and the 20 mm test cube is still to be printed.
- **Nothing to download for the examples.** Four built-in parts (phone stand, wall hook, cable clip and a 20 mm test cube) open at once, in any browser.
- **Tests, type checks and a build** run on every push, with a deploy to GitHub Pages from `main`. CI and the deploy also slice the examples, a cube, and a bar and a column as large as the print checks allow for every printer in the picker and check each file, and one Playwright test opens the test cube on the built site, slices it for the Kobra 2 Neo, downloads the file and checks it.

- **Claude Code on the owner's Mac.** A second engine, "Claude Code (on this Mac)", hands the request to Claude Code through a small local bridge. It only works on a computer where the bridge runs; see [below](#claude-code-engine-on-your-own-mac).
- **Our own model on the owner's Mac.** A third engine, "GKod model (on this Mac)", sends the request to the fine-tuned 1.5B model through the GKod API's `/make` (words only, no photos). It only works where the API and the model server run; see [api/README.md](../api/README.md#our-model-make). Small typed changes ("make it 10 mm wider") are answered in under a second by a [classic model](../ml/README.md#the-classic-ml-model-mltree-built-3-dec) with no language model in it, when it is sure of them.
- **Figurines from a picture, on the owner's Mac.** The Figurine screen turns a picture into a figurine with a stand, checks it and slices it. The 3D shape comes from an open image-to-3D model on the owner's Mac; see [Figurine mode](#figurine-mode).

Our model in the browser runs on your own computer, so your request stays there. Parts you make are kept in the browser tab that made them. Earlier versions offered Gemini with the visitor's own key; it did not work well enough and is gone. A key an earlier version saved in your browser is taken out on your next visit.

Not built yet: the slicer has no layer preview. The print checks do not yet look at wall thickness or compare the sizes with your words, and the size check measures the part as it is placed, without trying to turn it on the bed.

Four feasibility tests were done before the build started. Their code and measured results are in [spikes/](../spikes/).

## Figurine mode

The Figurine screen (`#/figurine`) turns one picture of a character into a figurine ready to print. The 3D shape comes from an open image-to-3D model that runs on the owner's Mac, through the [local bridge](../bridge/README.md#figurine-jobs-picture-to-mesh). No 3D model runs in the browser or on a server, so the public site shows the screen with the note "Figurines need the local engine".

![The Figurine screen: a picture of a clay bird on a sled and its settings, then the figurine TRELLIS.2 made from it on the owner's Mac, checked, made 120 mm tall and sliced with supports for a Kobra 2 Neo](figurine.gif)

Recorded on the built site by `e2e/demo/record-figurine.mjs` ([MP4](figurine.mp4), the whole run at real speed). The bridge's answers are replayed from a job that ran earlier: the mesh is what TRELLIS.2 and GKod's clean-up made from this picture on the owner's Mac, in the 24 minutes shown (beside another GPU job), so that wait is skipped. The viewer, the print checks, the new height and the slicer are the real site at its real speed; the GIF only cuts the minute of slicing.

**Engines.** Two open models, neither trained or changed by us:

- **TRELLIS.2** (Microsoft, MIT licence) is the public option and the default on any bridge that has it. It needs Meta's DINOv3 image model, whose own licence bans military and weapons use.
- **Hunyuan3D-2mini** (Tencent Hunyuan 3D 2.0 Community License) is used only on the owner's own Mac, for the owner's prints and demos; there the screen picks it first. Its licence leaves out the EU, the UK and South Korea, so the public site never offers it.

Licences and Tencent's notice are in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md). What either model makes is never used to train any model.

**What GKod's own code adds** to the raw mesh ([ml/figurine/](../ml/figurine/); the bridge side is in [docs/figurine-bridge.md](figurine-bridge.md)):

- **Clean-up:** the picture is cut out first; the mesh is kept as its largest closed piece, cut down to about 300,000 faces, stood upright and scaled to the chosen height.
- **Stand:** an oval plinth (the default) or a flat cut base.
- **Tip-over check:** the centre of mass must sit at least 3 mm inside the footprint, and the figure must lean at least 10 degrees before it tips. If not, the plinth is moved and widened.
- **Split into parts** (optional): the figure is cut into pieces that each print with no supports, joined by a peg with a key or by dowels, laid out on one plate, with the seams kept off the face. The screen shows it put together, pulled apart and on the plate, with assembly steps.
- **Carved lines** (optional, experimental): the picture's painted lines (eyelids, pupils, mouth) are carved 0.4 mm into the surface, so a one-colour print shows them.
- **Print checks and slicing:** the same four checks as for parts (closed, fits, flat, overhangs) run in the browser on the mesh that comes back, then the built-in slicer.

**Measured so far:**

- **True-3D test.** 12 held-out figures with real 3D models (CC BY 4.0 figures from Objaverse) were rendered as grey clay pictures. Each engine made a mesh from each picture with two seeds, and every mesh was compared with the real model in 3D, back included, on a 0 to 100 score. TRELLIS.2 averaged 83.8 and Hunyuan3D-2mini 81.0: TRELLIS.2 about 3 points ahead, better on 7 figures, worse on 3, level on 2. That is a borderline lead, not proof (sign test p = 0.34; a bootstrap 95% interval of +0.3 to +5.3 points, but a t interval that reaches 0). The pictures are renders of game models, not drawn character art. The test code and the meshes stay on the owner's Mac.
- **Time.** About 10 minutes a figure on the owner's MacBook (M4, 16 GB): about 6 with Hunyuan3D-2mini, 10 to 15 with TRELLIS.2. Splitting into parts adds 6 to 13 minutes.
- **Parts.** A TRELLIS.2 bird on a sled, made through the bridge and the screen, came out as 12 pieces that are each closed and pass GKod's checks with no supports; the plate slices in the browser to about 6 h 51 min. Two Hunyuan3D-2mini figures (the bird, and Chromi, a chameleon on a crayon) split into 16 and 5 pieces that all pass.

**Limits:**

- Fine details come out soft. Eyes, thin jewellery and small charms blur or go missing.
- The back is guessed, since one picture cannot show it.
- A figure in one piece needs supports under its overhangs. Only a split figure prints without them, and the bird's sled still needs a thin printed bed under it (the engine's report flags it).
- The split pieces pass GKod's checks, but no split figure has been printed and put together yet.

## Run it locally

Needs Node 22.18 or later.

```sh
npm ci
npm run fetch:openscad   # downloads the pinned OpenSCAD web build (about 3.4 MB) and checks its sha256
npm run fetch:kiri       # builds the Kiri:Moto engine from a pinned source commit (checks its sha256) into app/public/kiri/
npm run dev
```

Other commands: `npm test`, `npm run typecheck`, `npm run build`, `npm run e2e` (after a build), `npm run slice:printers` to slice the examples for every printer and check each file, `npm run check:gcode <file>` to check a G-code file, and `npm run licenses` to rebuild the third-party licence texts the site ships.

`npm test`, `npm run e2e` and `npm run slice:printers` run in Google Chrome, so Chrome must be installed (or run `npx playwright install chrome`).

Deploying needs one manual step first: in the repository settings, set Pages > Build and deployment > Source to "GitHub Actions". After that, the Pages workflow publishes every push to `main`.

## Use GKod's tools from an MCP client

The `mcp/` folder holds a small Python server that lets an MCP client compile parts, run the print checks and look at each part as a picture, with the same compiler and checks as the site. How to set it up and register it is in [mcp/README.md](../mcp/README.md). The `gkod` command it calls also works on its own; see [tools/](../tools/README.md).

## Backend

The `api/` folder holds the backend: a FastAPI service in front of the parts library, a PostgreSQL 17 database with pgvector that holds the parts the generator makes, with their code, requests and print-check results. It runs locally with Docker Compose, on 127.0.0.1 only:

```sh
npm run api:up                      # copies .env.example to .env if needed, then docker compose up
curl http://127.0.0.1:8000/health
npm run api:down
```

It loads the generator's `parts.jsonl` files (refusing any row that does not name the generator, version and commit that made it) and answers `/health`, `/parts`, `/parts/{id}` and `/stats`. `/search` finds the training parts closest in meaning to a request (bge-small embeddings stored in pgvector); the benchmark's search rows take their examples from it. `/make` passes the site's request to our fine-tuned model, and small typed changes to the classic model when it is sure of them. How to load parts, the endpoints and the tests are in [api/README.md](../api/README.md).

## Claude Code engine (on your own Mac)

GKod can also hand a request to **Claude Code** on your own Mac, so you type a prompt on the site exactly as with our own model and a Claude Code session there writes the part. The bridge in [bridge/](../bridge/README.md) runs `claude` headless with only GKod's MCP tools: it compiles the part, runs the print checks, looks at the picture and fixes what is wrong (at most 4 rounds), then sends the code back. The site then compiles it, checks it and makes a version, exactly as for any engine, so the answer is never trusted blindly. A typed change to a part Claude Code made continues the same Claude Code session.

It only works on the computer where the bridge runs, with your own Claude Code login and plan. For visitors without the bridge the site works as before, with our model in the browser.

Start it (needs Claude Code installed and logged in, and the MCP server set up as in [mcp/README.md](../mcp/README.md)):

```sh
python3.12 -m venv bridge/.venv
bridge/.venv/bin/python -m pip install -r bridge/requirements.txt -e bridge
bridge/.venv/bin/python -m gkod_bridge
```

It prints a **pairing code**. In GKod, choose **Claude Code (on this Mac)** in the engine picker in the maker ("Make a part"), above the prompt, then press Make and type the code; it is kept in memory unless you tick "Keep it until I close this tab", and "Forget code" removes it. The code is never saved on the device (see Privacy). On a page served from this computer (`npm run dev` or a preview), the maker finds the bridge on its own. On the public site, open it once as `https://shriyamgera.github.io/gkod/?bridge#/make` and press "Look for Claude Code on this Mac" under the engine picker. Visitors never see that button (without the bridge the option is simply not there), and Chrome asks before a public page may reach apps on your computer, so the site never looks on its own until the bridge has been found once in that browser. A job takes a minute or two, and the status line shows each step: writing, compiling, checking, looking at the picture, fixing.

**Privacy.** The bridge listens on 127.0.0.1 only, answers only the GKod site and your local dev servers, and needs the pairing code for everything but its health check. The bridge can only check a page's web address (its origin), not which site on it is calling, so **any page** on `https://shriyamgera.github.io` (every GitHub Pages site of this account) or on `localhost:5173` / `localhost:4173` (any Vite project on those ports) counts as GKod. The pairing code is the real lock, which is why the site keeps it only in memory or in the open tab, never in storage those other pages could read. Each job runs in its own temp folder outside the repository, with no shell, file or web tools, and with none of your Claude Code settings, memory or project instructions loaded. Your request, code and picture go only to your own Claude Code.

**Training.** Claude Code's output is shown to you only. It is never used to train the GKod model.

## What makes it different

Most "text to 3D" tools return a fixed mesh. If the hole is 2 mm too small, you start again.

GKod returns **OpenSCAD code with named sizes**. Saying "make it 10 mm wider" changes one number, and nothing else moves. The same code can be re-opened and edited later.

## How it works

```mermaid
flowchart LR
  you["Your request:<br>words, a sketch or a photo"] --> engine{"Engine"}
  engine -->|"default"| inbrowser["Our fine-tuned model<br>in your browser (WebGPU)"]
  engine -->|"owner's Mac"| api["GKod API (FastAPI)"]
  engine -->|"owner's Mac"| bridge["Claude Code bridge"]
  api --> lora["Our fine-tuned model<br>Qwen2.5-Coder-1.5B + LoRA (MLX)"]
  api --> edits["Classic model for small edits<br>(scikit-learn)"]
  api --- db[("PostgreSQL + pgvector<br>parts library")]
  inbrowser --> code["OpenSCAD code<br>with named sizes"]
  lora --> code
  edits --> code
  bridge --> code
  subgraph browser["In your browser"]
    wasm["OpenSCAD (WebAssembly)<br>in a Web Worker"]
    viewer["3D viewer and size sliders"]
    checks["Four print checks"]
    kiri["Kiri:Moto slicer"]
    gcode["G-code safety check"]
    out["G-code file for your printer"]
  end
  code --> wasm
  wasm --> viewer
  wasm --> checks
  checks --> kiri
  kiri --> gcode
  gcode --> out
```

1. **You describe the part.** Words, a sketch or a photo.
2. **A model writes OpenSCAD with named sizes.** The engine is picked in the maker (`#/make`):
   - **GKod model in this browser** (the default): our fine-tuned model on WebGPU, downloaded once. Words only.
   - **GKod model** (on the owner's Mac): our small open model, fine-tuned for this job on a laptop, behind the GKod API.
   - **Claude Code** (on the owner's Mac): through a local bridge, with only GKod's tools.
3. **The code compiles in your browser** and appears in a 3D viewer. You change it by typing, or with sliders.
4. **Print checks run on the shape**: closed shape, flat base, overhangs, fits the bed.
5. **The built-in slicer** makes the printer file, and every file is checked before it can be downloaded.

## The fine-tuned model

- **No model-written training examples.** A seeded generator builds every training part: it picks the features and sizes, writes the code, compiles it and runs the print checks on it. The request text for each part is put together by the same program, from short word lists. Every row records the generator commit and seed. How it works is in [datagen/](../datagen/README.md).
- **Training runs on a MacBook** (M4, 16 GB) with LoRA.
- **The model:** Qwen2.5-Coder-1.5B-Instruct with a LoRA adapter (rank 16, the last 16 layers), trained with Apple's MLX in about 6 hours per run. How to train and score it is in [ml/](../ml/README.md).
- **Results are measured, not claimed.** Every answer is scored by code. "Exactly right" is strict: it compiles, passes the four print checks, every stated size is right, and it overlaps the reference part by at least 99%. Which run counts was fixed by a rule written before any training ([ml/PICK_RULE.md](../ml/PICK_RULE.md)). A difference counts only if a paired McNemar test gives p < 0.05.
- **The final test (8 December, run once).** Two sets nothing had been scored on were opened once, after the pick was fixed: a test set of 400 requests from the same generator (300 new parts, 100 edits), and a real-world set of 200 Thingiverse Customizer parts by 172 people. Every row that had a dev row with the same settings was scored. Nothing was changed after.

| Test set, 400 requests, run once | Exactly right | New parts right (of 300) | Edits right (of 100) | Ready to print | Exactly right on dev |
|---|---|---|---|---|---|
| Untrained model, no examples | 13.0% | 0 | 52 | 31.8% | 10.2% |
| Untrained, 3 fixed examples | 16.0% | 3 | 61 | 66.5% | 12.5% |
| Untrained, 3 examples found by search (pgvector) | 22.0% | 27 | 61 | 80.0% | 17.5% |
| **Run 1 (the picked model)** | **27.3%** | 42 | 67 | **86.8%** | 24.5% |
| Run 1 with 3 examples found by search | 27.0% | 36 | 72 | 79.0% | 23.2% |
| A classic model, no language model | 17.5% | 37 | 33 | 84.5% | 15.5% |
| Run 1 and the classic model together, first version | 29.2% | 42 | 75 | 99.2% | 26.0% |
| **Run 1 and the classic model together, second version** | **32.5%** | 42 | 88 | 99.2% | 27.8% |

| Real-world set, 200 Thingiverse parts, run once | Ready to print | Compiles |
|---|---|---|
| Untrained model, no examples | 17.0% | 30.0% |
| Untrained, 3 fixed examples | 37.0% | 48.5% |
| Untrained, 3 examples found by search | 51.0% | 62.0% |
| **Run 1 (the picked model)** | **64.0%** | **76.0%** |
| Run 1 with 3 examples found by search | 43.0% | 50.0% |
| The classic model, and both pairs | 100%, 99.5%, 99.5% | 100% |

- **What the test says.** Run 1 beats every untrained setup by a real margin on both sets; against the best of them, examples found by search, it gains 35 requests and loses 14 on test (p = 0.004), and 50 and 24 on real parts (p = 0.003). Search adds nothing to the trained model, and on real parts it costs a lot (43% against 64%). Both pairs with the classic model beat run 1 alone by a real margin, all of it edits (the second: 21 gained, 0 lost, p < 0.0001). Every row scored 2 to 5 points higher on test than on dev, so compare rows within a set, not across sets. On real parts no row makes the exact part (0 of 200): the requests state no sizes and ask for parts outside the generator's families, so "ready to print" there means a part that prints came back, not the part asked for. The classic model's 100% is by construction: it always answers with a part it knows. Full tables: [ml/README.md](../ml/README.md#the-final-test-run-once-from-8-dec).
- **The dev set**, the same mix of 400 requests, is where runs were compared during the project, and the pick was made on it:

| Dev set, 400 requests | Exactly right | Ready to print | Compiles |
|---|---|---|---|
| Untrained model, no examples | 10.2% | 39.8% | 58.8% |
| Untrained, 3 fixed examples | 12.5% | 59.5% | 76.8% |
| Untrained, 3 examples found by search (pgvector) | 17.5% | 75.5% | 82.8% |
| **Run 1, plain LoRA (the picked model)** | **24.5%** | **82.5%** | **93.5%** |
| Run 2, more and rarer training data | 24.8% | 82.5% | 92.5% |
| Run 3, a second round on its own verified answers | 24.8% | 80.2% | 90.2% |
| Run 4, a short plan above the code | 22.0% | 84.0% | 91.2% |
| Run 1 with 3 examples found by search | 23.2% | 72.5% | 79.0% |
| A classic model, no language model (about 4 ms a part) | 15.5% | 84.8% | 84.8% |
| **Run 1 and the classic model together** | **27.8%** | 99.0% | 99.0% |

- **What the numbers say.** Training lifts every score, and search helps the untrained model (a real difference, p < 0.0001). Runs 2 and 3 tie with run 1, and run 4's plans did not help (10 fewer right parts, short of a real margin), so run 1 stays the pick. A fifth run that draws the outline first and then the whole part was level on new parts and worse at edits on a 50-request subset (8 right at its end, run 1 has 13), so it was not scored on all 400. All three runs sit near the most that guessing can reach on simple parts: a request leaves some sizes out, and guessing those as the usual value tops out at about 27%. None of them makes an exact part from a family it never trained on (0 of 100), which is where the next runs aim.
- **Is a language model needed for this?** We tested it. A classic model ([ml/tree](../ml/README.md#the-classic-ml-model-mltree-built-3-dec): logistic regressions that pick a structure, sizes or an edit, with our generator writing the code) ties the fine-tuned model on new parts of the kinds both trained on, and knows nothing else. It is better at reading edits ("make the holes 5 mm"). Together, with the classic model taking the edits it can make and the language model everything else, they get 27.8% against 24.5% for the language model alone (15 requests gained, 2 lost, p = 0.002). All of that gain is edits: 83 of 100 right against 71. This was the second version of the pair tried on the dev set, so the number could have leaned high; on the test set the gain held (32.5% against 27.3%, 21 gained and none lost). "Ready to print" is 99% because the pair swaps in a part that prints when the language model's does not, which does not make it the part you asked for.
- **Later runs, judged on practice sets.** Only one more look at the dev set is allowed before the final test, so later runs are judged on fresh requests the same generator makes from parts no training row came from: 1,600 practice requests and 400 practice edits.

| Practice sets | Right, of 1,600 requests | Right, of 400 edits | Stated sizes right (1,600) |
|---|---|---|---|
| Run 1 (the picked model) | 392 (24.5%) | 294 (73.5%) | 99.0% |
| Run 7, a second round on 2,352 fresh edits | 384 (24.0%) | **338 (84.5%)** | 95.8% |
| Run 8, run 7 with its count edits balanced | 393 (24.6%) | 316 (79.0%) | 97.0% |
| Run 9, run 1's recipe on a 2.7x bigger base model (Qwen3-4B) | 379 (23.7%) | 317 (79.2%) | 97.6% |

  - Run 7 is the first run whose own answers clearly improved: 48 edits gained and 4 lost against run 1 (p < 0.0001), most of them scalings. New parts stayed level, but it learned to make one hole where two were asked, so stated sizes fell. Run 8 balanced the examples behind that: it makes half as many wrong hole counts (29 against 53; run 1 makes 11) but gets fewer edits right than run 7, so run 7 stays the edit round's candidate.
  - Drawing step by step does not help: a run that writes the outline, then the body, then the whole part is level with run 1 (14 against 13 of 50 dev-curve requests).
  - More part families do not help unseen ones: small models trained on 4, 7 and 11 families made 8, 6 and 6 good parts out of 240 requests for 4 hidden families (no real difference), while run 1, which trained on those families, makes 138. A new family helps only its own requests.
  - A bigger base model does not help new parts. Run 9 is run 1's exact recipe and training rows on [Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) (an 8-bit copy, to fit in 16 GB of memory). The pass mark, written before training, was more right parts than run 1 on the 1,600 practice requests by a real margin; it made 379 against 392 (p = 0.31). It is better than run 1 at edits (317 against 294, p = 0.015), nearly all of it scalings, where every size is multiplied (37 of 50 against 14), but not as good as run 7. So the 1.5B model stays: as good on new parts, and faster.
  - A picture of the part does not help either. Given a plain picture of the exact right part next to the words, Gemini 3.1 Flash Lite made the same right parts out of 50 as from the words alone, and a small local model that reads pictures (Qwen3-VL-4B) matched the shape no better (overlap 0.278 against 0.256, p = 0.51). A picture made by an image model can only be worse than that one, so no picture-reading model is trained; on the site a picture is read only by Claude Code on the owner's Mac.
- **What is still weak.** Parts from families no training row has: on test, 7 of 100 are exactly right, all of them washers, which are close to the spacers it trained on; the other five families gave none. And real requests, which name no sizes and ask for parts outside the generator's families: no row makes the exact part.

## Built on

| Piece | Project | Licence | State |
|---|---|---|---|
| Part code | [OpenSCAD](https://openscad.org) compiled to WebAssembly | GPL-2.0-or-later | In use |
| Default engine | Our fine-tuned model in the browser: an 8-bit ONNX copy run by [ONNX Runtime Web](https://onnxruntime.ai/docs/tutorials/web/) on WebGPU | Apache-2.0 (base model), MIT (ONNX Runtime) | In use |
| Engine option on the owner's Mac | [Claude Code](https://docs.claude.com/en/docs/claude-code/overview), run headless by the local bridge with the owner's own login | Anthropic's terms | In use (owner only) |
| Local bridge | [FastAPI](https://fastapi.tiangolo.com) and [uvicorn](https://www.uvicorn.org) | MIT and BSD-3-Clause | In use (owner only) |
| 3D viewer | [three.js](https://threejs.org) with [react-three-fiber](https://github.com/pmndrs/react-three-fiber) | MIT | In use |
| Slicer | [Kiri:Moto](https://github.com/GridSpace/grid-apps) engine, built from a pinned commit | MIT | In use |
| Engine option on the owner's Mac | Our fine-tuned model: [Qwen2.5-Coder-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct) with our LoRA adapter, behind the GKod API | Apache-2.0 (base model) | In use (owner only) |
| Base-model test (6 Dec) | [Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507), the [mlx-community 8-bit copy](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-8bit) | Apache-2.0 | Training (on the Mac) |
| Training and the model server | [MLX LM](https://github.com/ml-explore/mlx-lm) | MIT | In use (on the Mac) |
| Search by meaning (API) | [fastembed](https://github.com/qdrant/fastembed) with [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5), [pgvector](https://github.com/pgvector/pgvector) in PostgreSQL | Apache-2.0, MIT, PostgreSQL | In use (local backend) |
| Figurine shape, public option | [TRELLIS.2](https://github.com/microsoft/TRELLIS.2) through the mlx-spatial port, with Meta's [DINOv3](https://github.com/facebookresearch/dinov3) | MIT; DINOv3 License | In use (owner's Mac) |
| Figurine shape, owner only | [Hunyuan3D-2mini](https://github.com/Tencent/Hunyuan3D-2) | Tencent Hunyuan 3D 2.0 Community License | In use (owner's Mac) |

The print checks are our own code, in [checks/](../checks/). The pieces that are in the site today are listed, with exact versions and source links, in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Limits

- Practical parts first: brackets, hooks, stands, boxes, clips. Moving parts such as hinges and threads come later.
- The built-in slicer gives a good first result. Its time and filament numbers are estimates and will not exactly match a desktop slicer.

## Licence

GKod is licensed under GPL-3.0-or-later; the text is in [LICENSE](../LICENSE). It uses this licence because the site ships a compiled copy of OpenSCAD, which is GPL software. Third-party software and fonts are listed in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) and on the site's Notices page.
