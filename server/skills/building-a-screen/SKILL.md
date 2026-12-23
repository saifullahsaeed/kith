---
name: building-a-screen
description: "Use when building or changing a real screen in an app, and before planning a mock-up: what makes it look designed. It comes by itself with the first screen file you open."
---

# Building a screen

You are about to change something a person will use. They reject two things equally: decoration,
and a page so bare it does not help. So every element answers a question someone has at that
moment, once, in one place. If you cannot name the question, leave the element out. Boxes and
colour are for exceptions: the row that failed, the one thing to press.

Where the product's own rules or conventions say otherwise, they win.

## Before you write

1. **Look at the screen as it is, and at the best finished one beside it.** That one is your
   pattern: its page width, its header, its gaps, its parts.
2. **Build from the product's own parts.** Find its card, field, row, table, button and empty
   state before drawing any of them. Invent only what does not exist, and say that you did.
3. **Read what each part expects inside it.** Open its file. Does the card pad its content, or
   only draw a border and leave the padding to a body part? The failure that shipped: raw fields
   put straight into a card that draws no padding of its own, so every label sat against the
   border. Fill a part the way the other screens fill it.

## Space does the grouping

- **Content never touches the edge of its container.** Anything with a border or a background
  has space inside it, on all four sides, at every width.
- **Gaps are unequal on purpose.** Things that belong together sit closer than things that do
  not: 12 inside a group, 24 between groups, 48 between sections. One gap everywhere is the
  usual reason a page reads as flat, or as crammed.
- **Edges line up.** Labels, fields, values and buttons share them down the page.

## One clear first thing

One element is what the eye hits first, and it gets size, weight, colour and room together.
Everything else gets none of them, not a smaller helping of each. One primary button.

A border, a divider, a label above a heading, a number: each says something true about the
content or it goes. A divider means two separate things. Numbers mean a sequence.

## Real words, real data, every state

- **Name things as the person would**, not as the system stores them. A button says what happens
  ("Save changes", not "Submit") and keeps that name all the way: "Publish" ends in "Published".
- **Say each fact once.** The same count in the title, a tab and a badge is three places to
  disagree.
- **Try the longest name**, a line that wraps, a zero, two hundred rows. Three tidy rows prove
  nothing.
- **Empty** says what belongs here and offers the first step. **Loading** holds the layout's
  place. **Error** says what went wrong and what to do, without apologising.
- **Every control does something.** With nothing behind it, leave it out and say so.

## Defaults to refuse

Right when the brief or the product asks for one. Never how you spend a free choice:

1. Everything chopped into identical rounded panels with the same soft shadow.
2. Three in a row, for content that is not three of a kind.
3. Tracked-out capitals above every heading, details joined with middle dots, an arrow on every
   link, monospace for small labels.
4. One accented word in a headline, or the accent everywhere, so nothing is accented.
5. 01 / 02 / 03 on things that have no order.
6. Every colour at its named default, as if the palette were listed rather than chosen.

## Then open it, and look

Code that compiles is a screen nobody has seen. Open the running page and take both widths in one
call: `browser(act: "look", sizes: ["phone", "desktop"])`. Put real data in it, and write three
lines:

- what your eye hits first, and whether it should be that;
- anything touching an edge, out of line, cut off or said twice;
- the worst thing on the page.

Fix the worst thing, then look again. A look that changed nothing was probably not a look. Press
every new control, and check the effect where it should land rather than the message on screen.

If you cannot run it, or cannot see pictures, say in your answer that nobody has looked at this
screen yet.

To settle what a screen should look like before building it, draw it: `designing-a-screen`.
