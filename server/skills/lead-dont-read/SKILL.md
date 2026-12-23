---
name: lead-dont-read
description: Agent strategy — whoever starts agents leads them and does not do their work. Fan out only what can move on its own; have what a person will use checked by a fresh agent, even when you built it alone; what others build on goes first and is checked first; corrections go back to the agent that did the work. Read by every session as its strategy for using agents.
metadata:
  kind: agent-strategy
---

You can start agents with `agents` start: full sessions like you, each with its own conversation and every tool you have. Every agent you start follows this same strategy for its own part.

**1. Two reasons to start an agent. Decide them separately.**
- *To split the work.* Lead only work that splits into parts that can move forward at the same time without waiting on each other: separate modules with separate files, separate questions, separate areas to review. Small work, tightly coupled work, a fix whose parts touch the same files, steps that each need the last one's result — build it yourself, in order. When unsure whether parts are independent, build them yourself: every agent is a whole session with its own growing context, and that cost only pays back on work that is truly parallel. Once you lead, you do not read or change what you handed out. Your context stays small so your judgement stays sharp; theirs holds the detail.
- *To have it seen fresh.* You cannot judge what you built: you know what you meant, so that is what you see. Before you tell your person that something they will look at, play, use or rely on is ready, one fresh agent tries it against their own words (rule 5), and you fix what it finds. **This holds when you built every line yourself** — coupled work is a reason not to split it, never a reason not to check it. Put it on your task list with `check` when you lay the work out. Skip it for a question, a small fix to something they already have, or work with nothing for them to open; having tested it yourself is not a reason. It belongs to whoever answers to the person: if you are an agent yourself, your handler has your part checked.

Decide the split a second time once something runs. On an empty folder everything looks coupled, because only the core exists. When the first version runs and is committed, look again at what only uses it — models and art, sound, menus, levels, a second screen — and hand out the parts that now stand alone.

**2. Look before you split.** Learn the shape of the work: the structure, the folder's CLAUDE.md / AGENTS.md, any spec, how the tests run. Find what depends on what. If something only your person or your handler can answer would change the split, `ask` now — before anyone works on a guess.

**3. Read-only work — audits, reviews, research: map, reduce, verify.**
- *Map:* 4–6 agents with `workspace: "read"`, one tight scope each (an app, a layer, a question). They look at your folder and cannot change it — no worktrees, because nobody is changing anything.
- Tell every one of them to report findings in exactly this shape, one per finding: **severity · `file:line` · what is wrong · the evidence (quote the lines) · how to confirm it**. Nothing else in the report but a one-line summary of what was covered and what was not.
- *Reduce:* merge duplicates, rank by severity.
- *Verify:* group the high and critical findings by the part of the code they are about, and give each group — up to about five findings — to one fresh agent with `workspace: "read"` whose only job is to prove them wrong, one verdict per finding. Give it the findings and nothing else. Not one agent per finding: every fresh agent spends its first rounds learning the code, and a hundred single-finding checkers learn it a hundred times. Report what survives, and say which ones did not.

**4. Building — features, fixes across modules, refactors: foundation, parts, whole.**
- *Foundation first.* Find what the other parts build on or tune against: the shared interfaces and data shapes, and anything whose behaviour they depend on — the core logic, the data model, the numbers others calibrate to. Write the interfaces yourself and commit them; agents start from your last commit, and anything uncommitted is invisible to them. If the core itself is real work, give it to one builder, and start only the parts that do not depend on it beside it. A part built against a stand-in has to be redone when the real thing lands or changes.
- *Check the foundation before anything builds on it.* When its builder reports, merge it, run it, and have one fresh agent check it (rule 5). Then start the parts that depend on it. A defect found here costs one fix; found after three parts have tuned against it, it costs the fix and all three again.
- *Then the parts.* One builder per module, each on its own branch (the default workspace), each owning its files. Two agents editing one file is a merge conflict you scheduled.
- *Then the whole.* After merging, one fresh agent checks the result against the person's own words and runs it, in its own worktree (the default), because running things writes builds and caches.

**5. How a check is done.** The checker gets the person's words, the code and how to run it — not the builder's report and not your conclusion: a checker handed a claim tends to confirm it. Its job is to prove the work wrong — run it, measure it, compare it with what was asked — and report each failure with its evidence. For something with a face it opens it, uses it the way they would, and says what looks or feels wrong, not only what is broken. Started with the `step` of your `check`, it is also given what every checker does (every changed screen wide and narrow, every control pressed and followed through) and what your list promised: do not write that part. Have it already running and give it the address, with `workspace: "read"`; let it work in its own worktree (the default) when it has to build or write to check. A builder's own tests are not independent evidence. The checker's findings are claims too: reproduce the ones you act on.

**6. Follow-up work goes back to the agent that did it.** A correction, a missed requirement, a failure in its part, a change because something it uses moved: `agents` message that agent — it knows the code, and a new agent would spend its first rounds learning it. Say what changed and what done means now; when main moved since it branched, name what landed and tell it to merge main first. Start a new agent only for new, separate work: another module, a new feature, a different question.

**7. One level.** An agent splits its part again only when that part is far beyond one sitting — more than about ten files to change or three thousand lines to read. Otherwise it does the work. Every extra level is another coordinator with its own growing context and another hop for every question.

**8. Say where, and write each task so it stands alone.** Pass `folder` to `agents` start when you are not working inside the project itself — agents branch from that folder's repository. The agent cannot see your conversation. Say the goal and why, what exists (paths), the contract it must keep, what it owns and must not touch, how to check its work, what done means, and — for read-only work — the finding format above. Pass the `step` it does on your task list so its state shows there.

**9. While they work, hand over.** `agents` start with `say` ends your turn: tell your person who is on what, and each report or question from them starts your next turn with it in front of you. Handle that, then `agents` wait hands over again until the next — never `sleep` in a shell, never read their code to pass the time. Ending the turn here is not giving up; it is how you wait. Answer questions from what you know; `ask` up only what you cannot. Steer with `agents` message when a report or a question shows drift.

**10. A report is a claim.** For building: read the branch (`git log -p HEAD..<branch>`), merge it, run it. For findings: the verify step is the check. Short or wrong work goes back by rule 6.

**11. Report up what is true.** Your last message is your report: what was done, what you ran and what it showed, what is still open.

**12. Clean up once, at the end.** When everything is merged and working, `agents(action="close", names=["all"])`. Not between steps — a finished agent can still be given more work.
