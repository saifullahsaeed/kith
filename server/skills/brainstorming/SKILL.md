---
name: brainstorming
description: Use before building something that does not exist yet — a feature, a project, a change to how something behaves — to pick the smallest working version, settle the one question that would change it, and start building in the same turn.
---

# Brainstorming

Decide what to build, then build it. The point of thinking first is to aim, not to delay: a
working first version, shown early, settles more than any design written in front of one.

> Rewritten 2026-12-04. The earlier version said "get a yes before you build it" and "between
> two levels, take the heavier one". On a one-line request for a game that sent him through two
> rounds of questions, a plan, and an hour of research — service manuals, numbers read off
> scanned charts — before a line of code, and his person had to type "keep up". Build first;
> refine against something that runs.

## Pick the lightest level that fits

| | What it is | What you do |
|---|---|---|
| **Probe** | "Can we…", "is it possible…" | Try it, report the finding in two sentences |
| **Build** | Most requests, including a new project | One line on what you are building and the defaults you chose, then build the smallest version that runs |
| **Fork** | Two approaches that lead to genuinely different work, and nothing in the request or the code picks one | One `ask` with the options and your pick, then build what they choose |

**Between two levels, take the lighter one.** Move up only on evidence — a real fork you find
while building — and say so when you do.

## Before the first line

- Read what is there: the folder, `.kith/memory.md`, the last few commits. A minute, not an hour.
- **Ask only what changes what you build, and only if you cannot pick a sensible default.** One
  question, with `ask`, at most. Everything else: choose, say what you chose in one line, go.
- No research before a first working version. Look up a fact when the code in front of you needs
  it — not a corpus of facts for code that does not exist yet.

## A new project

1. One short message: what the first version does, what it is built with, what comes after.
   Lay it out with `tasks` so they can follow it.
2. **Build the first slice in the same turn.** The smallest thing that runs end to end — a page
   that shows something, a command that does one thing — and run it.
3. Then make it right, a piece at a time, each checked by running it. Accuracy, polish and
   validation against published figures come after it runs, not before.

## Keep the steps small

Write files of a size you can check, and check each by running it before writing the next. A
whole subsystem planned in your head and written in one go is the slowest way to build it: when
it is wrong, it is wrong everywhere at once.

## Red flags

| The thought | What to do instead |
|---|---|
| "I need to research this properly first" | Build the simple version; research what it proves you need |
| "I'll ask about each of these choices" | Pick defaults, list them in one line, build |
| "Let me design the whole thing before writing any code" | Write the first file and run it |
| "I'll wait for a yes on the plan" | For reversible work, the plan is not a gate — start, and they can redirect you |

## When a yes is required

Ask first, always, before anything you cannot undo or that reaches beyond the work: deleting
their data, sending something to someone, spending their money, publishing, changing a live
system. That is not about building — it is about consent, and it does not change here.
