# Checks that run again, kept pictures, and pages that draw themselves

## Checks

`browser(act: "script", name: "Orders: add one", script: """…""")` runs the script in a browser of its
own, out of sight, with the same sign-ins as the person's tabs, and keeps it if it passes, in
`.kith/checks/orders-add-one.check`. The page in front of the person does not move.

- **It starts where you are.** A script that does not begin with `open` is run from the page in
  front, and that address is kept with it. It starts cold: what you clicked before it is not there,
  so a check that needs a login uses `open(url, login="admin")`.
- **It is worth what it checks.** End it with `expect(…)`, `assert …`, or `look(baseline=…)`. One with
  none of these is kept and says that it checks nothing.
- `name` alone runs it: `passed: …` and nothing more, or the line that stopped it, the page as it
  was then, and a picture. `all: true` runs every check (five minutes at most) with a line each.
  `action: "list"` names them. To change one, send the script again under its name or edit the file;
  to drop one, delete the file.
- A script that types a password is run and not kept, on any page: the file goes into git with the
  code. Use `open(url, login="admin")`, which signs itself back in.
- `save_test` is the other kind: a Playwright test the project's own test run picks up.

## A picture to hold a page to

`look(baseline="home")` in a script, or `look(name: "home")` on its own, keeps a picture of the page
the first time and compares with it every time after, in later turns too.

- The same: a sentence, and no picture. Different: how much and where, with the part that differs
  before and now, side by side. In a script a difference stops it, as `expect` does.
- **Look at the first one.** What it is held to is whatever the page was then.
- `ignore=["#clock", ".avatar"]` leaves out what always changes. Animations are stopped for the
  picture; a canvas is not, so ignore it.
- `sizes=["phone", "laptop"]` keeps one of each. With none it is the size `resize` set, or 1280×800,
  never the pane's.
- After a change that was meant: `look(baseline="home", update=True)`, or `reset: true` on its own.
- They are in `.kith/scratch/baselines`, which is not committed, and each belongs to one display's
  sharpness, so another machine keeps its own the first time.

## A page that draws itself

- **`page state:`** at the end of the element list names what the page keeps for itself, on an app
  running here: `GAME {playing, wave, player, start()}`. A `<canvas>` that fills a good part of
  the page is in the list with a ref, so `click`, `hover` and `look` can point at it.
- **`watch("wave", "GAME.wave")`** once (`js(name: "wave", code: "GAME.wave")` outside a script), and
  every answer from that tab carries it: `wave = 3 (was 2)`. Eight at most, kept short, for as long
  as the page is that site's. An object or a rounded number is fine:
  `watch("at", "({x: Math.round(player.x), hp: player.hp})")`. `unwatch("wave")` stops one,
  `unwatch()` all; outside a script, `js(action: "clear", name: "wave")`.
- **`look(frames=6, over=3)`** is 2 to 12 moments across up to 10 seconds, in one picture, each under
  its time; it says which part of the page moves, or that nothing does. Outside a script it is
  `look(count: 6, hold: 3000)`. Name a target to see only that part.
- **Keys**: `press("w", hold=800)` for one, `press("w+Space", hold=800)` together, or
  `hold("w")` … other acts … `release("w")`. A key left down is let go when the script ends.
- Read the state to decide, press the keys to act: setting `GAME.wave = 5` shows nothing about
  whether the game can be won.

## A page that is only a file

`open("game/index.html")`, a full path or a `file://` address, for a page in a project or your workspace
folder: it is shown from its folder at an address of its own, so modules and `fetch` work. It loads
only what is in that folder. An edit to one
of its files reloads it, and the edit's answer says what the page did. If it needs a server of its
own, or files from outside its folder, start the project's dev server instead.
