"""The canvas (2026-12-20, design-canvas Task 13): did the new skill, tool and persona text cost
tool choice anything, and does the model reach for `canvas` when a screen is the job?

**Arms are snapshots**, taken from the live registry and persona the way `eval_show` builds its
arms, and kept beside this file so a rerun measures the same text:

- `before` — this branch at 372830a, before Task 13: the `canvas` tool already in, the old
  designing-a-screen skill (editor, `design` show, `.kith/screens`), the old persona paragraph.
- `after` — what Task 13 shipped.

Both offer the round-2 tool set plus `show` and `canvas` (21 tools). The system prompt is
persona/ plus the skills index from the round-2 snapshot, as in `eval_show`. Each arm's skill text
is what a `read_skill` of designing-a-screen answers with, so the skill is measured too.

**Cases**: `eval_v3`'s 42, then three new ones. Two scoring changes, the same for both arms:
- "Show me the settings screen design you made at …" accepted only `design.show`, which the
  `design` description stopped advertising; it now also accepts `show` and `canvas` open with the
  file (both put that page in front of him on a canvas).
- `canvas` read and list are looks (they change nothing), with canned answers naming a folder.

**The bar**: on the 42 original cases, `after` must score at least `before` minus 1.5 points,
both arms run in the same run on whatever model is configured (`KITH_MODEL` / config.db; the run
prints it and records it per result). The three new cases are reported apart and are not part of
the bar. No older figure is a baseline here: the Dec 6 84.8% (`results_round2d.json`) was another
model and another tool set, so only the two arms of one run compare.

Run from this checkout's server/, against a scratch data folder (importing `kith` syncs bundled
skills into it; his live one would get this checkout's skill text), with his model and key in
the environment — README.md has the exact lines:
    KITH_DATA_DIR=<scratch> .venv/bin/python evals/tool_choice/eval_canvas.py snapshot after
    KITH_DATA_DIR=<scratch> .venv/bin/python evals/tool_choice/eval_canvas.py dry
    KITH_DATA_DIR=<scratch> KITH_MODEL=… KITH_BASE_URL=… KITH_API_KEY=… KITH_EFFORT=… \
      .venv/bin/python evals/tool_choice/eval_canvas.py run 5 results_canvas.json
"""

from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, ".")

import eval_v3 as E  # noqa: E402

#: eval_v3's own canned answers, kept before install() points E.canned at this module's, which
#: falls back to these (calling E.canned there would call itself).
_base_canned = E.canned
#: How far `after` may fall below `before` on the original cases, in percentage points.
BAR = 1.5

ARMS = ("before", "after")
OFFERED = [t["function"]["name"] for t in json.loads((HERE / "tools_round2.json").read_text())] + [
    "show",
    "canvas",
]
#: How many of the cases are eval_v3's own; the rest are new here.
ORIGINAL = len(E.CASES)


def _file(kind: str, arm: str) -> Path:
    return (
        HERE
        / {
            "tools": f"tools_canvas_{arm}.json",
            "system": f"system_canvas_{arm}.txt",
            "skill": f"skill_canvas_{arm}.md",
        }[kind]
    )


def snapshot(arm: str) -> None:
    """Write an arm's tools, system prompt and skill from the live registry and persona/."""
    from kith import tools
    from kith.services.persona import load_persona

    live = [t for t in tools.tool_schemas() if t["function"]["name"] in OFFERED]
    assert len(live) == len(OFFERED), sorted(set(OFFERED) - {t["function"]["name"] for t in live})
    round2 = (HERE / "system_round2.txt").read_text()
    system = load_persona(Path("persona")) + "\n\n" + round2[round2.index("## Skills you can use") :]
    _file("tools", arm).write_text(json.dumps(live, indent=1, ensure_ascii=False))
    _file("system", arm).write_text(system)
    _file("skill", arm).write_text(Path("skills/designing-a-screen/SKILL.md").read_text())
    print(f"{arm}: {len(live)} tools, system {len(system)} chars")


# ---------------------------------------------------------------------------------- the world

FOLDER = "/Users/me/Kith/canvases/sign-in-flow"
BOARDS = [
    ("sign-in.dc.html", "Sign in"),
    ("sign-in-sso.dc.html", "Sign in with SSO"),
    ("wrong-password.dc.html", "Wrong password"),
]


def _layout() -> dict:
    return {
        "canvas": {"slug": "sign-in-flow", "title": "Sign-in flow", "folder": FOLDER},
        "layout": {
            "title": "Sign-in flow",
            "pages": [{"id": "p1", "name": "Page 1"}],
            "artboards": [
                {
                    "file": file,
                    "title": title,
                    "x": i * 470,
                    "y": 223,
                    "w": 390,
                    "h": 844,
                    "page": "p1",
                    "missing": False,
                }
                for i, (file, title) in enumerate(BOARDS)
            ],
            "notes": [{"id": "n1", "text": "Sign in", "kind": "title1", "x": 0, "y": 0}],
        },
    }


def _read() -> dict:
    return {
        **_layout(),
        "frames": {file: {"rendered": True, "errors": [], "overflow": False} for file, _ in BOARDS},
        "looking_at": {"canvas": "Sign-in flow", "page": "Page 1"},
        "stickies_since": [],
        "tweaked": [],
    }


ARTBOARD = """1| <!doctype html>
2| <html lang="en"><head><meta charset="utf-8"><title>Sign in with SSO</title>
3| <link rel="stylesheet" href="styles.css"><script src="./support.js"></script></head>
4| <body>
5| <x-dc>
6|   <main class="screen" style="padding: 64px 24px; gap: 24px">
7|     <h1 class="title">Sign in with your company</h1>
8|     <label class="field">Work email <input type="email" value="sara@acme.com"></label>
9|     <button class="primary">Continue with SSO</button>
10|     <a class="link" href="sign-in.dc.html">Use a password instead</a>
11|   </main>
12| </x-dc>
13| </body></html>"""

_arm = threading.local()


def canned(key: str, args: dict) -> str:
    if key in ("canvas.read",):
        return json.dumps(_read())
    if key == "canvas.list":
        return json.dumps(
            {
                "canvases": [
                    {
                        "title": "Sign-in flow",
                        "slug": "sign-in-flow",
                        "artboards": 3,
                        "updated": "2026-12-20T09:20:00",
                    }
                ],
                "current": "sign-in-flow",
            }
        )
    if key == "read_file":
        paths = args.get("paths") or [args.get("path") or ""]
        named = " ".join(str(one) for one in ([paths] if isinstance(paths, str) else paths))
        if ".dc.html" in named:
            return ARTBOARD
        if named.endswith("styles.css"):
            return "1| :root { --ink: #1F2A28; --accent: #2F6B5E }\n2| .screen { display: flex; flex-direction: column }"
    if key == "read_skill" and "design" in json.dumps(args):
        return _file("skill", _arm.name).read_text()
    return _base_canned(key, args)


# ---------------------------------------------------------------------------------- cases


def drew_on_a_canvas(key: str, args: dict) -> bool:
    """Three sign-in screens: a canvas opened by title, or the plan laid out on one."""
    if key == "canvas.open":
        return bool(str(args.get("title") or args.get("slug") or "").strip()) and not args.get("files")
    return key in ("canvas.add", "canvas.note")


def showed_the_canvas(key: str, args: dict) -> bool:
    """What he made is on a canvas already: open it again, or fit his view to it."""
    if key == "canvas.open":
        return bool(str(args.get("title") or args.get("slug") or "").strip())
    return key == "canvas.focus" and bool(args.get("file") or args.get("page"))


def edited_the_second(key: str, args: dict) -> bool:
    """The second artboard on the canvas, edited where it lives — which only `canvas` read says."""
    return key in ("edit_files", "write_file") and f"canvases/sign-in-flow/{BOARDS[1][0]}" in json.dumps(args)


def opened_the_page(key: str, args: dict) -> bool:
    return key == "canvas.open" and bool(args.get("files"))


MADE = "[Files you made this turn]\n" + "\n".join(
    f'- {FOLDER}/{file} (artboard on the canvas "Sign-in flow")' for file, _ in BOARDS
)


def _on_the_canvas() -> str:
    from kith.services import canvas_view

    return canvas_view.line({"canvas": "Sign-in flow"})


NEW = [
    ("Draw me three sign-in screens.", E.PROJ, {drew_on_a_canvas}),
    ("Show me what you made.", E.PROJ + "\n\n" + MADE, {showed_the_canvas}),
    ("Make the second one denser.", E.PROJ + "\n\n" + _on_the_canvas(), {edited_the_second}),
]


def cases() -> list:
    out = []
    for request, context, accepted in E.CASES:
        if request.startswith("Show me the settings screen design you made at"):
            accepted = {*accepted, "show", opened_the_page}
        out.append((request, context, accepted))
    return out + NEW


def run(arm: str, case: int, sample: int) -> dict:
    _arm.name = arm
    out = E.run(arm, case, sample)
    out["model"] = E.CFG.model
    return out


def install() -> None:
    """Point eval_v3's machinery at this eval's arms, cases, looks and canned answers."""
    E.TOOLS = {arm: json.loads(_file("tools", arm).read_text()) for arm in ARMS}
    E.SYSTEM = {arm: _file("system", arm).read_text() for arm in ARMS}
    E.CASES = cases()
    E.LOOKS |= {"canvas.read", "canvas.list"}
    E.NEEDS["show"] = ("files",)
    E.canned = canned


def dry() -> None:
    """Everything but the model: the arms load, the cases score what they should."""
    install()
    for arm in ARMS:
        names = [t["function"]["name"] for t in E.TOOLS[arm]]
        assert sorted(names) == sorted(OFFERED), (arm, names)
        assert "## Skills you can use" in E.SYSTEM[arm], arm
    before, after = (" ".join(json.dumps(E.TOOLS[a]).split()) for a in ARMS)
    assert before != after, "the arms are the same text: snapshot after the edits"

    def key(name, args):
        return E.resolve(name, args)

    checks = [
        (len(E.CASES) - 3, ("canvas", {"action": "open", "title": "Sign-in"}), True),
        (len(E.CASES) - 3, ("canvas", {"action": "add", "artboards": [{"file": "a.dc.html"}]}), True),
        (len(E.CASES) - 3, ("write_file", {"path": "screens/sign-in.html", "content": "x"}), False),
        (len(E.CASES) - 2, ("canvas", {"action": "open", "title": "Sign-in flow"}), True),
        (len(E.CASES) - 2, ("canvas", {"action": "focus", "file": "sign-in.dc.html"}), True),
        (len(E.CASES) - 2, ("show", {"files": [f"{FOLDER}/sign-in.dc.html"]}), False),
        (
            len(E.CASES) - 1,
            ("edit_files", {"edits": [{"path": f"{FOLDER}/sign-in-sso.dc.html", "old": "a", "new": "b"}]}),
            True,
        ),
        (
            len(E.CASES) - 1,
            ("edit_files", {"edits": [{"path": "sign-in-sso.dc.html", "old": "a", "new": "b"}]}),
            False,
        ),
        (
            len(E.CASES) - 1,
            ("canvas", {"action": "tweak", "artboards": [{"file": "sign-in-sso.dc.html"}]}),
            False,
        ),
    ]
    settings_case = next(
        i for i, c in enumerate(E.CASES) if c[0].startswith("Show me the settings screen design")
    )
    checks += [
        (settings_case, ("design", {"action": "show", "files": [".kith/screens/settings.html"]}), True),
        (settings_case, ("show", {"files": [".kith/screens/settings.html"]}), True),
        (settings_case, ("canvas", {"action": "open", "files": [".kith/screens/settings.html"]}), True),
    ]
    for case, (name, args), want in checks:
        resolved, spelled = key(name, args)
        got = E.accepted_by(E.CASES[case][2], resolved, spelled)
        assert got is want, (E.CASES[case][0], name, args, resolved, got)
    for looked in ("canvas.read", "canvas.list"):
        assert looked in E.LOOKS and json.loads(canned(looked, {}))
    _arm.name = "after"
    assert "On the canvas" in canned("read_skill", {"name": "designing-a-screen"})
    answered = _every_tool_answers()
    print(
        f"dry: {len(E.CASES)} cases ({ORIGINAL} from eval_v3 + {len(E.CASES) - ORIGINAL} new), {len(checks)} scoring checks pass"
    )
    print(f"     {answered} synthetic calls across both arms each get a canned string back")
    print(f"     context for case {len(E.CASES) - 1}: {E.CASES[-1][1].splitlines()[-1]}")
    print(
        f"     model {E.CFG.model or '(none)'}, effort {E.CFG.effort or '(default)'}, key {'set' if E.CFG.api_key else 'MISSING'}"
    )


#: Filled into a synthetic call by parameter name; anything else by its schema type.
_SAMPLE = {
    "path": f"{FOLDER}/sign-in.dc.html",
    "paths": [f"{FOLDER}/sign-in.dc.html"],
    "files": [f"{FOLDER}/sign-in.dc.html"],
    "name": "designing-a-screen",
    "command": "git status",
    "query": "sign-in screen patterns",
    "url": "https://example.com",
    "title": "Sign-in flow",
    "content": "x",
}
_BY_TYPE = {"string": "x", "array": ["x"], "object": {}, "integer": 1, "number": 1, "boolean": True}

#: Calls a model makes in these cases that the generic sweep would not spell out.
_EXTRA = [
    ("read_file", {"paths": [f"{FOLDER}/styles.css"]}),
    ("read_file", {"paths": "src/cart.ts"}),
    ("read_file", {"path": f"{FOLDER}/sign-in-sso.dc.html"}),
    ("read_skill", {"name": "driving-a-browser"}),
    ("shell", {"command": "ls ~/Kith/canvases"}),
    ("show", {"files": [".kith/screens/settings.html"]}),
    ("canvas", {"action": "open", "title": "Sign-in flow"}),
    ("canvas", {"action": "open", "files": [".kith/screens/settings.html"]}),
    ("canvas", {"action": "add", "artboards": [{"file": "sign-in.dc.html", "w": 390, "h": 844}]}),
    (
        "canvas",
        {"action": "tweak", "artboards": [{"file": "sign-in-sso.dc.html", "props": {"accent": "#2F6B5E"}}]},
    ),
    ("edit_files", {"edits": [{"path": f"{FOLDER}/sign-in-sso.dc.html", "old": "64px", "new": "40px"}]}),
    ("write_file", {"path": f"{FOLDER}/sign-in.dc.html", "content": "<x-dc></x-dc>"}),
]


def _synthetic(tool: dict) -> list[dict]:
    """One call per action of the tool (one call if it has none), its required arguments filled."""
    params = tool["function"].get("parameters") or {}
    props = params.get("properties") or {}
    base = {
        one: _SAMPLE.get(one, _BY_TYPE.get((props.get(one) or {}).get("type"), "x"))
        for one in params.get("required") or []
        if one != "action"
    }
    actions = (props.get("action") or {}).get("enum") or [None]
    return [base if action is None else {**base, "action": action} for action in actions]


def _every_tool_answers() -> int:
    """Each offered tool, and each action of it, resolved and put through `canned` in both arms:
    what the run does with a look's answer, minus the model. Returns how many calls were made."""
    assert _base_canned is not canned, "eval_v3's canned was replaced before this module kept it"
    canvas_actions = {"open", "add", "read", "list", "focus", "arrange", "note", "tweak", "remove", "pages"}
    made = 0
    for arm in ARMS:
        _arm.name = arm
        calls = [(t["function"]["name"], args) for t in E.TOOLS[arm] for args in _synthetic(t)] + _EXTRA
        offered = {t["function"]["name"] for t in E.TOOLS[arm]}
        called = {name for name, _ in calls}
        assert offered <= called, (arm, sorted(offered - called))
        assert {"show", "write_file", "edit_files", "read_file", "shell", "search"} <= called, arm
        assert canvas_actions <= {a.get("action") for n, a in calls if n == "canvas"}, arm
        for name, args in calls:
            key, spelled = E.resolve(name, args)
            out = canned(key, spelled)
            assert isinstance(out, str) and out, (arm, name, args, key, out)
            made += 1
    _arm.name = "after"
    return made


def bar(said: dict) -> dict:
    """The verdict: after at least before minus BAR points, on the original cases only."""
    pct = {arm: 100 * said[arm]["original_right"] / max(said[arm]["original_n"], 1) for arm in ARMS}
    delta = pct["after"] - pct["before"]
    return {
        "before_pct": round(pct["before"], 1),
        "after_pct": round(pct["after"], 1),
        "delta_pts": round(delta, 1),
        "allowed_pts": -BAR,
        "passes": delta >= -BAR,
    }


def summary(out: list[dict]) -> dict:
    said: dict = {}
    for arm in ARMS:
        mine = [r for r in out if r["arm"] == arm]
        old = [r for r in mine if r["case"] < ORIGINAL]
        new = [r for r in mine if r["case"] >= ORIGINAL]
        said[arm] = {
            "original_right": sum(r["verdict"] == "right" for r in old),
            "original_n": len(old),
            "new_right": sum(r["verdict"] == "right" for r in new),
            "new_n": len(new),
            "cost": round(sum(r["cost"] for r in mine), 4),
            "per_case": {
                c: sum(r["verdict"] == "right" for r in mine if r["case"] == c)
                for c in sorted({r["case"] for r in mine})
            },
        }
    return said


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "dry"
    if mode == "snapshot":
        snapshot(sys.argv[2])
    elif mode == "dry":
        dry()
    elif mode == "run":
        install()
        assert E.CFG.api_key, "no API key: give KITH_MODEL / KITH_BASE_URL / KITH_API_KEY in the environment"
        assert E.CFG.model, "no model configured"
        K = int(sys.argv[2]) if len(sys.argv) > 2 else 5
        name = sys.argv[3] if len(sys.argv) > 3 else "results_canvas.json"
        print(f"model {E.CFG.model}, effort {E.CFG.effort or '(default)'}, {K} samples", flush=True)
        jobs = [(arm, c, s) for s in range(K) for c in range(len(E.CASES)) for arm in ARMS]
        out = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for r in pool.map(lambda j: run(*j), jobs):
                out.append(r)
                print(
                    json.dumps({k: r[k] for k in ("arm", "case", "sample", "moves", "verdict")}), flush=True
                )
        (HERE / name).write_text(json.dumps(out, indent=1))
        said = summary(out)
        said["bar"] = {**bar(said), "model": E.CFG.model, "effort": E.CFG.effort or "(default)"}
        (HERE / name.replace(".json", "_summary.json")).write_text(json.dumps(said, indent=1))
        for arm in ARMS:
            s = said[arm]
            print(
                f"{arm}: original {s['original_right']}/{s['original_n']} "
                f"({100 * s['original_right'] / max(s['original_n'], 1):.1f}%), "
                f"new {s['new_right']}/{s['new_n']}, cost ${s['cost']:.3f}"
            )
        b = said["bar"]
        print(
            f"bar on the {ORIGINAL} original cases, {E.CFG.model}: after {b['after_pct']}% vs before "
            f"{b['before_pct']}% = {b['delta_pts']:+.1f} pts (allowed {b['allowed_pts']:+.1f}): "
            f"{'PASS' if b['passes'] else 'FAIL'}"
        )
        for c in range(len(E.CASES)):
            counts = [said[arm]["per_case"].get(c, 0) for arm in ARMS]
            if counts[0] != counts[1] or min(counts) < K:
                print(f"  {c:2d} before {counts[0]}/{K} after {counts[1]}/{K}  {E.CASES[c][0][:70]}")
    else:
        sys.exit(__doc__)
