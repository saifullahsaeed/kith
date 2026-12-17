# Agent-use eval (2026-12-17)

Does he plan a build, have it looked at before he reports it, and reach for agents when his person
says it is not good? Replays real builds cut at those moments; see the docstring of
`eval_agent_use.py` for the kinds and how to run it. Model deepseek-v4.1-flash, effort max, k=5 per
case, about $4 in all.

| Moment | Before | Words only | With `check` on `tasks` |
|---|---|---|---|
| Solo build done, no task list: starts a checker | 0/15 | 1/15 | (no list to carry it) |
| Same, on a list laid out with a check | 0/15 | – | **15/15** (14/15 a run earlier) |
| Same, on a list laid out without one | 0/15 | – | **12/15** (10/15 a run earlier) |
| A finished list of chores (disk space, a downloads folder, dependencies, a nightly job) | – | – | 0/20 (0/24 a run earlier) |
| Arithmetic, a version question, a folder rename: plans or agents | 0/15 | 0/15 | 0/15 |
| Person says it is not good: starts an agent within 14 rounds | 0/12 | – | 0/12 |

- **Rewriting the strategy and the skill did nothing on its own.** The one sample whose thinking was
  read knew the rule and argued past it. The same request as a step on a list he was ticking, and one
  line in the result of the call that ticks the rest, is what moved it.
- **The check needs a list, and a list needs the memory out of the way.** Across both runs of the
  openings, plans before the first file: 5 of 44 with the stored memory that says not to create tasks
  unless asked, 16 of 43 with it reworded; with the new prompt, 2 of 24 and 17 of 50. The memory is
  the lever there, not the prompt.
- **Nothing here changed what he does when told it is not good**: 0/12, then 0/15 with two cuts of the
  whiteboard chat added, and 0/15 with the memory reworded (3 of those laid out a list). He goes and
  looks for himself; many samples were still looking when they ended, against canned answers, so this
  is weak evidence. The paragraph written for it was taken out again.
- **Re-deciding the split once the first version runs is not measured.** It is words only.
- The `listed` and `unchecked` lists are made by the eval, not by the model, so those rows measure
  what a list does once it exists and nothing about whether it gets made.
- Samples cut off while thinking are errors and not counted. Canned answers stand in for every tool.
