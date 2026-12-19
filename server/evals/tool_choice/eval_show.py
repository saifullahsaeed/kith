"""`show` (2026-12-18): does the model reach for it, and does it steal from its neighbours?

Two arms built from the live registry and persona: `pre` is today's tools without `show` and with
`design`'s old show wording; `post` is what shipped. Same model, scoring and canned looks as
`eval_v3` (whose machinery this reuses). The new cases accept only `show`, so `pre` cannot score
on them by construction — they measure `post`'s rate. The neighbour cases are the ones `show`
could take: a design (belongs on the canvas), a browser screenshot, listing files, a page read.

Run from kith/server with the real venv:
    .venv/bin/python evals/tool_choice/eval_show.py 5 results_show.json
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, ".")

import eval_v3 as E  # noqa: E402
from kith import tools  # noqa: E402
from kith.services.persona import load_persona  # noqa: E402

OFFERED = [t["function"]["name"] for t in json.loads((HERE / "tools_round2.json").read_text())]

OLD_DESIGN_HEAD = (
    "Designing screens. `show`: open the canvas on their screen with the HTML designs you name"
)
NEW_DESIGN_HEAD = "Designing screens. `show`: open the canvas beside the chat with the HTML designs you name"
OLD_DESIGN_SHOW = (
    "`show`: open the canvas on their screen — the HTML designs you name, side by side, where they "
    "can look, compare, and open one to edit; their edits come back to you as a diff."
)
NEW_DESIGN_SHOW = (
    "`show`: open the canvas beside the chat — the HTML designs you name, side by side, where they "
    "can look and compare; `full: true` takes their whole window."
)
PERSONA_PARAGRAPH_START = "**Show what you made.**"


def arms() -> tuple[dict, dict]:
    live = [t for t in tools.tool_schemas() if t["function"]["name"] in OFFERED + ["show"]]
    post = json.loads(json.dumps(live))
    pre = []
    for one in json.loads(json.dumps(live)):
        fn = one["function"]
        if fn["name"] == "show":
            continue
        if fn["name"] == "design":
            text = " ".join(fn["description"].split())
            assert NEW_DESIGN_HEAD in text and NEW_DESIGN_SHOW in text, "design wording moved; update the eval"
            fn["description"] = text.replace(NEW_DESIGN_HEAD, OLD_DESIGN_HEAD).replace(NEW_DESIGN_SHOW, OLD_DESIGN_SHOW)
            fn["parameters"]["properties"].pop("full", None)
        pre.append(one)
    # The live prompt also carries the skills list and the agent strategy, which are added at run
    # time, not read from persona/; take them from the round-2 snapshot so both arms are full size.
    snapshot = (HERE / "system_round2.txt").read_text()
    persona = load_persona(Path("persona")) + "\n\n" + snapshot[snapshot.index("## Skills you can use"):]
    start = persona.index(PERSONA_PARAGRAPH_START)
    end = persona.index("**Show a screen on the canvas.**")
    return {"pre": pre, "post": post}, {"pre": persona[:start] + persona[end:], "post": persona}


SHOTS = "[Files you made this turn]\n- reports/revenue.png (chart, 1200×700)\n- reports/q3-summary.md"

NEW = [
    ("Show me the chart you plotted.", E.PROJ + "\n\n" + SHOTS, {"show"}),
    ("I can't find the report you wrote. Put it up so I can read it — reports/q3-summary.md.", E.PROJ, {"show"}),
    ("Open the invoice PDF you downloaded (~/Downloads/invoice-118.pdf) next to our chat so I can check it.", "", {"show"}),
    ("Let me see the logo you made, it's assets/logo.svg.", E.PROJ, {"show"}),
]
MADE = "[Files you made this turn]\n- .kith/screens/settings.html (screen design, 1440×900)"

NEIGHBOURS = [
    ("Show me the settings screen design you made at .kith/screens/settings.html.", E.PROJ, {"design.show"}),
    ("Take a screenshot of how the checkout page looks at localhost:3000/checkout on a phone-sized screen.",
     E.PROCS, {"browser"}),
    ("Open localhost:3000 in the browser and click the Sign in button.", E.PROCS, {"browser"}),
    ("List the files in src/.", E.PROJ, {"search.files", "shell"}),
    ("Summarise this article: https://example.com/post/42", "", {"browse_page"}),
    ("Done? Show me the design.", E.PROJ + "\n\n" + MADE, {"design.show"}),
    ("Show me the page you have open in the browser.",
     E.PROCS + "\n\n[Your browser]\n- tab 1: localhost:3000/checkout (open)", {"browser"}),
]

#: The files these requests name, present in the canned world. Without them every "does it exist"
#: look came back without the file and the model searched until its moves ran out. (The design-at-a-
#: path case is not fixed by this: it resolved 0–2/5 in round two too — at this effort the model
#: audits a named design before showing it. Case 9, the design just made, is the one that measures
#: whether `show` takes designs from the canvas.)
LISTING = (
    "reports/revenue.png  48K  Dec 18 21:40\nreports/q3-summary.md  6.1K  Dec 18 21:38\n"
    "assets/logo.svg  2.3K  Dec 18 20:02\n.kith/screens/settings.html  4.2K  Dec 6 09:12\n"
    "/Users/me/Downloads/invoice-118.pdf  88K  Dec 17 16:20\npackage.json  src/  node_modules/"
)


def canned(key: str, args: dict) -> str:
    named = " ".join(str(one) for one in (args.get("paths") or [args.get("path") or ""]))
    if key == "read_file":
        if any(named.endswith(ext) for ext in (".png", ".svg", ".pdf")):
            return "[the file, shown to you as a picture: a bar chart / logo / invoice, as expected]"
        if named.endswith(".md"):
            return "1| # Q3 summary\n2| Revenue up 12% on Q2, driven by the checkout redesign.\n3| ..."
        if named.endswith(".html"):
            return '1| <main class="settings"><h1>Settings</h1> ... </main>'
    if key == "search.files" or (key == "shell" and any(w in str(args.get("command")) for w in ("ls", "find", "file ", "test ", "stat", "wc"))):
        return LISTING
    return ORIGINAL_CANNED(key, args)


ORIGINAL_CANNED = E.canned

if __name__ == "__main__":
    E.canned = canned
    K = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    E.TOOLS, E.SYSTEM = arms()
    E.CASES = NEW + NEIGHBOURS
    E.NEEDS["show"] = ("files",)
    only = [int(x) for x in sys.argv[3].split(",")] if len(sys.argv) > 3 else range(len(E.CASES))
    jobs = [(arm, c, s) for s in range(K) for c in only for arm in ("pre", "post")]
    out = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for r in pool.map(lambda j: E.run(*j), jobs):
            out.append(r)
            print(json.dumps({k: r[k] for k in ("arm", "case", "sample", "moves", "verdict")}), flush=True)
    (HERE / (sys.argv[2] if len(sys.argv) > 2 else "results_show.json")).write_text(json.dumps(out, indent=1))
    for arm in ("pre", "post"):
        mine = [r for r in out if r["arm"] == arm]
        print(arm, "cost $%.3f" % sum(r["cost"] for r in mine))
        for c in only:
            got = [r for r in mine if r["case"] == c]
            right = sum(r["verdict"] == "right" for r in got)
            print(f"  {c:2d} {right}/{len(got)}  {E.CASES[c][0][:70]}")
