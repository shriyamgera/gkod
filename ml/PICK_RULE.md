# How checkpoints and the final model are picked

Written on 28 Nov 2026, before any training run. The rule below does not change once the first dev look is made
(git history shows it). Only the log table at the end grows.

Changed on 28 Nov, still before any dev look, after a review: dev-curve's prompts (below); what a tie is in steps 2
and 3; step 3 compared on the full-dev prompts outside dev-curve; the score pinned to a scorer commit; the end-of-run
check on the saturation point; and what a pipeline check is.

## Sets

- **dev-curve:** the 50 dev prompts listed in `ml/bench/subsets/dev-curve.json` with the dev files' sha256, picked by
  the seeded rule written there and in `ml/README.md` ("Learning curve"): 13 tier 1, 12 tier 2, 12 tier 3 and 13
  edits, spread over families and edit kinds. The same 50 for every checkpoint of every run. Used only for learning
  curves. (Changed on 28 Nov, before any dev look: the first 50 in the benchmark's order, the rule first written here,
  had only 5 tier 2 prompts.)
- **full dev:** all 400 dev prompts (300 create, 100 edit). Used for picking.
- **test:** closed until the end (see below).
- The validation loss (100 train rows) and the everyday requests are reported. They never pick anything.

## Score and ties

- The score is `right_part`: how many prompts get the right part, as the benchmark (`ml/bench`) scores it at scorer
  commit `55fe896` (28 Nov). An answer is the right part when it compiles, passes all four print checks (Anycubic
  Kobra 2 Neo bed, 45 degree overhangs), passes every measured stated fact (overall sizes on the mesh, hole counts by
  genus, and for a create its stated sizes in mm read from its named sizes), overlaps the reference part by at least
  0.99 (`RIGHT_PART_IOU`: voxel intersection over union, best of 24 turns, both parts compiled with `$fn = 48`), has as
  many separate pieces and as many through holes as the reference, and, for an edit, has the right size block.
- The scorer is `score.py`, `voxel.py`, `mesh.py`, `stl.py`, `extract.py` and `ceiling.py` in `ml/bench/gkod_bench`,
  and the site code they call (`tools/src`, `app/src/scad`, `checks/src`). Any later change to it is written in the log
  below, with its date and commit, before a number it gives is used, and every row compared after it is scored again
  (`gkod_bench rescore`). Rows scored by different scorers are never compared.
- A difference between two rows is real only when the exact McNemar test on the prompts both answered
  (`gkod_bench compare`) gives p < 0.05. Anything else is a tie in this sense. Steps 2 and 3 below say which tie they
  mean.

## A run's checkpoint

1. Every checkpoint is kept and scored once on dev-curve, for the learning curve.
2. At most two checkpoints of a run go to full dev: the last one, and the one with the most right parts on dev-curve
   if that is another one. A tie here is the same count: of the checkpoints tied for the most, the later one goes,
   together with the last. When the last is one of them, only the last goes.
3. The run's checkpoint is the one with more right parts on the 350 full-dev prompts that are not in dev-curve; the
   same count goes to the later checkpoint (the last). The other checkpoint was chosen for its dev-curve count, so its
   dev-curve prompts would carry that luck into the comparison; they are left out of it.

The validation loss never picks a checkpoint. night-run's `best.json` is only a note.

## The final model

1. The candidates are the runs' checkpoints.
2. Simpler first, fixed now: (1) Insurance-first, plain LoRA on v1 rows; (2) Data-first, which adds generator
   data; (3) Plan-first, which adds a plan to every answer; (4) Self-check, a second round on the model's own
   verified answers. A combination is less simple than each method in it. Between two combinations, fewer methods is
   simpler, then the one whose most complex method is simpler. Between two runs of one method, fewer training rows is
   simpler, then the earlier run.
3. Let B be the candidate with the most right parts on full dev (an exact tie goes to the simpler one). The final model
   is the simplest candidate that B does not beat by a real margin. So a more complex method wins only by a real
   margin.

## Dev looks allowed

- dev-curve: one look per checkpoint.
- full dev: at most 2 per run, and at most 12 in all before the test run. The limit is not raised.
- Every look is written in the log below before its numbers are used.
- A pipeline check is not a dev look: checkpoints that can never be candidates (a smoke or probe run's) scored on at
  most 5 dev-curve prompts to check that the code works, with numbers never compared with a candidate or used to
  choose anything. It is still logged, as a pipeline check.
- Dev rows never go into training. Reading dev failures to find kinds of mistakes is allowed; the fixes are general
  (row mix, settings, generator features), never copies of dev parts.

## The test split

- It is read once, at the end, with `--final`: the final model plus the baselines. The baselines are the untrained
  model zero-shot and with 3 examples, and any comparison row from the plan (RAG, Gemini, Claude Code with tools) that
  already has a full dev row with the same settings. No other row.
- Test numbers never change the pick, and nothing is trained or tuned after them.
- A test run that stops part way (a crash, the power) carries on with the same rows. It is not started again with
  changes.

## Curves

- The learning curve of a run is its dev-curve score at every checkpoint, with intervals, next to its validation
  loss. The saturation point is the earliest checkpoint that no later checkpoint beats by a real margin, except that
  the run is "not saturated within this run" when that checkpoint is among the last 3 scored (too few later points to
  test it), when the last checkpoint has more right parts than every earlier one, or when the last half of the points
  still rise (Cochran-Armitage trend test, one-sided p < 0.05). It describes the run; it does not pick. `gkod_bench
  curve` writes it, and next to it a second reading (the interval rule in `ml/README.md`), which does not pick either.
- Data-size runs (for example 1,000, 2,000, 4,000 and 8,000 rows) are scored on dev-curve. One goes to full dev only
  as a candidate, inside the limits above.

## Log of dev looks

| Date | Run | Checkpoint (step) | Set | Right parts | Scorer commit | Note |
|---|---|---|---|---|---|---|
| 28 Nov | run1-smoke (480 rows, 60 steps; not a candidate) | 20, 40, 60 | 5 dev-curve prompts (`results/smoke/subsets/smoke5.json`) | 1, 1, 2 of 5 | `95ae2c6` | Pipeline check, logged after it was made. |
| 29 Nov | Engine test, not a training run: Gemini `gemini-3.1-flash-lite` (thinking low, temperature 0, seed 0), A text only, C text + a plain picture of the reference part (iso), C2 the same with two pictures (iso, side) | none | the 50 dev create prompts of `ml/bench/subsets/picture-test.json` (none of them in dev-curve) | A 6 of 50, C 6 of 50 (the same 6), C2 8 of 49 (1 prompt got no answer within the 90 s limit) | `55fe896` (unchanged: the 29 Nov `tools/src` changes, `d492115` and `41109af`, touch only the renderer and the prompt job, not compiling or the checks) | Engine test (does a picture of the part raise right part?), logged before it was run. C vs A: 0 only-C, 0 only-A (p 1); C2 vs A: 2 and 0 (p 0.5). Not a checkpoint pick, not a candidate, picks nothing; dev-curve is not used. |
| 29 Nov | run1-insurance (5,592 rows, 699 steps) | 50, 100, ..., 650, 699 (14) | dev-curve | 8, 10, 10, 11, 13, 14, 9, 14, 14, 14, 12, 14, 14, 13 of 50 (step 0: 7) | `b3e561c` (scoring unchanged since `55fe896`; step 0 is the untrained row, `e67b943`) | Learning curve, one look per checkpoint, logged after it was made (the counts were shown to the owner as they came and used for nothing else). Stops rising: paired rule step 100, interval rule step 50; the last half is not rising (p 0.26). |
| 29 Nov | run1-insurance | 699 and 650 | full dev | 699: 98 of 400 (24.5%); 650: 95 of 400 (23.8%). On the 350 outside dev-curve: 699 85, 650 81 (only 699 4, only 650 0, McNemar p 0.125) | the row records it (scoring unchanged since `55fe896`) | The run's two full-dev looks, by rule 2: the last (699) and the best on dev-curve (14 of 50 at 300, 400, 450, 500, 600 and 650; the later, 650). Logged before they were run. By rule 3 the run's checkpoint is **699** (more right parts on the 350; it is also the later one). Rows `full-dev-run1-insurance-s0000699` and `-s0000650`. |
| 29 Nov | Scorer change, not a dev look | none | none | none | `74c3bb3` (`score.py`, `summary.py`, `compare.py`, `cli.py`) | `good_part` added as a reported score beside `right_part`: right part's checks with the shape overlap at 0.9 for creates (edits: right part). It never picks a checkpoint or the final model. 0.9 was first used on the owner's dashboard after run 1's dev-curve looks, so it describes only. `right_part` is unchanged: on all 2,599 saved dev records it gives the same verdict as before, so rows scored before and after still compare. Logged before any number it gives is used in a write-up. |
| 29 Nov | Scorer change, not a dev look | none | none | none | `960deed` (`score.py`, `summary.py`, `compare.py`, `cli.py`, `data.py`, `run.py`) | `printable_part` added as a reported score: compiles, passes the four print checks, has at least one named size. It never picks a checkpoint or the final model; it is the headline only for the real-world set (`--split real`, final run only), whose requests state no sizes. The same commit adds that set as a closed split with no guess ceiling. `right_part` and `good_part` are untouched (`score.py` only gains lines), so every earlier verdict stands; summaries of the earlier rows were written again and give the same right part (run 1 step 699 24.5%, untrained 10.2%). |
| 29 Nov | run2-data (5,584 rows, 698 steps; stopped by the disk guard at step 673 and resumed from the step 650 checkpoint with its optimizer state, same row order) | 50, 100, ..., 650, 698 (14) | dev-curve | 9, 10, 9, 10, 12, 13, 13, 12, 12, 13, 12, 12, 12, 13 of 50 (step 0: 7) | scoring unchanged since `55fe896` | Learning curve, one look per checkpoint, logged before it was made. Stops rising: paired rule step 50, interval rule step 0; the last half is not rising (p 0.51). |
| 29 Nov | run2-data | 698 | full dev | 99 of 400 (24.8%; creates 32 of 300, edits 67 of 100). Against run 1's step 699 (98 of 400): on all 400 only run 1 10, only run 2 11 (p 1); on the 350 outside dev-curve run 1 85, run 2 86 (only run 1 8, only run 2 9, McNemar p 1.0) | scoring unchanged since `55fe896` | **Result by rule 3: no real margin, so the final model stays the simpler candidate, run 1 (Insurance-first) step 699.** Good part (reported only, never picks): run 1 44.2%, run 2 41.0% (only run 1 25, only run 2 12, p 0.047). Ran 23:54 to 03:02, sharing the GPU with the rag row until 01:55; its 50 dev-curve answers are identical, character for character, to the curve's step-698 answers made alone. The run's full-dev look by rule 2: the last checkpoint (698) is also the best on dev-curve (13 of 50 at 300, 350, 500 and 698; the later, 698), so the run has one full-dev look, not two. Logged before it was run. Then rule 3: run 1's step 699 against run 2's step 698 on the 350 full-dev prompts outside dev-curve; the final model is the simpler one (run 1, Insurance-first) unless run 2 beats it by a real margin (McNemar p < 0.05). Row `full-dev-run2-data-s0000698`. |
| 29 Nov | Comparison row, not a training run and never a candidate: the untrained model with 3 examples found by search for each create (`--shots 3 --rag 3`, edits keep the fixed examples) | none | full dev | 70 of 400 (17.5%; creates 24 of 300, edits 46 of 100). Against the fixed 3-example row (12.5%; creates 4 of 300): only RAG 22, only fixed 2, McNemar p 0.00004 | scoring unchanged since `55fe896` | Compared only with the fixed 3-example row (same model, same settings). Logged before it was made. Ran 23:07 to 01:55; from 23:54 it shared the GPU with run 2's full-dev look, so its seconds per prompt are not comparable (greedy answers are unchanged). |
| 30 Nov | run3-selfcheck (self-check round: 2,000 rows, 250 steps, from run 1's step 699; 452 of its own verified practice answers, 1,148 generator rows, 400 v1 edits; no dev or test row) | 25, 50, ..., 250 (10) | dev-curve | 13, 15, 12, 13, 15, 15, 16, 15, 16, 17 of 50 (step 0, run 1's step 699: 13) | scoring unchanged since `55fe896` | Learning curve, one look per checkpoint, logged before it was made. Step 0 is run 1's step-699 dev-curve row, not the untrained model. Not saturated within the run (the last point has the most right parts). At step 250 against run 1's step 699 on these 50: only run 1 0, only run 3 4. |
| 30 Nov | run3-selfcheck | 250 | full dev | 99 of 400 (24.8%; creates 28 of 300, edits 71 of 100). Against run 1's step 699 (98 of 400): on all 400 only run 1 14, only run 3 15 (p 1); on the 350 outside dev-curve run 1 85, run 3 82 (only run 1 14, only run 3 11, McNemar p 0.69) | scoring unchanged since `55fe896` | **Result by rule 3: no real margin, so the final model stays run 1 (Insurance-first) step 699.** Its dev-curve lead (17 against 13 of 50) does not hold on the other 350 prompts: the luck of the 50 that rule 3 leaves out. Good part (reported only): run 1 44.2%, run 3 41.8% (p 0.21); compiles 93.5% against 90.2% (p 0.047). Ran 16:00 to 18:17. The run's full-dev look by rule 2: the last checkpoint (250) is also the best on dev-curve (17 of 50), so one look. Logged before it was run. Then rule 3 against run 1's step 699 on the 350 full-dev prompts outside dev-curve; as the most complex method so far, run 3 is the final model only if it beats run 1 by a real margin (McNemar p < 0.05). Row `full-dev-run3-selfcheck-s0000250`. |
| 30 Nov | Comparison row, not a training run and never a candidate: run 1's step 699 with 3 examples found by search for each create (`--shots 3 --rag 3`, edits keep the fixed examples) | none | full dev | 93 of 400 (23.2%; creates 25 of 300, edits 68 of 100). Against run 1 alone (98): only run 1 19, only with search 14, McNemar p 0.49 | scoring unchanged since `55fe896` | **No gain for the trained model**: right part a tie, and it compiles less (79.0% against 93.5%, p < 0.0001) and has fewer good parts (34.8% against 44.2%, p < 0.0001); never-seen families 1 of 100. Run 1 learned to answer without examples, so examples in the prompt pull it off its trained format. Ran 18:19 to 20:43. Does search help the trained model as it helped the untrained one (12.5% to 17.5%, and the only never-seen family parts, 3 of 100)? Compared with run 1's own full-dev row (same adapter, no examples). It picks nothing; the final model is still chosen from the runs' checkpoints. Logged before it is made. |
| 30 Nov | size-1k and size-2k (data-size curve: run 1's config at 1,000 and 2,000 rows, the start of each of run 1's groups; same validation rows) | every checkpoint (1k: 50, 100, 125; 2k: 50, ..., 250) | dev-curve | size-1k: 8, 9, 10 of 50; size-2k: 10, 10, 10, 11, 11 of 50 (step 0, untrained: 7; run 1 at 5,600 rows ends at 13) | scoring unchanged since `55fe896` | Learning curves, one look per checkpoint, logged before they were made. With run 1 (5,600 rows) they show where more rows stop helping: 7 → 10 → 11 → 13 of 50 at 0, 1,000, 2,000 and 5,600 rows, each step smaller. Not candidates unless one is sent to full dev as one (it would be logged here first). |
| 1 Dec | run4-plan (Plan-first: run 1's 5,592 rows in the same order and its settings; the 4,423 training creates answer with a two-line plan above the code, proved the same part) | 50, 100, ..., 699 (14) | dev-curve | 8, 10, 9, 12, 12, 13, 12, 11, 12, 13, 12, 12, 12, 11 of 50 (step 0: 7) | scoring unchanged since `55fe896` | Learning curve, one look per checkpoint, logged before it was made. Run 1 is its matched run without plans (its curve peaked at 14). Stops rising: paired rule step 50, interval rule step 0. |
| 1 Dec | run4-plan | 699 and 500 | full dev | 699: 88 of 400 (22.0%); 500: 89 of 400 (22.2%). On the 350 outside dev-curve: 699 77, 500 76 (only 699 8, only 500 7, p 1). Run 4's checkpoint (699) against run 1's step 699: on the 350, run 1 85, run 4 77 (only run 1 13, only run 4 5, p 0.096); on all 400, 98 against 88 (only run 1 16, only run 4 6, p 0.052) | scoring unchanged since `55fe896` | **By rule 3 run 4's checkpoint is 699; it does not beat run 1, so the final model stays run 1 step 699.** Plans did not help: against its matched run without plans, run 4 is 10 right parts lower on all 400 (creates 22 against 27, edits 66 against 71), short of a real margin. Ran 11:45 to 16:13. The run's two full-dev looks by rule 2: the last (699) and the best on dev-curve (13 of 50 at 300 and 500; the later, 500). Logged before they were run (one after the other). Then rule 3 picks the run's checkpoint on the 350 prompts outside dev-curve, and that checkpoint is compared with run 1's step 699 (the matched run without plans). Rows `full-dev-run4-plan-s0000699` and `-s0000500`. Full-dev looks after these: 8 of 12. |
| 1 Dec | Comparison rows on dev-curve, not training runs and never candidates: Claude Code (headless, GKod MCP tools only, zero-shot), Gemini `gemini-3.1-flash-lite` and Gemini `gemini-3-flash-preview` (both zero-shot, the site's prompt; Gemini 3 Flash answered 18 a day on the free tier, 29 Nov to 1 Dec) | none | dev-curve (50) | Claude Code 15, Gemini 3.1 Flash Lite 13, Gemini 3 Flash 14 of 50; never-seen families 0 of 12 for all three. Against run 1's step 699 on the same 50 (13): Claude Code only 3 / only run 1 1 (p 0.63); Gemini 3 Flash only 2 / only run 1 1 (p 1) | scoring unchanged since `55fe896` | **Logged after they were made** (their counts were shown on the owner's dashboard as they came, and used for nothing else). They pick nothing; they say how our 1.5B model compares with large models on the same strict score: no real difference. Not full-dev looks. |
| 3 Dec | Comparison row, never a candidate: the classic model ML-3 (`ml/tree`, no language model; model sha256 `3a0c8b56…`, trained at `d0f2893` on v1 train, v1-ext and the v1 train edits; tuned on the practice set and on held-out train edits, never on dev) | none | full dev | 62 of 400 (15.5%; tier 1 27, tier 2 0, tier 3 1 of 100 each; edits 34 of 100). Against run 1 (98): only run 1 51, only ML-3 15, McNemar p 0.00001 | scoring unchanged since `55fe896` | **Alone it is clearly worse than the LLM.** It is level on new parts of the kinds it trained on (27 against 24 of 100) and right on 34 of the 39 edits whose part it knows (run 1: 29 of the same 39), but it knows no part with a held-out feature pair and almost none of a never-seen family, so it gives no answer to 61 of the 100 edits. Is a language model needed? Compared with run 1's step 699 on the same 400 prompts. On 1,600 practice requests (new parts of the training families) it ties run 1: 402 right against 392, p 0.53. Logged before its answers are made. |
| 3 Dec | Comparison row, never a candidate: the hybrid of run 1's step 699 and ML-3 (`ml/tree/hybrid.py` at `d0f2893`; edits: the classic model when it knows the part and can make the change, else the LLM; new parts: the LLM, the classic model only where the LLM's part fails the site's compile or print checks) | none | full dev | 104 of 400 (26.0%; creates 28 of 300, edits 76 of 100). Against run 1 (98): only run 1 1, only the hybrid 7, McNemar p 0.07 | scoring unchanged since `55fe896` | **Not a real margin on right part.** Ready to print rises from 82.5% to 98.8% (65 gained, none lost) and compiles from 93.5% to 98.8%, but the rule picks by those very checks, so that is by construction: of the 65 new parts it swapped in (22 tier 2, 43 tier 3) only 1 is the part asked for. Good part 44.2% to 46.8% (only run 1 1, only the hybrid 11, p 0.006). Do the two together beat the LLM alone? Its LLM answers are run 1's own full-dev answers. Both rules were fixed in code before any dev look and read nothing that needs the reference. Logged before it is made. Full-dev looks after these two: 10 of 12. |
| 3 Dec | Comparison row, never a candidate: hybrid 2, run 1's step 699 and ML-4 (`ml/tree` at `72ac266`, model sha256 `2e8d149b…`). One change from the hybrid above: an edit of a part the classic model does not know is made in the code itself when it only changes named sizes; an ML edit is used only if it compiles and passes the print checks | none | full dev | 111 of 400 (27.8%; creates 28 of 300, edits 83 of 100). Against run 1 (98): only run 1 2, only hybrid 2 15, McNemar p 0.002; on the 350 outside dev-curve 99 against 85 (15 and 1, p 0.0005) | scoring unchanged since `55fe896` | **A real margin over the LLM alone, and all of it is edits** (83 against 71, p 0.004; new parts 28 against 27). ML-4 answered 79 of the 100 edits, 72 right; the LLM got 60 of the same 79. Ready to print 99.0% is by construction, as above: 65 new parts are still swapped for ones that print, 1 of them the part asked for. The final model stays run 1 step 699: a hybrid is a comparison row and goes to the test split as one. **Made after reading the first hybrid's dev result** (it knew 39 of the 100 edited parts), so it is the second try on the same prompts and its number leans a little high; the test split is the clean one. The fix is general and was tuned on train edits only: with each part family hidden in turn, it answers 74% of 3,000 train edits and 97.7% of those are right. ML-4 alone is not scored on dev. Logged before it is made. Full-dev looks after this one: 11 of 12. |
| 3 Dec | run5a-sketch (step by step: run 1's 5,592 rows, in which the 4,423 training creates are answered in two turns, the flat outline of the body and then the whole part, plus 4,416 rows for the outline step; 10,008 rows, 1,251 steps) | 100, 200, ..., 1,200, 1,251 (13), and step 0 | dev-curve, asked step by step | to come | scoring unchanged since `55fe896`; the last turn's answer is the one scored (`b7cf94f`) | Learning curve, one look per checkpoint, logged before training starts. Step 0 is the untrained model asked in the same two steps, its own row. Two readings against run 1 (13 of 50 at its step 699), named now: step 700 (run 1's number of updates, though this run's learning rate is still high there) and the last step (run 1's parts, 1.8 times its updates). **Its place in the order of simplicity, fixed now:** the list of methods above was written before this one; step by step is less simple than all four, so it wins only by a real margin over any of them. One full-dev look of the 12 is left for every run still to come, so this run gets one only if its curve is the best of those. |
