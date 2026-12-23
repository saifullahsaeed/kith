# Finish properly: work is checked by the record, not by a rule

Approved by the person on 2026-12-23: nine changes, all of them, built in parallel.

## Why

On 2026-12-22 three agents built the new screens of a product's admin portal. They edited screen
files 41 times and opened none. All three had read the project's rule that a screen is looked at
first; one reported that it had not looked. The result went live, and the person found the cramped
page two minutes later. In the same job: a list reported as done with a part missing, controls with
nothing behind them, chosen test files instead of the areas that changed, a two-hour stop on work
that needed nothing from the person, and an unrecoverable wipe without the list that was promised.

More written rules do not fix this. `server/evals/agent_use/README.md`: the same request as words
alone 1 of 15, in the result of the call that finishes the list 15 of 15. So each change is something
the harness reads from the record of what was done, and says at the moment it matters.

**Not goals:** better taste than the model has; a cap on rounds; taking tools away mid-turn; new
prompts where a fact would do.

## The shared base (built first, on this branch)

| Piece | What it is |
|---|---|
| `domain/finishing.Hold` | one fact that stands between the work and "done", and the call that settles it |
| `services/finishing` | asks the five checks; `before_ending`, `blocking`, `for_report` |
| `services/evidence` | append-only record per conversation: `edit`, `look`, `critique`, `tests`, `deploy`, `correction`, `held` |
| `domain/screen_files` | `is_screen`, `is_style`, `is_artboard`: the one answer to "does this file draw something" |
| `agent_loop` `finish=` | asked when he has answered and called nothing; a non-empty reply sends him back, once per fact |

Each check is a module `services/<name>.py` with `hold(conversation_id) -> Hold | None`.

**The rules for a hold.** It states a fact he can check and the call that settles it. `about` changes
only when the facts do, so it is said once. It never fires on work it cannot be sure about: a check
that cries wolf is one that gets argued with. If the thing cannot be done (no way to run the app, a
model that cannot see pictures) the way out is to say so in the answer, not a loop.

## The parts

### 1. `screens`: no unseen screens

- A `look` event is recorded when a picture of a page reaches him: `browser` look (alone, in a script,
  at several sizes, `watch`), a run of `check_design` whose picture he reads, a canvas artboard. Reading
  the page as text is not a look.
- Which files a look covers: the sources the page itself names (`@src/pages/Login.tsx:12` in the element
  list); the file itself for a page opened from its file; every stylesheet of the same project for any
  look at that project's app. A build with no sources needs him to say which changed files the picture
  shows, as a parameter of the look, and only names from the changed list count.
- Hold: screen files changed after the last look that covers them. `blocks=True`. `report` names them.
- An agent's unseen screens are handed to its handler with the report, with paths in the handler's
  folder, so the handler's own list cannot finish either.

### 2. `critic`: judged by fresh eyes

- `design(action="critique", pictures=[…], against=[…], asked="the person's words")`: one request with
  no history and no code. It gets the pictures, the comparison pictures, the person's words and the
  project's conventions, and answers with the three worst things: where, what is wrong, what to change.
  It may answer that nothing needs changing.
- The model is the conversation's own, unless the `critic_model` setting names another.
- Hold, only once every changed screen has been seen: 30 or more lines of screen changes since the last
  critique. After a critique that asked for changes, one more look by the critic at the fixed screen;
  never more than two for the same batch. `blocks=True`.
- Its cost is recorded like any other request.

### 3. `design_guide`: guidance for real screens

- `designing-a-screen` keeps the canvas: when to mock up, the plan, the format. The judgment half moves
  to a new skill of under 900 words for real screens in a real app, and is not kept twice.
- That text and the project's own `.kith/design/conventions.md` come attached to the first screen file
  he opens or changes in a conversation, the way a folder's `AGENTS.md` does (`services/instructions`).

### 4. `corrections`: what they corrected becomes a rule

- A message that picks an element and complains, or that says how something looks is wrong, is recorded.
- Hold (never blocks): a correction, then screen edits, and no rule written: no conventions line, no
  rules file, no test. It asks for the line and, where a test can catch it, the test, or one sentence
  saying it is about this screen only.

### 5. The task list tells the truth

- A step can end as `not done` with a reason, or be waiting on the person with the question. `done`
  carries what shows it: the run, the look, the file.
- The last tick waits for `finishing.blocking`. The result of the call that finishes the list gives the
  report its order: not done first, then what waits on the person, then what is done.
- The agent on the check step is told, by the harness and in its task, to press every new or changed
  control and confirm the effect where it should land, not the message on the screen; a control with
  nothing behind it is a critical finding.

### 6. `tested`: tests around a deploy

- Test runs are recorded with their scope: whole suite, an area, chosen files.
- A command that deploys, with code changed since its area's tests ran, is stopped once with those two
  facts. The same command again goes through.
- Hold (never blocks) after a deploy: the whole suite has not run since. Silent when the project has no
  tests.

### 7. `open_steps`: carrying on

- Hold (never blocks): the turn is ending, the list has steps that nobody is working on and that do not
  wait on the person.
- Also when the answer offers to do something the person already said to do: their last instruction was a
  go-ahead ("all of them", "whatever is not done, do that") and the answer ends on "want me to".

### 8. Wipes ask, whatever the mode

- A command that permanently removes something with no way back shows the exact list and waits for a yes,
  in every permission mode including Bypass, every time: no standing grant covers it. Cloud deletes and
  terminations, dropped databases, emptied buckets, deleted snapshots, recursive deletes on a server or
  outside the project. A script file named in the command is read for the same things.
- Ordinary cleaning is not a wipe: build output, dependencies, temporary folders, his own worktrees.

### 9. Readable replies

- Progress notes are joined with a break.
- The answer first, ids last: said at the moment the list finishes, as well as in the persona.

## How it is proved

Tests for each part, then the whole suite. Then one real run: the same brief for the AI settings page,
built by Kith with these changes, beside the page built without them. About $2.
