# Harness review (4 Dec 2026)

A review of Kith's turn loop and its agent sessions, compared against current harnesses such as
Claude Code, Codex CLI and the OpenAI Agents SDK. The review itself changed no source file. Finding 1
was then fixed the same day at your request (see the end of section 1).

**Read this first.** The working tree is not master. It holds 26 uncommitted files, dated from
29 Oct to today, including `agent_loop.py`, `chat.py`, `steering.py` and `conversations.py`, and
another session wrote `2026-12-04-live-updates.md` beside this file earlier today. Line numbers
below refer to the working tree.

**Confidence tags:** **[measured]** means counted from `server/data/conversations/*.jsonl` or
`agent.db`, opened read-only. **[read]** means read in the code. **[plausible]** means the
mechanism was read but not proven. **[sourced]** means taken from first-party docs, with a link.

## Short version

- **The gap you named is narrower than it looks.** Agents already message each other mid-run, and
  it works: all 82 handler-to-agent messages sent to a working agent were delivered, with a median
  of 8 s, a p90 of 62 s and a maximum of 7 min **[measured]**. What you cannot do is message an
  agent yourself. The server refuses with a 409 and the agent's page has no composer, by the
  20 Oct design ("you talk to the conductor") **[read]**.
- **Where Kith is already at parity [sourced]:**
  - Steering lands at a round boundary. Claude Code delivers a queued message "as soon as those
    tool calls finish, within the same turn".
  - The tool list is frozen per turn, and the cached prefix stays stable.
  - Long-running processes have their own tools.
  - Agents work in their own worktrees, and some can only read.
- **The gaps that matter on your provider path (OpenRouter chat-completions, DeepSeek/Gemini/GPT),
  worst first:**
  1. Reasoning is not replayed (§3, row 1).
  2. The fold is set at 800k tokens.
  3. Shell output keeps only the head, and a timed-out command is killed.
  4. There are no lifecycle hooks.
  5. A conversation cannot be rewound or forked.

## 1. You cannot reach an agent [read, measured]

**What happens.** `POST /chat/<id>/steer` and `POST /chat` both answer an agent's conversation
with `409 "This conversation is an agent. Talk to the chat that started it."`
(`server/kith/api/routes/chat.py:324`, `:1267`). The agent's page draws `AgentFooter` in place of
a composer (`ui/src/components/chat/agent-footer.tsx`). It offers only Stop and links up the
chain. To redirect one agent, you tell the conductor, wait for its next round, and hope it relays
the words faithfully.

**What works already, measured over every transcript since 20 Oct:**

| `message_agents` outcome | Count |
|---|---|
| Note up to the handler (the 28 Oct fix) | 93 |
| To a working agent, taken at its next step | 82 (all 82 arrived; median 8 s, p90 62 s, max 432 s) |
| Restarted an idle agent | 29 (+2 queued for a slot) |
| Answered an agent's open question | 6 |
| "no open agent called 'conductor'" (before the 28 Oct fix) | 17 |

So the transport is sound. The missing piece is a door for you. The worst-case wait is one round:
a model call plus the slowest tool. The shell is capped at 180 s (`infra/workspace/base.py`
`_EXEC_TIMEOUT`).

**Fix shape (S–M, no new loop mechanism):**

1. Server: let `steer` and `chat` accept an agent conversation. While a turn runs, it is a steer
   as today. When the agent is idle or done, post it as mail of a new kind `person`. `deliver`
   then starts a turn, as a handler message does now. Record it as `user` with
   `from: {kind: "person"}`, so the transcript shows who said it.
2. Tell the handler. Post a `note` to the agent's handler: *"Your person told <agent> directly:
   …"*. Without it, the handler's picture of its own agent goes stale. This reuses existing mail;
   no new directive is needed.
3. UI: replace `AgentFooter` with the normal composer on an agent's page (steer while running,
   send when idle), and keep the chain links above it.

This reverses a decision you made on 20 Oct (agent ↔ handler only). Claude Code's agent teams
allow it: "You can also talk to any teammate directly without going through the lead."
**[sourced: https://code.claude.com/docs/en/agent-teams]**

**Fixed 4 Dec, uncommitted.** You can now write to any agent that isn't closed.

| Agent's state | What your message does |
|---|---|
| Running | Reaches it as a steer at its next step. |
| Waiting on a question to its handler | Answers that question. |
| Idle, finished or stopped | Starts it again, on its own model. |
| Closed | Still refused with a 409; its worktree is gone. |

Each time, its handler gets a note from the agent ("Your person wrote to me directly: …"). The note
is not delivered on its own, so an idle conductor is not started just to read it. The agent's
directive now tells it that your messages arrive headed `[From your person]` and come first, that
you read its replies in its own conversation, and that `reach_out` goes to its handler. The agent page
draws the normal composer under a banner, `ui/src/components/chat/agent-banner.tsx`. Edit and retry
stay off for agents.

What you write reaches the agent headed `[From your person]` and is recorded with
`from: {kind: "person"}`. The window labels it "You" and drops the heading. A missing heading could
not have marked it: the harness also writes unheaded messages into agents, such as a background
process finishing (5 in agent transcripts). If the handler stopped the agent while your steer was
unread, the steer starts it again, and that turn still reports. Before this fix, the leftover stop
flag would have swallowed the report.

Files: `services/agents.py`, `api/routes/chat.py`, `components/assistant-ui/thread.tsx`,
`components/chat/chat-pane.tsx`, `lib/agents.ts`, and the banner. Tests: 9 new in
`tests/test_an_agent_is_a_conversation.py` and an updated `chat-pane.agent.test.tsx`. The server
suite passes in a mirror (one mirror-only test deselected), and so do the UI suite and `tsc -b`.

## 2. History replays one tool call per message [measured, plausible]

Since `f73bd44` (28 Sep), the live loop and the replay both send each tool call as its own
assistant message, even when the model asked for several at once
(`services/agent_loop.py` "One assistant message per call"; `services/conversations.py`
`full_messages`). It was done to keep the replay byte-identical to the live prompt, which matters
for the cache.

The side effect worth testing: the model's own history then shows it never batching.

| Tool rounds, all models | Single-call share | Calls per round |
|---|---|---|
| No tool call in the history yet | 31% | 2.28 |
| 1–5 earlier calls | 80% | 1.43 |
| 6–20 | 93% | 1.15 |
| 21–100 | 97% | 1.07 |

The same climb shows on every model. gpt-6.1-terra goes from 11% to 99% single-call, deepseek
v4.1 flash from 27% to 99.9%, and minimax from 21% to 100%.

**Why it is only [plausible].** The first round of a fresh task is a survey and batches
naturally, so phase confounds the table. Before 28 Sep, when calls within a turn were still
grouped, later rounds were already 87–88% single-call, so the split explains a few points at most.
No model ran in both eras, so a same-model before/after comparison is impossible. List arguments
(`paths`, `patterns`) also hide batching from this count: gpt-6.1-terra averages 2.03 units per
round on 1.18 calls.

**The cheap test before building anything:** take 30 real prompts at round ≥ 5. Send each twice
to the same model: once as stored, and once with each round's calls regrouped into one assistant
message. Compare the calls per response. That costs a few dollars.

**If it holds, the cost of the fix:** the transcript already marks rounds (a `stats` line opens
each one), so `full_messages` and the live loop could both group by round and stay byte-identical.
Pictures would move to after the round's last result. Existing conversations would replay
differently once, which means one cold cache per resumed conversation, and fold `through`
positions would need re-checking.

## 3. Modern harness features, compared

Filtered to what works on OpenRouter chat-completions with your models. Features that exist only
on Anthropic's own API, such as server-side context editing and the compaction endpoint, are left
out. Full notes and sources: `2026-12-04-harness-research.md`, beside this file.

| # | Area | Current practice [sourced] | Kith | Suggested |
|---|---|---|---|---|
| 1 | **Reasoning across a tool loop** | DeepSeek: with `tools` in the request, `reasoning_content` "must be fully passed back to the API in all subsequent requests", or the API returns a 400 ([thinking_mode](https://api-docs.deepseek.com/guides/thinking_mode)). OpenRouter: "Pass the full reasoning_details block", unchanged and in order ([reasoning-tokens](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)). | Replays only `reasoning.encrypted` details (`llm/openai_compat.py:682-704`). Plain reasoning and `reasoning.text` are dropped **[read]**. A 400 for the missing reasoning would not surface: `domain.connection.refuses_reasoning` matches any 400 whose body says "reasoning", and the request is re-sent without the `reasoning` switch, unlogged. DeepSeek v4.1 flash, since 1 Nov, reports reasoning tokens on 60% of a turn's first rounds, 65% of rounds 2–3 and 46% of rounds 4 and later (2,635 rounds). That is not the clean drop at round 2 a systematic 400 would cause **[measured; inconclusive]**. | First, log that retry (one line) and read a day of it. Then, if it fires, replay `reasoning_details` whole. The Oct 14 review left this as an experiment (CM-5). The DeepSeek doc makes it the top candidate. |
| 2 | **When to compact** | Claude Code runs models with a 1M window in a 400K "auto" window that compacts at about 367K ([model-config](https://code.claude.com/docs/en/model-config)). | `fold_at_tokens` 800,000 in `data/settings.json`. Asked about on Oct 1 and Oct 14, still open. | ≤400k, your call. It also stays under OpenAI's 272k double-rate line on Sol. |
| 3 | **Shell output and timeouts** | Bash: about 30k characters inline; past that, a file path plus a 2k preview. A failed command gets a 10k head-and-tail excerpt. A foreground command that times out moves to the background ([tools-reference](https://code.claude.com/docs/en/tools-reference)). | 8,000-character cap (`infra/workspace/base.py`), the head only per the Oct 14 PT-2 finding. At 180 s the command is killed. | Keep head and tail, and spill the full output to a file. On timeout, hand the process to `start_process` rather than killing it. |
| 4 | **Lifecycle hooks** | 34 events (PreToolUse, PostToolUse, Stop, SubagentStop, PreCompact …). They enforce rules, run formatters, and gate Stop on evidence ([hooks](https://code.claude.com/docs/en/hooks)). | None. | Optional. It is extension surface, not loop mechanism. A Stop/PostToolUse hook could replace some recovery directives with your own checks. |
| 5 | **Rewind and fork** | `/rewind` restores code and/or conversation. `--fork-session` copies a session ([checkpointing](https://code.claude.com/docs/en/checkpointing), [sessions](https://code.claude.com/docs/en/sessions)). | Checkpoints restore files only (`api/routes/checkpoints.py`). No conversation rewind or fork. | Low priority. |
| 6 | **Sub-agent report size** | Sub-agents return condensed results of about 1–2k tokens ([context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)). | Reports stay verbatim in the handler's chat. 150 reports came to about 138k tokens on Oct 28. They are also saved to files now. | Moving them out was rejected on Oct 28, since the chat acts on them. A word budget in the strategy skill is the cheap version. |
| 7 | **Steering and interrupts** | Claude Code queues a message until the current tool calls finish. Esc stops the response or tool call and keeps the work ([interactive-mode](https://code.claude.com/docs/en/interactive-mode)). | Same model: a round boundary and a stop switch. | Parity. |
| 8 | **Mailbox limits** | Peer messages are capped at 50 queued, with duplicates dropped ([cross-session-messaging](https://code.claude.com/docs/en/cross-session-messaging)). | 5 steers at most (`steering.MAX_WAITING`). Agent mail is uncapped. | Parity in practice. |

## 4. Junk [read, verified]

| Item | Evidence | Action |
|---|---|---|
| `stream_agent(keep=…, landing_directive=…)` | No caller in `kith/` passes either, and no test does. Both served workflow builders, deleted on 20 Oct. | Delete both parameters. |
| `stream_agent(allow=…)` | No production caller. 3 test files use it. It is the per-mode tool narrowing from before agents. | Keep while tests use it, or delete with those tests. |
| `Worker`, `TaskComment` models | Referenced nowhere else in `kith/` (`infra/db/models.py:83`, `:380`). | Drop the models, and the tables in a migration if you want them gone. |
| `data/workers`, `data/workflow-rehearsals` (empty), `data/workflow-profiles` (36 KB) | Workflow system removed on 20 Oct. | Delete. |
| `data/agent.db.before-snapshot-cleanup-2026-10-28` | 8.4 MB backup from 28 Oct. | Delete once you no longer need it. |
| Worktree `.worktrees/turn-supervisor` on branch `emulation-crash` | Its work merged as `9d6ea65`. | `git worktree remove`. |
| Comments naming retired systems | `kernel/stopping.py:15` (`delegate_subtask`), `infra/workspace/worktrees.py` (builders, 8 places), `settings.py:169` (`run_workflow`). | Rewrite in present terms. |
| Prose share of the loop | `agent_loop.py` is 57% comment and docstring lines (798 of 1,396 non-blank), and `chat.py` is 49%. Most of it is incident history. | Move the postmortems to `docs/decisions/` and keep one line of *why* in the code. Optional, but it is most of what makes the loop feel like a mess. |

The name scan covered undecorated top-level functions and classes only. Decorated tools and
routes were not checked for use.

## 5. Still open from earlier reviews

- **Recovery directives (Oct 14 LP-4).** Four `_DIRECTIVE` strings are still in
  `agent_loop.py`: vanished call, round failed, empty round and landing. The 12 Aug finding still
  applies: each was a patch, and patches are where this loop's bugs come from.
- **`fold_at_tokens` is 800,000 in `data/settings.json`.** The Oct 1 and Oct 14 audits both asked
  whether that was deliberate; the measured default was 200k.
- **`max_rounds` is 200 in `data/settings.json`.**
- **The turn queue and steers live in memory** (`kernel/turns.py`, `services/steering.py`). A wake
  or steer queued when the process dies is lost.
- **`begin_turn` still lives in `api/routes/chat.py:455`.** The Oct 21 review's loop adapter
  (`llm.next_round()` returning Calls | Text | Failed) has not started.

## Considered and not recommended

- **Deferred tool loading.** It was measured and rejected on 4 Aug: loading a schema mid-turn
  rewrites the cached head. Tools now number 56 with 54,561 characters of schema (~14k tokens).
  Claude Code freezes the tool list at the first request, and OpenAI's `allowed_tools` narrows
  calls without changing the list. Neither changes the cost on chat-completions, where `tools` sits
  ahead of everything else. Still rejected.
- **Budgets on agent counts.** You rejected them on 28 Oct.
- **Stubbing or trimming old tool results.** It was removed on 1 Oct because it re-billed every
  turn.
- **New persona paragraphs or skills to change tool habits.** They have a measured record of not
  working here (19 Aug).
