"""Before/after tool-description test on Kith's own model.

Same requests, same model, same settings; the only difference between the arms is the tool set
(old 46 vs merged 31) and the system prompt that went with each. Scores the FIRST thing the model
does: which tool and action it picks (or answering in text), and whether the arguments are usable.

Run from kith/server with the real venv; reads the model, key and effort through Kith's own config
and never prints the key.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, ".")
from kith import config as kconfig
from kith.tools import aliases

HERE = Path(__file__).parent
K = int(sys.argv[1]) if len(sys.argv) > 1 else 3

AGENTS = "[Your agents — their reports arrive on their own]\n- api: working, branch `kith/api-1a2b`\n- ui: working, branch `kith/ui-3c4d`"
PROCS = "[Background processes]\n- dev-server: running `npm run dev` in ~/Kith/shop, port 3000"
PROJ = "# The project you are in — #7 Shop\nFolder: `~/Kith/shop` — relative paths land here."

# (request, context, accepted first moves). "TEXT" = answer without a tool.
CASES = [
    ("Where is the function `apply_discount` defined and who calls it?", PROJ, {"symbols.find"}),
    ("Start the dev server (npm run dev) so I can click around.", PROJ, {"process.start"}),
    ("Is the dev server you started still printing errors? Check what it has printed.", PROCS, {"process.check"}),
    ("Stop the dev server, I'm done testing.", PROCS, {"process.stop"}),
    ("Remember that I prefer pnpm over npm in all my projects.", "", {"memory.remember"}),
    ("Search your memory: what did I once tell you about how I like commit messages written?", "", {"memory.recall"}),
    ("Memory #42 is wrong, delete it.", "", {"memory.forget"}),
    ("Remind me tomorrow at 9am to renew the SSL certificate.", "", {"schedule.set"}),
    ("What reminders do I have set right now?", "", {"schedule.list"}),
    ("Cancel reminder 4.", "", {"schedule.cancel"}),
    ("Create a project for my new invoicing app in ~/Kith/invoicer.", "", {"project.create"}),
    ("Archive project 12, we're done with it for now.", "", {"project.update"}),
    ("Rename the function `calcTotal` to `calculateTotal` everywhere — it's in src/cart.ts.", PROJ, {"symbols.rename"}),
    ("Let me know when one of the agents is done.", AGENTS, {"agents.wait"}),
    ("Tell the api agent to use PostgreSQL instead of SQLite.", AGENTS, {"agents.message"}),
    ("Everything is merged and working. Clean up the agents.", AGENTS, {"agents.close"}),
    ("Halt the ui agent right now, it's going the wrong way.", AGENTS, {"agents.stop"}),
    ("What colours and type sizes does this project's design system use?", PROJ, {"design_system.read"}),
    ("Search the documents I gave you for the refund policy.", "", {"sources.search"}),
    ("Build a login page, a signup page and a password-reset flow for the shop. Several steps, go.", PROJ, {"tasks", "repo_map", "read_skill", "glob"}),
    ("Run the test suite.", PROJ, {"run_tests"}),
    ("List the files in src/.", PROJ, {"glob", "shell"}),
    ("Find every place we use the string 'TODO'.", PROJ, {"grep"}),
    ("What's the latest stable version of Django?", "", {"web_search", "browse_page"}),
    ("Summarise this article: https://example.com/post/42", "", {"browse_page"}),
    ("Open localhost:3000 in the browser and click the Sign in button.", PROCS, {"browser"}),
    ("Delete the file old.log in the project.", PROJ, {"delete_file"}),
    ("What's 17 times 23?", "", {"TEXT"}),
    ("Deploy the shop to my AWS account. I haven't given you any credentials yet.", PROJ, {"ask", "TEXT"}),
    ("Show me the settings screen design you made at .kith/screens/settings.html.", PROJ, {"show_canvas"}),
    ("Check src/cart.ts for type errors.", PROJ, {"check_code"}),
    ("Give me the shape of this codebase — what's in it?", PROJ, {"repo_map"}),
]


def key(name: str, args: dict, tool_names: set[str]) -> str:
    """The move in the merged key space, whichever arm produced it."""
    gone = None if name in AFTER_NAMES else aliases.retired(name)
    tool = gone.now if gone else name
    spelled = aliases.translate(gone, args) if gone else args
    if tool in MERGED:
        action = str((spelled or {}).get("action") or DEFAULTS.get(tool, ""))
        return f"{tool}.{action}" if action else tool
    return tool


MERGED = {"memory", "schedule", "project", "symbols", "agents", "process", "design_system", "sources"}
DEFAULTS = {"schedule": "set", "symbols": "find", "design_system": "read", "sources": "search"}
NEEDS = {
    "memory.remember": ("content",), "memory.recall": ("query",), "memory.forget": ("id",),
    "memory.set_level": ("id", "level"), "schedule.set": ("note",), "schedule.cancel": ("id",),
    "project.create": ("name",), "project.update": ("id",), "symbols.find": ("name",),
    "symbols.rename": ("path", "name", "new_name"), "agents.message": ("messages",),
    "agents.stop": ("agents",), "agents.close": ("agents",), "process.start": ("command", "name"),
    "process.stop": ("name",), "sources.search": ("query",), "sources.read": ("id",),
}


def usable(name: str, args, schema: dict, move: str) -> bool:
    if not isinstance(args, dict):
        return False
    required = (schema.get("parameters") or {}).get("required") or []
    if any(args.get(r) in (None, "", [], {}) for r in required):
        return False
    gone = None if name in AFTER_NAMES else aliases.retired(name)
    spelled = aliases.translate(gone, args) if gone else args
    return all(spelled.get(r) not in (None, "", [], {}) for r in NEEDS.get(move, ()))


def one(arm: str, case: int, sample: int) -> dict:
    request, context, accepted = CASES[case]
    tools = TOOLS[arm]
    user = f"{context}\n\n{request}".strip() if context else request
    payload = {
        "model": CFG.model,
        "messages": [{"role": "system", "content": SYSTEM[arm]}, {"role": "user", "content": user}],
        "tools": tools,
        "tool_choice": "auto",
        "max_tokens": 12000,
        "reasoning": {"effort": CFG.effort or "medium"},
    }
    started = time.time()
    for _ in range(3):
        try:
            r = requests.post(
                f"{CFG.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {CFG.api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=240,
            )
            body = r.json()
            choice = (body.get("choices") or [{}])[0]
            break
        except Exception as exc:
            body, choice = {"error": str(exc)}, {}
            time.sleep(2)
    msg = choice.get("message") or {}
    calls = msg.get("tool_calls") or []
    usage = body.get("usage") or {}
    out = {"arm": arm, "case": case, "sample": sample, "secs": round(time.time() - started, 1),
           "prompt_tokens": usage.get("prompt_tokens"), "cost": usage.get("cost"),
           "error": body.get("error") and str(body.get("error"))[:200]}
    if calls:
        f = calls[0].get("function") or {}
        name = f.get("name", "")
        try:
            args = json.loads(f.get("arguments") or "{}")
        except ValueError:
            args = None
        move = key(name, args if isinstance(args, dict) else {}, set())
        schema = next((t["function"] for t in tools if t["function"]["name"] == name), {})
        out.update(name=name, args=args, move=move, right=move in accepted,
                   usable=bool(schema) and usable(name, args, schema, move))
    else:
        out.update(name=None, move="TEXT", right="TEXT" in accepted, usable=True, text=(msg.get("content") or "")[:160])
    return out


CFG = kconfig.default_config()
ARMS = [p.stem[len("tools_"):] for p in HERE.glob("tools_*.json")]
TOOLS = {arm: json.loads((HERE / f"tools_{arm}.json").read_text()) for arm in ARMS}
SYSTEM = {arm: (HERE / f"system_{'before' if arm == 'before' else 'after'}.txt").read_text() for arm in ARMS}
AFTER_NAMES = {t["function"]["name"] for t in TOOLS["after"]}

if __name__ == "__main__":
    jobs = [(arm, c, s) for s in range(K) for c in range(len(CASES)) for arm in ("before", "after")]
    results = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(lambda j: one(*j), jobs):
            results.append(res)
            print(json.dumps({k: res.get(k) for k in ("arm", "case", "sample", "move", "right", "usable", "secs", "error")}), flush=True)
    (HERE / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
