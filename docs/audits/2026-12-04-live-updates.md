# Live-update audit: why panels go stale (4 Dec 2026)

Audit of how a change on the server reaches a panel in the desktop app. The audit itself changed
no source file; the fixes recorded under "Fixed" came after it. Running `./check ui` and `./check desktop` did rebuild `ui/dist` and `desktop/out`
(04:09, both git-ignored) from the current tree, uncommitted work included. The audit covered
server publishers, UI cache wiring, and the Electron and SSE transport.

**Confidence:** **[checked]** means read or probed directly; **[audit]** means reported by one of
the three audit passes and not re-checked; **[plausible]** means the mechanism was read but not
reproduced.

**Short version:** the event pipe itself is sound. It delivers events within the same second, and
gaps and restarts become a full resync. Stale panels come from three things:

- the server **not publishing** for many writes, or publishing **before** the write lands;
- the UI's `STALE_ON` table **not mapping** some changes to the keys that show them;
- a few queries that **can't or don't refetch**.

## Fixed (4 Dec 2026, uncommitted)

| Item | Change | Tests (each failed first, then passed) |
|---|---|---|
| **C1/C2** task race | `@notifies("task")` moved back onto `add_task` and added to `delete_task`. Removed from `_project_dir` and from the duplicate on `set_origin`. | `server/tests/test_the_board_is_told_after_the_write.py`: the row is readable from a separate connection when the event fires (create, create under a project, delete); `set_origin` fires once. An AST guard refuses `@notifies` on a repository function that takes an open session, and the same decorator twice. |
| **A1** background card | Each process gets a daemon watcher that publishes `process` the moment it exits, after `returncode` is set. `stop` and `stop_all` publish. A process with no conversation publishes with `""`. | `server/tests/test_the_background_card_hears_a_process_end.py` (4 tests; revert-proved by disabling the watcher). A side effect, seen in the tests (24 s → 5 s for this file): `stop` appears no longer to wait out its 3 s grace, likely because the watcher reaps the exited child, which otherwise kept the process group looking non-empty. |
| **A2** working-on card | `working_in` matches the chat **and its open agents at any depth**; the chat's own task wins, then the newest agent task. Closed agents are ignored. `add_task` stamps the chat when a task is born `working`; imported shared tasks (`board_sync._adopt`) pass `worked_here=False`. UI: `STALE_ON.agents` also invalidates `["workingOn"]`, so closing an agent clears the card. | `server/tests/test_the_working_card_sees_its_agents.py` (9 tests); `ui/src/hooks/use-live.test.ts` "refreshes every working-on card when an agent moves". |

The running Kith server must be restarted to pick up the server half.

## How it works (for orientation)

1. A write calls `changes.publish(kind, conversation)` (`server/kith/kernel/changes.py`) or is
   decorated with `@notifies(kind)` (`server/kith/infra/db/support.py`).
2. `kernel/events.py` sends it on the SSE stream `/api/events`. The Electron main process holds
   the stream (`desktop/src/server/events.ts`) and forwards it over IPC.
3. `ui/src/lib/backend/events.ts` detects gaps and restarts, and `ui/src/hooks/use-live.ts` batches
   events for 50 ms.
4. That hook invalidates React Query keys per `STALE_ON` in `ui/src/lib/query-keys.ts`.
   `staleTime` is 60 s, so focusing the window doesn't help for the first minute.

## Findings, worst first

### A. Stale every time (the "not real time" reports)

| # | Panel | Cause | Where | Fix direction |
|---|---|---|---|---|
| A1 | **Running in the background** card (side panel) [checked] | `Processes.stop()` publishes nothing. A process that exits on its own is published only on the scheduler's **30 s** tick (`finished_since_last_look`), and one with no conversation never is. `turn` doesn't invalidate `processes`. | `server/kith/engine/run/processes.py:381`, `:410` (`stop_all`), `:591-634`; `services/scheduler.py:34` | Call `_changed()` in `stop`/`stop_all`. Publish on exit from the reaper instead of the 30 s tick. Publish with `""` when there is no conversation. |
| A2 | **Working on** task card (side panel) [checked] | It shows only a task with `status == "working"` **and** `conversation_id ==` the chat on screen. A task set to working inside an agent's turn is stamped with the **agent's** id, so the root chat's card stays empty. `add_task(status="working")` never sets `conversation_id` at all. | `server/kith/infra/db/repositories/tasks.py:447-463`, `:45-78`, `:171` | Match the chat **or any agent under it** (the agent tree already knows the ids). Stamp `conversation_id` in `add_task` when it is born working. |
| A3 | Memories, Journal, Reminders, Sources, Today, Lifetime, pending-reminder badge [checked] | No change kind exists for memory, journal, reminder or source, and their repositories have no `@notifies` (0 in each file). They all read `GET /api/brain` or `["timeline"]`, and `turn` invalidates neither. A memory saved mid-turn shows only after an unrelated task/project/message/schedule write, Cmd-R, or focus after 60 s. A reminder that fired stays "pending" on screen. | `repositories/memories.py`, `journal.py`, `reminders.py`, `sources.py`; `kernel/changes.py:44-71`; `ui/src/lib/query-keys.ts:146-168` | Add kinds `memory`, `journal`, `reminder`, `source` with `@notifies` and `STALE_ON` entries → `["brain"]`, `["timeline"]`. Cheap floor meanwhile: add `["brain"]`, `["timeline"]` to `STALE_ON.turn`. |
| A4 | Canvas tab, design page, inline design previews, design board [audit] | Hand-written keys `["design", …]`, `["board", …]` and `["design-system", …]` are outside the `keys` factory, and no `STALE_ON` entry reaches them. An agent edit publishes `workspace`, which reaches only `["workspace"]` and `["workspace-search"]`. | `ui/src/components/design/design-board-page.tsx:42,50`, `design-page.tsx:156`, `assistant-ui/tool-result.tsx:279`, `designs-in-turn.tsx:167`, `control-panel/project-outputs.tsx:544,898`, `lib/design/use-system.ts:26` | Put them in `keys` under the `["workspace", …]` prefix, or add their prefixes to `STALE_ON.workspace`. |
| A5 | Task detail → plan text [audit] | The plan is read from `.kith/work/task-<id>.md`. The agent writes it with `write_file`, which publishes only `workspace`, and `["task"]` is invalidated only by `task`. | `repositories/tasks.py:384-401`; `infra/workspace/files.py:320` | Add `["task"]` to `STALE_ON.workspace`, or publish `task` when a write lands under `.kith/work/`. |
| A6 | Files tab / folder listings [checked: make_dir/move/remove; audit: the rest] | These publish no `workspace`: `make_dir`, `move` and `remove` (so the agent's `delete_file` and the Files page's own move and mkdir), the `shell` tool, `git pull`, LSP rename, checkpoint restore, pasted attachments, task briefs and browser screenshots. | `infra/workspace/files.py:950,960,973`; `tools/computer.py:28,454,604`; `engine/code/lsp/semantics.py:251`; `infra/workspace/checkpoints.py:186`; `services/turn/prompt.py:549`; `services/tasks.py:489`; `tools/browser.py:649` | `_wrote()` in each. Also add `["workspace"]` to `STALE_ON.turn` as a floor, since `shell` can write anything. |
| A7 | Context tab [audit] | It is invalidated only by `turn`, which fires at the start and end of a turn. During a long turn the numbers don't move. | `ui/src/lib/query-keys.ts:163`; `kernel/live_turns.py` | Publish a scoped change per model round. |

### B. Can crash a screen

| # | What | Cause | Where | Fix |
|---|---|---|---|---|
| B1 | ⌘K palette / project page throw "not iterable"; Reminders and Schedules lose chat titles [checked: the clash; the crash is expected, not run] | **One key, two shapes.** `useChats` caches the whole `{conversations, storage}` under `keys.conversations(500, "")`, while Projects, the project page and ⌘K cache the **bare array** under the same key (all use `CHAT_LIMIT = 500`). A refetch runs whichever observer's `queryFn` came last, so the shape flips. Expected repro (not run): open Reminders, then ⌘K within 30 s. | `ui/src/components/control-panel/timed-parts.tsx:165-168` vs `projects.tsx:122`, `project-page.tsx:82`, `search-palette.tsx:184` | Cache one shape (the full response) and use `select` to pick the array, or give them different keys. |

### C. The race the report started from (real, intermittent)

| # | What | Cause | Where | Fix |
|---|---|---|---|---|
| C1 | A task the agent files or deletes sometimes doesn't appear or vanish [checked, probed] | Since commits `12f28cf85` and `04d0edcdd` (18 Aug), `@notifies("task")` sits on the read helper `_project_dir`, not on `add_task`. `delete_task` has none, and `set_origin` has two. **Probed:** `add_task` publishes while the table still has **0 rows**, and `delete_task` while the row still exists. Neither publishes after committing. The UI usually refetches late enough to win, but loses on a `git config` cache miss (~12 ms) or SQLite lock wait, and then nothing repairs the board until the next task write. | `server/kith/infra/db/repositories/tasks.py:35,45,200-201,220` | Move the decorator back onto `add_task`, add it to `delete_task`, and drop the duplicate. **Don't just delete the stray one:** then create and delete would publish nothing. |
| C2 | Why tests didn't catch C1 | `test_every_kind_has_a_publisher…` only greps for the kind string. `test_filing_a_task_says_so` passes *because* of the misplaced decorator: it checks that an event fired, not when. No test covers delete. | `server/tests/test_the_interface_is_told_what_changed.py:130-136,167-231` | Assert that the row is visible from a fresh connection when the event arrives. Add a delete test. |

### D. Whole-UI freezes (conditional)

| # | What | Cause | Where | Fix |
|---|---|---|---|---|
| D1 | Every panel freezes while chat keeps streaming [checked in code; trigger plausible] | No `networkMode` is set, so React Query uses `"online"` and pauses **all** fetches after a window `offline` event: Wi-Fi off, waking from sleep, or running Ollama offline. Events still arrive and invalidate; the refetches just wait. | `ui/src/lib/query.ts:30` | `networkMode: "always"`: the server is on loopback. |
| D2 | All refetches queue behind dead streams [plausible] | Waitress has 16 threads. `live_turns.drain` blocks on `inbox.get()` with no timeout and turn streams send no keep-alive, so an abandoned `/attach` or `/chat` reader holds a thread until the turn's next line. A turn parked on a question or permission is silent for up to 15 min. Mechanism read, not reproduced. | `server/kith/kernel/live_turns.py:181-186`; `server/app.py:26` | Time out `inbox.get()` and write a keep-alive so a dead client is noticed. Consider more threads. |

### E. Smaller gaps [audit, unless marked]

- **Events can arrive out of id order.** `kernel/events.py:114-131` takes the id under the lock but fills queues outside it.
  - Browser: a lower id makes the next event look like a gap, so the client does a spurious full resync.
  - Desktop shell: its cursor can go backwards (`desktop/src/server/events.ts:133`). On a reconnect that loses an event or duplicates activity lines.
  - Overflow race: two publishers can make `put_nowait` swallow an event. Reproduced with a forced interleave.
  - Fix: enqueue under the lock, and make both clients keep `max(cursor, id)`.
- **Project binding mid-turn is silent.** `conversations.set_project` (via `project_binding.adopt`) publishes nothing. The `["conversation", id]` observers in the Work panel, the companions row and Files are `enabled: false`, so the project root and the "No project selected" state stay wrong until the turn ends, or until remount in an unfocused split pane. `workspace.tsx:717` refetches the focused chat's whole transcript after every turn.
- **Other silent writes:** rename via the API (`services/conversations.py:894`), checkpoints (no kind, fetched once per conversation in `assistant-ui/checkpoints-context.tsx:42-52`, so restore buttons are missing for this session's turns), `messages.delete_messages`, a wake steered into a running turn (`api/routes/chat.py:727`), and `delete_project` orphaning tasks while publishing only `project`.
- **Fetch-once readers** (`useState` + `useEffect`):
  - files preview (`control-panel/files.tsx:214-226`)
  - workspace file viewer (`workspace-file-viewer.tsx:50-78`)
  - `OutputViewer` (`project-outputs.tsx:927-936`)
  - session-bar project picker (`chat/session-bar.tsx:59-75`)
  - MCP servers and skills tabs (`mcp-servers.tsx:46`, `skills-tab.tsx:50`), which makes `STALE_ON.plugin`'s `["mcp"]` and `["skills"]` dead entries
- **Startup gap [plausible; the two audit passes disagreed on impact]:** the shell's first connection sends no `Last-Event-ID`, so anything published between the page's first fetches and the stream connecting is lost (`desktop/src/server/events.ts:113-116`).
- **Main-window renderer crash isn't recovered.** Only browser panes handle `render-process-gone` (`desktop/src/web/web-views.ts:2675`), although the comment at the top of `desktop/src/server/events.ts` says it is.
- **The shell's SSE parser splits only on `\n\n`** (`desktop/src/server/sse.ts:53`). A CRLF stream yields nothing. Not reachable today; it matters only if a proxy is added.

### Checked and clean

- Main-process SSE client: reconnect and backoff, `Last-Event-ID`, chunk-split frames, and a 45 s idle timeout against 15 s pings, verified under Electron's Node.
- Preload listener add and remove. `deliver()`'s epoch and gap logic (apart from the ordering above).
- The server stream: replay at join happens under one lock, each event is flushed as it is written, there is no gzip, and `X-Accel-Buffering: no` is set. Live curl showed events arriving in the same second.
- No HTTP caching of `/api/*`: no Cache-Control or ETag on JSON, no service worker, no `webRequest` hook on the default session.
- `useLiveUpdates` is mounted once, above every screen. The desktop app has one window.
- Publishes from background threads reach the one event log. Every other publish happens after its state change.

## Checks run (4 Dec 2026, uncommitted work present in the tree)

| Check | Result |
|---|---|
| `./check ui`: tsc, vitest, vite build | ✓ tsc, ✓ 1,237 tests in 102 files, ✓ build |
| `./check desktop`: tsc, vitest | ✓ tsc, ✓ 200 tests in 12 files |
| server `ruff check` | ✓ |
| server `ruff format --check` | ✗ 3 files: `kith/api/routes/chat.py`, `kith/llm/openai_compat.py`, `tests/test_a_call_the_provider_could_not_parse_is_asked_for_again.py` (all uncommitted edits) |
| server change/event tests (5 files) | ✓ 68 passed, while C1 is present |
| full server suite, pyright | not run |

## Which of these is "tasks on the side panel"?

Inferred, not observed. Each of these looks different:

- **A1**: a stopped or finished background process is still listed under "Running in the background".
- **A2**: the "Working on" card stays empty while an agent is working.
- **C1**: a task the agent filed sometimes doesn't appear on the board until something else changes.

`ui/src/lib/turn-plan.ts` was ruled out: it lays out a turn in the thread and is not a side-panel list.

## Suggested fix order

1. **A1, A2, C1/C2:** the side-panel cards and the task race. These are small, contained changes.
2. **B1:** the crash.
3. **D1:** one line.
4. **A3:** add the kinds, or the `turn` floor first.
5. **A4, A5, A6:** `STALE_ON` entries plus `_wrote()` calls.
6. **D2, then E.**
