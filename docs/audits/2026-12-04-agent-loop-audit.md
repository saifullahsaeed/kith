# Agent loop audit — where the tokens go (2026-12-04)

Measured on today's engine-simulator tree: the conductor and its five agents (physics, gx160,
view-audio, ui, solver-verify), all on `minimax/minimax-m4`. The data comes from
`server/data/conversations/<id>.jsonl` (stats, tool_call, tool_result and context events) and from
OpenRouter's public `/models` pricing. The scripts are in the session scratchpad.

**Caveat on scope.** This is one tree, on one model, and almost all of it ran *before* this
morning's settings went live at 08:55 UTC:
- the fold threshold was still the 800k override;
- effort was still sent as a token budget;
- the output cap was still on.

The reasoning-replay fix was live from 05:10 UTC. Other hosts in `host_costs` cache at 66–86%,
not 98–99%, so their spend split differs.

## Bottom line

The bill is **rounds × context size**. Thinking and writing are not what costs.

- **Rounds are fixed by the model.** 96% of rounds make exactly one tool call, and the harness
  cannot change that (§3).
- **So the only lever on cost is how much context each round carries** (§1, §2).
- **What made the results mediocre is the agents grading their own work.** It is not the size of
  the context: an independent check is where quality came from in this run (§6).

## Where the money went

| | Tokens | Price ($/M, OpenRouter) | Cost | Share |
|---|---:|---:|---:|---:|
| Context re-read from cache | 469M | 0.05 | $23.47 | 68% |
| Output (60% of it reasoning) | 2.18M | 3.10 | $6.77 | 20% |
| Context sent uncached | 5.2M | 0.80 | $4.18 | 12% |
| **Total** (1,771 rounds) | 475M in | | **$34.42** | |

Prompt to output was 217:1. Caching worked: 97.5–99.8% of prompt tokens were read from cache in
every conversation. The cost is the volume re-read: 475M tokens sent to produce 2.2M.

| Conversation | Rounds | Median / max context per round | Cost |
|---|---:|---:|---:|
| conductor | 348 | 266k / 506k | $8.79 |
| physics | 472 | 399k / 748k | $11.37 |
| view-audio | 360 | 229k / 421k | $5.66 |
| ui | 288 | 197k / 365k | $4.60 |
| gx160 | 205 | 175k / 326k | $2.69 |
| solver-verify | 98 | 159k / 256k | $1.32 |

## Findings

### 1. Nothing folded, so every follow-up re-entered a bloated agent — fixed today, saving less than it looks

- No conversation in the tree folded mid-turn. The 800k override was never reached.
- The conductor's history was briefed only at its first turn after the restart.
- Each follow-up turn, from mail or a nudge, re-entered the agent with its whole past.
- Physics turn starting sizes: 22k → 200k → 458k → 544k → 558k → 732k. Its 5th turn ran 109
  rounds at 558–729k and cost $3.93 on its own.

This morning `fold_at_tokens` was reset to the 200k default. **Corrected the same day: the default
is now 367k**, the point where Claude Code compacts native-1M models by default (its `auto` window
is 400K, per code.claude.com/docs/en/model-config; `/autocompact 1M` raises it to about 967K).
Simulated on this run, counting what each fold costs (the fold call, plus the next round
re-billed uncached at 16× the cached price):

| Fold point | Size after a fold | Folds | Re-read + fold cost |
|---|---:|---:|---:|
| never (the 800k override) | – | 0 | $23.71 |
| **367k (now)** | 185–250k | 5–7 | $19.45–20.94 |
| 200k | 100–150k | 18–31 | $13.63–17.80 |

Compared with 367k, 200k saves another $3–6 on a $34 run. It costs three to six times as many
folds, and each fold swaps work in progress for a summary of it. §6 found no quality loss from
carrying more, so the fold point now matches Claude Code's default rather than the cheaper one.

Two further effects:
- **Speed.** Median round time rises with context, so the fold makes rounds faster as well:

  | Context | Median round time |
  |---|---:|
  | under 100k | 3.7s |
  | 200–350k | 5.9s |
  | 500k+ | 9.7s |

- **Reference points.** Claude Code compacts native-1M models at about 367k by default. OpenCode
  compacts at 85% of the window (`RESERVE_SHARE = 0.15`), which is about 850k on minimax's 1M
  window.

### 2. Not a bug: a fold that left the prompt above the fold point was catching up

On the conductor at 10:23 UTC, the first turn under the 200k setting:
- **The fold:** read a 175,557-token prompt and wrote 3,151 tokens.
- **The next round:** 245,180 tokens, still over 200k.

This first looked like an unbounded kept tail. It isn't. `_capped_cut` in `services/history.py`
lets one fold read at most the fold point's worth of new history: that is the 175k request. The
conversation was at 506k when the fold point dropped under it, so it owed more than one fold
could summarise. The next turn (12:44) finished the catch-up, from 162k down to 114k.

In steady state, the history kept word for word is bounded at half the fold point
(`keep_chars = budget // 2`). Nothing to fix. Each cold fold costs about $0.34: the fold call
($0.15) plus the next round re-billed uncached ($0.19).

### 3. One tool call per round is the model, not the prompt

- **The count.** 1,706 of 1,771 rounds made exactly one call. That is not new: it was 94% on
  Oct 21.
- **The batching tools go unused.** `read_file` takes `paths`, but 145 of 181 calls named one
  file.
- **The model can batch, but almost never does.** minimax-m4's OpenRouter
  `supported_parameters` has no `parallel_tool_calls` switch. It does still emit several calls
  when it decides to: 12 rounds of 1,776 (0.7%) had 2–4 calls, such as four `grep`s in one round
  on the conductor's 13:30 turn.
- **Wording won't change it.** The persona's batching fragment
  (`35-how-you-spend-a-round.md`) already says to batch. The Sep 30 receipts show wording does
  not change tool behaviour.

Where the rounds went: 823 shell calls, made up of
- 321 reading slices of files (`sed -n`, `head`, `grep`);
- up to 214 typechecks (an upper bound, since this was a keyword match);
- 157 test runs;
- 66 heredoc file writes;
- 35 Python calculations.

The rest were 317 `edit_files`, 227 `write_file` and 181 `read_file` calls.

Diagnostics returned with edits might save some of the typecheck rounds. That is a hypothesis
only:
- `check_code` was used once in the physics agent's 468 calls;
- OpenCode's current edit and write tools leave diagnostics as a TODO.

### 4. What fills the context: thirds, and none of them can be shed without breaking the cache

Physics at 456k:

| Part | Tokens |
|---|---:|
| Messages | 269k |
| Tool results | 162k |
| Fixed head: persona 6k, tools 17k, project and present 2k | 25k |

Over its whole history, the messages were roughly equal thirds:
- file bodies in old `write_file`/`edit_files`/heredoc arguments, about 183k tokens;
- replayed reasoning, about 180k tokens, **all of it after the 05:10 replay fix** (none before);
- tool results, about 188k tokens.

Stripping old reasoning or file bodies mid-conversation changes the prefix and re-bills
everything after it uncached. The Oct-1 shaving measured 93% re-billed. OpenCode has since made
`compaction.prune` an unsupported config key. At $0.05 cached against $0.80 uncached, a strip pays
for itself only after about 50 rounds. **Shed at the fold, nowhere else.** The fold already does
that; §2 is what stops it from working.

Replayed reasoning stays: without it, minimax overthinks (0 of 2 dead rounds recovered against
2 of 2 with it).

### 5. Overthinking was real, and is gone

Before the replay fix, the conductor had 10 rounds of over 8k reasoning:
- 496k reasoning tokens in all, over 84 minutes, at 300–677 seconds a round;
- 4 of those rounds ended `finish=length` at the 64k cap, with nothing used from them.

The physics and view-audio agents had 7 more such rounds before 05:10 UTC.

After the fix, the largest round in the tree was 12k reasoning. Since 08:55 UTC, effort is sent
as a level the model accepts and there is no output cap, so a round can no longer be cut off
after 10 minutes of thinking.

### 6. Quality: the agents graded themselves, and the independent check is what made it good

The physics agent's first "done" had:
- 275 of its own 277 tests passing;
- a heat release **26% below** fuel × LHV × efficiency, so the cycle energy balance failed;
- a servo gain scaled wrong (loop gain 1.79–3.2);
- mass conversion errors (system mass error 6.4e-7);
- double-counted backflow fuel.

The conductor then started `solver-verify` on its own initiative: an adversarial verifier briefed
to not trust the author's tests. It measured all of the above for **$1.32, 4% of the run**, and the
physics agent fixed each one (energy balance 74–79% → 100.4%).

**No evidence that large contexts degraded the work.** The failed-call rate and repeated commands
by context size:

| Context | Calls | Failed calls |
|---|---:|---:|
| under 100k | 262 | 0.8% |
| 100–200k | 449 | 0.4% |
| 200–350k | 574 | 0.5% |
| 350–500k | 280 | 1.8% |
| 500k+ | 169 | 1.2% |

There is no trend in that table that supports claiming context rot. The defensible quality
finding is self-grading.

### 7. The latest request in the conductor did nothing

At 12:43 UTC the person asked for better graphics and sound and an inline-4 Honda VTEC engine. The
turn:
1. folded for 60 seconds (a 162k cold prompt);
2. reasoned for 48 seconds about whether the brainstorming skill or "use the harness" applied;
3. was logged `stopped` at 12:45:25 with no tool call and no reply.

That was 10–20 seconds *before* the server restart at 12:45:45. It needs sending again.

## What to do, in order

1. **Done the same day: the fold point is 367k, matching Claude Code** (§1). §2 turned out not to
   be a bug.
2. **Measure one real run under today's settings before changing anything else.** Those settings
   are fold at 367k, effort sent as a level, no output cap and replayed reasoning. The tree above
   predates most of them.
3. **Decide whether an independent check should end agent build work by default (§6).** It was the
   best value in the run, but it happened because the conductor chose it. It is a decision, not a
   bug.

Not recommended:
- persona wording to batch calls (§3);
- mid-conversation stripping of reasoning, results or file bodies (§4);
- a lower fold point for cost alone: 200k bought $3–6 on this run at three to six times the folds.
