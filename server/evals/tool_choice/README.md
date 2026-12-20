# Tool-choice eval (2026-12-06)

Does the model pick the right tool, with usable arguments, given a tool set? 32 realistic requests
(`eval_tools.py` CASES), each run 5 times per tool set on Kith's configured model (minimax-m4 on
OpenRouter, effort as configured). The model may look first: a read-only move (glob, read_file, a
shell command that writes nothing, …) gets a canned result, up to three moves. A request scores
*right* when it lands on an accepted tool and action with the arguments that action needs, *wrong*
when it writes or acts with another tool, *unresolved* otherwise.

    cd kith/server && .venv/bin/python evals/tool_choice/eval_v2.py 5 out.json before,shipped

The arms are the `tools_<arm>.json` files beside it (`system_<arm>.txt` is the system prompt that
went with each). Cost: about $0.30 per arm of 160 conversations.

| Tool set | Right (of 160) | First-call prompt tokens |
|---|---|---|
| before: 46 tools, original wording | 138 (86%) | 17,086 |
| 8 families merged, original wording elsewhere | 136 (85%) | 15,166 |
| **shipped: merged + original wording (stale names fixed)** | **133 (83%)** | **15,169** |
| merged + every description rewritten short | 126 (79%) | 13,460 |
| as above, old `shell` wording restored | 129 (81%) | 13,644 |

Merged vs before is inside the noise (z = −0.78; the same set scored 85% and 83% on two runs).
Rewriting the other descriptions short was measurably worse across three runs, so it was not
shipped. The model checks before it acts far more with shorter text — the original wording's
"use X instead of Y" reasons are doing work.

**Since the run (2026-12-06, later):** `sources` and `reach_out` were removed (30 tools). The
`tools_*.json` snapshots still carry them, so the numbers above stand as measured; the one case
that expects `sources.search` ("Search the documents I gave you…") needs dropping before a
re-run against a fresh snapshot.

## Round two (2026-12-06, afternoon): 31 → 19 offered tools

`eval_v3.py`, arms `shipped` (this morning's 31) and `round2` (19), 42 cases (the 31 above minus
sources, plus git-through-shell, background commands, icons, definitions, page-fetch vs browser),
up to 5 moves, every move from either arm resolved through Kith's *current* `aliases.resolve` +
`tools.dispatched` so both arms are judged in one key space.

| Merge | Now |
|---|---|
| `process` | `shell` with `background` / `name` / `stop` |
| `changes`, `commit`, `publish` | `shell` (git); old calls translate to git command lines |
| `run_tests`, `check_code` | `check` tests / code |
| `glob`, `grep`, `symbols` find | `search` files / text / definitions |
| `symbols` rename | `edit_files` with `rename` (see below) |
| `start_agents` | `agents` start (list param `new`) |
| `design_system`, `find_icons`, `show_canvas` | `design` read / update / icons / show |

Final clean run (`results_round2d.json`, k=5): **shipped 178/210 = 84.8%, round2 177/210 = 84.3%,
z = −0.13**; 35 of 42 cases identical, 4 better, 3 worse. First-request prompt 15,174 → 14,086
tokens (−7%).

What the earlier runs taught, and changed before the final one:
- **Rename under `search` was never used** (0/15; the model reached for `edit_files`). Moved onto
  `edit_files` as `rename`: 8/15 vs the old `symbols` rename's 4/15.
- **`agents` start's list was called `agents`**, and the model put the names it meant to close into
  it as objects. Renamed to `new`; the description opens with a one-line map of the five actions.
- **`design` buried `show`/`icons` at the end**; now the first sentence. Icons stays low and noisy
  for both arms (3/15 vs 4/15 over the runs).
- Scoring artifacts fixed for both arms: `npx --no-install tsc --version` and a redirect into
  `/tmp` are looks, not writes; the old `agents` stop/close spelling is accepted (the handler still
  takes it); canned shell answers say what a careful model asks (`pwd`, file sizes, remotes).
- Do not read `results_round2c.json` (extra samples on cases chosen *because* they looked worse) as
  an overall number — it is selection-biased.

Eval spend for round two: about $3.50.

## The canvas text (2026-12-20, design-canvas Task 13)

`eval_canvas.py`, arms `before` (the branch at 372830a: `canvas` tool in, old skill and persona
paragraph) and `after` (Task 13's skill, `canvas`/`show`/`design` text and persona paragraph),
snapshotted as `tools_canvas_<arm>.json`, `system_canvas_<arm>.txt` and `skill_canvas_<arm>.md`
(what `read_skill` designing-a-screen answers with in that arm). 21 offered tools: round two's 19
plus `show` and `canvas`. Cases: v3's 42, then "Draw me three sign-in screens." (expects
`canvas`), "Show me what you made." (expects `canvas` open or focus) and "Make the second one
denser." (expects an edit of the second artboard in the canvas folder, which only `canvas` read
names). Two scoring changes for both arms: the settings-screen case also accepts `show` and
`canvas` open with the file (`design` no longer advertises show), and `canvas` read / list are
looks. The 42 are reported apart from the 3.

The bar: on the 42, `after` scores at least `before` minus 1.5 points, both arms in one run on
whatever model is configured (the run prints it, records it per result and in the summary's
`bar`, with PASS/FAIL). The 84.8% from round2d was another model and tool set, so it is not a
baseline here; only the two arms of the same run compare. `dry` also puts a synthetic call for
every offered tool, and every action of it, through the canned answers in both arms.

Importing `kith` syncs bundled skills into the data folder, so run it against a scratch one,
never his live data (it would put this checkout's skill text into his running Kith), with the
model and key given as environment:

    cd <this checkout>/server
    export KITH_DATA_DIR="$(mktemp -d)"
    .venv/bin/python -c "from kith import settings; from kith.infra.db import config_store; config_store.init(settings.CONFIG_DB_PATH)"
    .venv/bin/python evals/tool_choice/eval_canvas.py dry      # no API calls
    KITH_MODEL=… KITH_BASE_URL=… KITH_API_KEY=… KITH_EFFORT=… \
      .venv/bin/python evals/tool_choice/eval_canvas.py run 5 results_canvas.json

The run refuses without a key.

Run 2 (2026-12-20, deepseek/deepseek-v4.1-flash-1214, effort max, k=5, up to 5 moves;
`results_canvas.json`, `results_canvas_summary.json`): on the 42, before 160/210 (76.2%), after
166/210 (79.0%), +2.9 points: PASS. The 3 new cases: before 2/15, after 5/15 ("Show me what you
made." went 2/5 → 5/5; "Draw me three sign-in screens." and "Make the second one denser." are 0/5
in both arms, the 5-move cap ending them while he is still reading the skill, the design system
or the canvas). Cases that moved on the 42, before → after: 18 2→3, 25 2→5, 31 0→1, 39 4→5.
Spend $0.24. (Run 1 crashed in the harness after the first case's requests.)
