---
name: designing-a-screen
description: "Use when mocking up a screen someone will look at and then want built."
---

# Designing a screen

A screen you draw goes on a **canvas**: a titled board beside the chat where every artboard is a
live frame. He compares them, clicks through the linked ones, turns the levers you gave each one,
points at an element and leaves stickies — and all of that comes back to you as the next brief. That is what this is for: the loop where you draft screens, he shows you what is
wrong by pointing at it, and you build the thing he settled on.

**The rest of this skill is in two halves, and the second one is the one that gets skipped.**
The format below is what makes a screen *draw*. It says nothing at all about whether the screen
is any good, and a screen can satisfy every rule in it — every colour a token, every gap on the
scale, every contrast ratio passing — and still look like nothing anybody chose. Judgment is the
other half, and it comes first, because it is a decision about what to draw rather than a rule
about how to write it down.

## Decide whether it is a mockup at all

In order of preference — the first that fits wins:

1. **Prose.** Most answers. If you can say it in three sentences, say it in three sentences.
2. **A ```mermaid diagram.** Structure, flow, how the pieces relate. Cheaper for you to write and
   faster for them to read than any picture of a screen.
3. **An animated diagram.** When what matters is the *order* things happen in. See
   `animating-a-diagram`.
4. **A design file, on the canvas.** Only when the thing being decided is what a screen should *look like*, and
   only when somebody is going to build it afterwards.

If nobody is going to build it, you are drawing a picture of an app rather than designing one.

## Read the system before you decide anything

```
design(action="read")
```

One call, and it answers with four things: the palette and type scale this product uses, **the
inventory of components already built for it**, **the conventions somebody wrote down about how
its screens go together**, and where all of that lives.

Do this first, every time, before the plan and long before the markup. Two of those four are the
difference between a set of screens and a product:

**The inventory is what you build out of.** A component is a part of this product that has
already been decided — a button, a card, a field, a table row — written once and named. Compose
the screen from the parts that exist and only invent the ones that do not. This is the entire
reason a codebase with a component library produces consistent interfaces and one without it
does not, and it is the same for you: screen four looks like screen one when it is made of screen
one's parts, and does not when you draw a fresh button from raw divs each time.

**Use a part by reference, never by copy.** In a plain `.html` page a part is a tag that points
at its file beside the system:

```html
<k-use name="button.primary" label="Save changes"></k-use>
<k-use name="panel" title="Coming up">
  <k-use name="row.detail" label="Rent" value="$1,500"></k-use>
</k-use>
```

Change the part's file and every screen that uses it changes. A pasted copy does not, which is
why copies drift: the same `button.primary` has been found in four versions across seven screens
of one product. `design` read gives each part's exact tag under `write`, with its props.
Attributes fill the part's `{{holes}}`; what you write inside goes where it has
`<k-slot></k-slot>`; `style` on the tag changes this one instance. In a `.dc.html` component the
same idea is `<dc-import>` (see the format below): a part is a sibling component file.

**The conventions are the house style.** Density, what the brand does and does not do, where the
primary action goes, decisions already argued out. They are prose because that is the shape
judgment comes in. Follow them; they outrank your own taste on this product, and where they
contradict the section below on what makes a screen look designed, they win — they are specific
and it is general.

**When a part or a rule turns out to belong to the product, put it back.**

```
design(
  action="update",
  components={"card.metric": {
    "html": "<div style=\"display:flex; flex-direction:column; gap:4px\"><span>{{label}}</span><strong>{{value}}</strong></div>",
    "use": "One number with its label."
  }},
  conventions="...the whole file, with the new line in it..."
)
```

A part's markup is one root element, with `{{holes}}` where screens differ and
`<k-slot></k-slot>` if screens put content inside it. It may carry its own `<style>` block, which
travels with it. It is saved as `.kith/design/components/card.metric.html`.

The trigger for a component is the second screen: the first time you need a card you draw one,
the second time you need the same card it is a part — add it, then replace the first screen's
copy too, so there is one card and not two. The trigger for a convention is the second
correction: when he tightens the same gap or moves the same button twice, that is not a note
about this screen, it is a rule about this product, and writing it down is the only thing that
stops you re-learning it next week. Merging is the default, so adding one part does not disturb
the rest.

**There is no system yet?** Then if this product is getting more than one screen, write one
before you draw: the palette, the type roles, the spacing scale. Four to six colours and three
or four type roles is a whole system on day one. Starting without it means every screen gets
its own values and there is nothing to make them agree later.

## The plan comes before the file

Before the first line of HTML, write the plan in your reply. Four parts, in this order, about a
dozen lines all told. It is short on purpose: it exists so that the decisions get made once,
deliberately, instead of being made one at a time by whatever came to hand while you were typing
markup.

**Subject.** What the product is, who is looking at this screen, and the one job the screen does
for them. If the brief did not say, decide, and say what you decided so they can correct it. A
scheduling tool for clinic receptionists and a trading terminal are not the same screen with
different words in it, and almost everything else in the plan follows from this line.

**Palette.** Four to six of the system's colours, each with what it is for — surface, panel, body
text, quiet text, the one accent, a state colour if the screen has states. A system with
twenty-one colours is not an instruction to use twenty-one. Decide here which one colour carries
emphasis on this screen, because everything else then has to stay out of its way.

**Type.** Which roles you are using and the hierarchy they make. Name the largest thing on the
screen and the smallest, and check there is a real gap between the levels — two steps of the
scale, not one. Three sizes used decisively beat six used tentatively.

**Structure.** The frame size this screen is for — `desktop`, `mobile`, or the pixels — then
six lines of ASCII, plus one sentence naming what the eye should hit first and why that is the
right thing for it to hit. Name which inventory components each region is made
of, and say plainly which parts you are having to invent — that list is the proposal for what
should go into the system afterwards.

```
┌──────────────────────────────────────┐
│ ▛ brand        nav nav nav    [btn]  │
├──────────────────────────────────────┤
│                                      │
│   HEADLINE ───────────                │
│   sub · sub                          │
```

**Then read the plan back and ask two questions.** First: would I have written this same plan
for any other product in this industry? Every part where the answer is yes is a default rather
than a decision. Second: does anything here contradict the conventions? Change those parts, say
in one line what you changed and why, and only then write the HTML.

## What makes a screen look designed

These are the things that separate a screen someone chose from a screen that assembled itself.
None of them are enforced by anything; all of them are visible at a glance.

**Space does the grouping, and it has to be unequal.** The single most common reason a screen
reads as flat is that every gap in it is the same number. Things that belong together sit
closer than things that do not — if the gap inside a card is 12, the gap between cards is 24 and
the gap between sections is 48. Two adjacent values do not group anything; you need a clear
step. When a screen feels undesigned and you cannot say why, this is usually it.

**Spend boldness in one place.** One element is the memorable thing — a headline, a number, an
image, one block of colour. Everything around it stays quiet and disciplined. A screen with
three bold moves has none, because they cancel. Before you attach it, find the one accessory to
remove.

**Hierarchy is several signals at once, on one thing.** The important element gets size *and*
weight *and* colour *and* the space around it. The unimportant ones get none of those — not a
smaller version of each. Most weak screens apply a little emphasis to everything.

**Structure carries information.** A border, a divider, a rule, an eyebrow, a number — each
should tell the reader something true about the content. A divider means these are separate
things. Numbered markers mean this is a sequence; if the content is not a sequence, they are
decoration wearing a uniform. Before adding a structural device, say what it tells someone.

**Write the real words.** Placeholder copy makes a design look generic faster than any colour
choice. Name things the way the user would say them, not the way the system stores them. A
button says what happens — "Save changes", not "Submit" — and the same action keeps that name
through the whole flow, so a "Publish" button produces a "Published" toast. Empty states are an
invitation to act, and errors say what went wrong and what to do, without apologising.

**Draw the states the screen actually has.** A list screen with no empty state, a form with no
error, a table with three tidy rows of perfect-length text — those are the parts a mockup
usually skips and the parts the build always needs. One realistic long name, one wrapped line,
one error, one empty state. It will look worse and be far more useful.

## Check the plan against the defaults

These are the moves that show up regardless of subject. Each is legitimate for *some* brief — if
the brief asks for one, give them it. What you should not do is spend a free choice on one.
Where the brief leaves an axis open, the tells to watch for on this surface are:

1. **One gap value everywhere.** 16 between everything, so nothing groups. The flex tell.
2. **The card kit.** Content chopped into identical rounded panels, one radius on everything
   regardless of hierarchy, the same soft shadow under each.
3. **Three in a row** for content that is not three of a kind.
4. **Template chrome.** A tracked-out ALL-CAPS eyebrow above every heading; meta joined with
   middle dots (`A · B · C`); `WORD — fragment` with a spaced em dash; `→` appended to button and
   link text; a monospace face for small labels.
5. **One accented word** in a headline, in italic or bold or the accent colour.
6. **The accent everywhere,** so nothing is accented.
7. **Numbered markers** (01 / 02 / 03) on content that is not a sequence.
8. **The system applied flat** — every colour at its named default, no tint, no depth, nothing
   that suggests the palette was looked at rather than enumerated.

Where the brief pins a direction, follow it exactly; the brief's own words always win.

## On the canvas

A canvas is a folder in his workspace, `~/Kith/canvases/<slug>/`: `canvas.json` lays it out, and
every artboard is a file beside it, drawn live in its own sealed frame. Every `canvas` call
answers with the folder and the layout. Work in this order:

1. **`open` it with a real title** — what the work is, not "Designs". The same title opens the
   same canvas again.
2. **Lay out the whole plan before writing any of it.** A `title1` note per row, then `add` every
   artboard you mean to draw, so he sees the plan as titled empty frames and can stop a wrong
   direction before you have spent it:

   ```
   canvas(action="open", title="Sign-in flow")
   canvas(action="note", notes=[{"text": "Sign in", "kind": "title1"}])
   canvas(action="add", artboards=[
     {"file": "sign-in.dc.html", "title": "Sign in", "size": "mobile", "interactive": true},
     {"file": "wrong-password.dc.html", "title": "Wrong password", "size": "mobile"}])
   ```
3. **Write the shared stylesheet first**, `styles.css` in the canvas folder: the palette, the
   type, the classes every screen repeats.
4. **Write the artboards one at a time.** Each draws within a second of being written; check it
   and look at it (below) before you write the next.
5. **End each row with a sticky saying why**: what the row tries and what to compare —
   `note` with `near` set to the row's id.

**One artboard per file, never several screens in one.** A file is one frame. Five boards
stacked in one page draw as one long frame he cannot compare, play or tweak. What they share
goes in the stylesheet, and every artboard links it: `<link rel="stylesheet" href="styles.css">`.
Relative links resolve inside the canvas folder, and nothing outside it is reachable.

**Directions are a row.** Several takes on one screen sit side by side in one row titled with the
question, the artboards titled A, B, C, D, and the sticky says what each one bets on.

**A rework is a new page.** When the answer is "start again", `pages` op add "Round 2" and draw
there; round one stays to compare against. A small fix edits the file in place.

**Sizes.** `desktop` 1440×900, `laptop` 1280×800, `tablet` 834×1194, `mobile` 390×844, `email`
720×900, or "600x800". Decide it first, because everything follows from it: a phone screen drawn
without a size comes back as a squeezed desktop. A device screen, a poster or an email is a
fixed frame: anything taller than its height is clipped, and the canvas marks it. A web page
gets `fill: true`, and its frame grows with its content.

**Linked screens play.** `interactive: true` on an artboard whose links go to other artboards
lets him click through the flow with Play.

**What comes back.** His stickies, the tweaks he saved, an element he picked and any frame that
failed to draw arrive at the head of his message as an `[On the canvas …]` line, and `canvas`
read lists what changed since you last looked. A pick names the element: change that one. A saved
tweak is a decision: keep it. A correction he makes twice belongs to the product: put it into the
conventions or the inventory with `design` update. Then build the thing he left you, not the
thing you drew.

To put a canvas in front of him again, `open` it, or `focus` one artboard. Never paste a screen
into your reply as an ```html fence: it is shown as source, not drawn.

## The artboard format

A new artboard is a `.dc.html` component; a plain `.html` page also works. The runtime that draws
a component is small and strict, and what it refuses shows as an error on the frame, in `canvas`
read and in the checker. This one draws:

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sign in</title>
<link rel="stylesheet" href="styles.css">
<script src="./support.js"></script>
</head>
<body>
<x-dc>
  <main class="screen" style="--accent: {{ accent }}">
    <h1 class="title">{{ heading }}</h1>
    <sc-if value="{{ error }}" hint-placeholder-val="true">
      <p class="error">{{ error }}</p>
    </sc-if>
    <label class="field">Email <input type="email" value="sara@example.com"></label>
    <button class="primary" onClick="{{ submit }}">Sign in</button>
    <a class="link" href="forgot.dc.html">Forgot your password?</a>
    <ul class="recent">
      <sc-for list="{{ recent }}" as="who" hint-placeholder-count="2">
        <li>{{ who.name }}</li>
      </sc-for>
    </ul>
    <dc-import name="legal" hint-size="390x48"></dc-import>
  </main>
</x-dc>
<script type="text/x-dc" data-dc-script data-props='{"accent": {"editor": "color", "default": "#2F6B5E", "section": "Colour"}}'>
class Component extends DCLogic {
  state = { tries: 0 };
  submit = () => this.setState({ tries: this.state.tries + 1 });
  renderVals() {
    return {
      accent: this.props.accent ?? "#2F6B5E",
      heading: "Welcome back",
      error: this.state.tries ? "That password is not right. Try again, or reset it." : "",
      recent: [{ name: "Sara Haddad" }, { name: "Omar Al-Rashid" }],
    };
  }
}
</script>
</body>
</html>
```

* **The template** is what is inside `<x-dc>`; `<script src="./support.js">` in the head runs it
  (the canvas adds it if missing, but keep it).
* **A hole is a lookup, never an expression.** `{{ user.name }}`, `{{ $index }}`, or a literal:
  `true`, `false`, a number, a quoted string. `{{ a + b }}` and calls are errors; anything
  computed comes from `renderVals()`. A name is looked up in the `sc-for` item, then
  `renderVals()`, then state, then props, then the component's own methods. A name found nowhere
  is an error. A null or missing middle key is an error too (`{{ row.badge.label }}` with no
  badge); only a missing last key on a real object (`{{ row.badge }}`) renders empty.
* **Attributes.** `x="text"` is a string, `x="{{ v }}"` the value itself, `x="a {{ v }} b"` text
  with it inserted. Events are camelCase, and the whole value is one hole naming a function:
  `onClick="{{ submit }}"`, `onChange`, `onInput`, `onDoubleClick`. `onChange` on a text field
  fires as he types. A written `value` on an input, select or textarea is where it starts.
* **`<sc-if value="{{ x }}">` and `<sc-for list="{{ rows }}" as="row">`** branch and repeat, with
  `{{ $index }}` inside a loop. Set the hints, `hint-placeholder-val` and
  `hint-placeholder-count`. Neither may sit directly in a `<table>`, `<tr>` or `<select>`: the
  HTML parser moves them out first. Draw a repeated table as a grid of divs, and write a
  `<select>`'s options out as its own `<option>` children.
* **`<dc-import name="legal">` mounts `legal.dc.html`** from beside this file; its other
  attributes become its props (`accent-color` arrives as `accentColor`). Never self-close it
  (`<dc-import />` swallows what follows) and never write a capitalised tag (`<Legal>`): HTML
  lowercases tags, so a component is only ever `dc-import`. Its `<head>` stays behind: a part's
  styles go in the shared stylesheet, or in a `<helmet>` inside its `<x-dc>`, which is moved into
  the page's head. A part file in the folder gets its own frame; `remove` takes it off and keeps
  the file.
* **The logic** is `class Component extends DCLogic` in plain JS, in a `text/x-dc` script after
  `</x-dc>`: `this.props`, `this.state`, `setState`, `componentDidMount`. No imports.
* **`data-props` declares the tweaks**: single-quoted JSON, so a `'` in it is `&#39;` and an `&`
  is `&amp;`. Each prop has an `editor` (text, color, int, float, range, boolean, enum with
  `options`), a `default` and a `section`. **A default never reaches `this.props`**, which holds
  only what he saved, so read every prop with its default in `renderVals()`, as `accent` above.
  `"$preview": "mobile"` sizes it only if the file already exists when it is added; in the order
  above you `add` first, so give `size` there.
* **Tweaks are levers, not copy, and few**: the accent, a density, which variant. Two or three
  things worth comparing live — never the headline's words.
* **A link to another artboard is `<a href="forgot.dc.html">`**, styled as the button if it is
  one; Play follows it. `#id` scrolls; an `https://` link asks him before it opens.
* **Network: stylesheets and fonts only**, from the common font CDNs (Google Fonts, jsDelivr,
  unpkg, cdnjs, Typekit, Bunny, rsms.me, Fontshare); others fall back to system fonts.
  Scripts, `fetch`, pictures, frames and forms may not; pictures and data are files in the
  canvas folder, linked relatively (`<img src="logo.svg">`), or a small `data:` URI.
* **The root fits the frame.** A fixed frame's root is exactly its size (`width: 390px;
  height: 844px`); a page's root is fluid, with no height.

A plain `.html` page gets no runtime, but does get the system's `--ds-*` tokens and its
`<k-use>` parts. In a component, the stylesheet declares the palette.

## Layout, colour and icons

**Layout is flex or grid. Never coordinates.** Not `position:absolute; top:340px; left:24px`: you
cannot see the page, so every number you invent is a guess you have no way to check. Let the
browser do the arithmetic — flex for rows and stacks, grid where rows and columns must actually
line up. An overlay — a badge on an avatar, a dropdown over a field — is positioned inside a box
that is `position: relative`.

**Colour is a token. Never a literal.**

```html
style="color: var(--ds-ink); background: var(--ds-panel)"
```

The tokens come from **the design system this product is in**, not from Kith; `design` read says
which, and the checker prints it on its first line. A plain page is given them:

* `--ds-<colour>` — every colour in the system, by its own name.
* `--ds-text-<role>-size`, `-weight`, `-tracking` — the type scale, by role.
* `--ds-radius-<name>`, `--ds-font-<role>`.

With no system anywhere you get Kith's own nine under the same `--ds-` names, plus the older
`--kith-*` spellings. A component is given nothing: write the system's values into `styles.css`
as custom properties (`:root { --ink: #1F2A28 }`), and use only those.

**The system is a file, and you may edit it** with `design` update. It is found
nearest-first — the project's folder, then his workspace, then any installed skill that carries a
brand — so a product with its own brand gets its own, and one without inherits. If a screen needs
a colour the system does not have, that is worth saying out loud rather than working around: a
colour you reach for three times in one screen belongs in the system. Propose it; do not quietly
add a local token and move on.

If the system lives **inside an installed skill**, it is a brand shared with whatever it was
authored for — a deck, a report — so an update gives this project its own copy seeded from it.
The read tells you when.

**You may define your own tokens.** A declaration like `--brand-shadow: 0 2px 8px
rgba(0,0,0,.08)` is how to carry a value the system has not named, and the checker does not count
it as a literal colour. The two namespaces you cannot take are `--ds-*` and `--kith-*`.

**Spacing follows the system's scale**, which the checker knows and measures against. With no
system that is 4, 8, 12, 16, 24, 32, 48, 64. Being *on* the scale is the rule; which step you
pick is the design, and picking one step for everything is how a screen goes flat.

**A design is measured in its own frame, never in a window.** `100vh`, `100vw` and their
relatives are lengths against whatever window the thing is being shown in, and a design is shown
in a frame on the canvas, at a zoom, beside other designs. A screen built on `min-height: 100vh`
comes out correct at the top and then a thousand pixels of nothing below it. Use `%`, `fr`,
`flex`, or a plain pixel height. The checker fails on any viewport unit.

**Icons come from the set.** Call `design` icons with what each one is for — `["home",
"calendar", "patients", "inbox", "more"]` in one call — and paste the `<svg>` each answer gives
you where the icon goes. They are one family (24px grid, one stroke weight) and take `color`
from their parent, so an icon inside a pine button is pine-on-white or white-on-pine without
you touching it. Then:

* **One size per context.** 16 inline with small text and in dense rows, 20 in buttons and
  toolbars, 24 in a tab bar. Pass `size`; do not scale them with CSS.
* **An icon sits in a flex row with its label** — `display:flex; align-items:center; gap:8px`
  — which is what puts it on the text's centre line instead of its baseline.
* **Navigation gets a label under or beside every icon.** An icon alone is for actions whose
  meaning is universal: close, search, more, a chevron.
* **The active item changes colour, not icon.** Same glyph, the accent colour, the label
  weighted up.

A Unicode symbol is not an icon — `⌂ ▦ ☰ ✚ ▾` render in whatever font the machine has, and no two
match. The checker's `icons` row names every one it finds. Neither is path data you wrote
yourself; if the set has nothing close, use a plainer word, or a text label.

## Check it, and then look at it

One command does both:

```
python3 <skill>/scripts/check_design.py ~/Kith/canvases/sign-in-flow/sign-in.dc.html
```

Several screens are still one command: name them all, or `~/Kith/canvases/sign-in-flow/*.dc.html`.
It draws a few at a time, so twelve take about as long as three; a shell loop over them is four times
slower. A clean one comes back as one line with its pictures, a faulty one as the rows to fix.

It draws the file the way the canvas does — at its board's size, with the tweaks he saved, its
stylesheet and imports resolved in the canvas folder, a component on the same runtime — and
reports what you cannot see: elements placed against the page, colours written as literals,
spacing off the scale, text failing contrast, which inventory components the screen is made of,
anything wider than what contains it or taller than a fixed frame, what the runtime refused, and
the height. It exits non-zero while any of that is outstanding, so you can chain it while you
iterate. Fix what it names; every one of those is something he would otherwise have to tell you.

**Do not do the checker's arithmetic in your head.** Contrast especially: it measures the
rendered text against what is *actually* behind it, which includes the tint, the overlay and
the inherited background, and you cannot know any of those until it renders. Computing WCAG
ratios by hand before the run costs a great deal and answers a question you were about to be
told the real answer to — and it is a different question, because your version compares the
two colours you had in mind rather than the two the browser produced. Write the screen, run
the checker, fix what it names.

**A clean run is not the bar.** The script says so itself: it is deliberately blind to whether
the thing looks good. Every check it runs is hygiene. A screen can pass all of them and be
completely forgettable, and if you treat exit zero as done, forgettable is what you will ship,
because passing the checker is the only part of this with a green light attached.

**So the run ends by looking.** It writes the pictures — a page at a wide and a narrow width, a
fixed frame at its own size — named on the line that starts with shot. Open them with
`read_file` — an image comes back to you as a picture — and then write three lines before you do
anything else:

* what your eye actually hits first;
* whether that is the thing the plan said it should be;
* the one thing you are going to change.

Then change it. A look that produced no change is a look you did not really take. Do this on
every pass, not only the first.

If the pictures come back as a note saying the model cannot see images, say that to the person
in your reply rather than quietly proceeding — on that model you are designing blind, and they
should know that the screen they are about to look at is one nobody has looked at yet.

**Do not go looking for another way to see it.** This script already has the page open; a web
server and a browser panel are three moving parts where one will do.
