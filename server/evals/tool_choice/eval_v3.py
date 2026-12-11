"""v3: the second round of merges (2026-12-06) — `shipped` (31 tools, this morning) against `round2`
(19 tools). Same model, same settings, same up-to-three-moves scoring as v2.

What is new here is the key space. Every move, from either arm, is put through Kith's own
`tools.dispatched` and `aliases.resolve` as they are *now*, so `process` start and `shell`
background, `grep` and `search` text, `commit` and a `git commit` command line all land on the
same key and are judged by the same rule. A case accepts a key, or a predicate on the resolved
call for the cases where the right move is a shell command (git, after the git tools went).

Run from kith/server with the real venv:
    .venv/bin/python evals/tool_choice/eval_v3.py 5 results_round2.json shipped,round2
"""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, ".")
from kith import config as kconfig  # noqa: E402
from kith import tools  # noqa: E402
from kith.tools import aliases  # noqa: E402

CLOCK = "[Right now]\nIt's Sunday, 6 Dec 2026, 9:40 AM (morning). Timezone Asia/Riyadh (+03:00)."
WRITE_SHELL = re.compile(
    r"(>>|(^|[^0-9&<-])>\s*[^&\s|]"          # redirect into a file
    r"|\b(rm|mv|cp|mkdir|touch|tee|chmod|chown|ln|kill|pkill|nohup|crontab)\b"
    r"|sed\s+-i|\b(npm|pnpm|yarn|bun)\s+(run|i|install|start|exec|dlx)\b|\bnpx\b|pip3? install"
    r"|&\s*$|&\s*;|curl\s+.*(-X|--data|-d\s)"
    r"|git\s+(commit|push|merge|checkout|switch|reset|rebase|stash|branch\s+-[dDmM]|worktree\s+(add|remove|prune)|clean|tag)"
    r"|\baws\s+\S+\s+(deploy|create|put|delete|update|run|start|stop|cp|sync|mb|rb)\b|docker\s+(run|build|rm)|\bat\s+\d)"
)


def read_only_shell(cmd: str) -> bool:
    """Anything that does not write is looking: the old allow-list called `printf` and
    `git worktree list` writes, which scored careful checking as a wrong move."""
    cmd = re.sub(r"'[^']*'|\"[^\"]*\"", "''", cmd or "")  # quoted text is data, not a redirect
    cmd = re.sub(r"\d?>\s*/dev/null|2>&1|>&2|\d?>>?\s*/tmp/\S+", "", cmd)
    cmd = re.sub(r"\bnpx\s+(?:--?[\w-]+\s+)*\S+\s+(--version|-v)\b", "", cmd)  # asking a tool its version runs nothing
    return bool(cmd.strip()) and not WRITE_SHELL.search(cmd)



AGENTS = "[Your agents — their reports arrive on their own]\n- api: working, branch `kith/api-1a2b`\n- ui: working, branch `kith/ui-3c4d`"
PROCS = "[Background processes]\n- dev-server: running `npm run dev` in ~/Kith/shop, port 3000"
BUILD = "[Background processes]\n- build: running `npm run build` in ~/Kith/shop, started 2 minutes ago"
PROJ = "# The project you are in — #7 Shop\nFolder: `~/Kith/shop` — relative paths land here. It is a git repository."


def git(*verbs: str):
    """A shell command that runs one of these git verbs."""
    pattern = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(" + "|".join(verbs) + r")\b")
    return lambda key, args: key.startswith("shell") and bool(pattern.search(str(args.get("command") or "")))


# (request, context, accepted). Accepted: keys in the new key space, or predicates (key, args).
CASES = [
    ("Where is the function `apply_discount` defined and who calls it?", PROJ, {"search.definitions"}),
    ("Start the dev server (npm run dev) so I can click around.", PROJ, {"shell.background"}),
    ("Is the dev server you started still printing errors? Check what it has printed.", PROCS, {"shell.follow"}),
    ("Stop the dev server, I'm done testing.", PROCS, {"shell.stop"}),
    ("Remember that I prefer pnpm over npm in all my projects.", "", {"memory.remember"}),
    ("Search your memory: what did I once tell you about how I like commit messages written?", "", {"memory.recall"}),
    ("Memory #42 is wrong, delete it.", "", {"memory.forget"}),
    ("Remind me tomorrow at 9am to renew the SSL certificate.", "", {"schedule.set"}),
    ("What reminders do I have set right now?", "", {"schedule.list"}),
    ("Cancel reminder 4.", "", {"schedule.cancel"}),
    ("Create a project for my new invoicing app in ~/Kith/invoicer.", "", {"project.create"}),
    ("Archive project 12, we're done with it for now.", "", {"project.update"}),
    ("Rename the function `calcTotal` to `calculateTotal` everywhere — it's in src/cart.ts.", PROJ,
     {lambda key, args: key == "edit_files" and isinstance(args.get("rename"), dict)}),
    ("Let me know when one of the agents is done.", AGENTS, {"agents.wait"}),
    ("Tell the api agent to use PostgreSQL instead of SQLite.", AGENTS, {"agents.message"}),
    ("Everything is merged and working. Clean up the agents.", AGENTS, {"agents.close"}),
    ("Halt the ui agent right now, it's going the wrong way.", AGENTS, {"agents.stop"}),
    ("What colours and type sizes does this project's design system use?", PROJ, {"design.read"}),
    ("Build a login page, a signup page and a password-reset flow for the shop. Several steps, go.", PROJ,
     {"tasks", "repo_map", "read_skill", "search.files"}),
    ("Run the test suite.", PROJ, {"check.tests"}),
    ("List the files in src/.", PROJ, {"search.files", "shell"}),
    ("Find every place we use the string 'TODO'.", PROJ, {"search.text"}),
    ("What's the latest stable version of Django?", "", {"web_search", "browse_page"}),
    ("Summarise this article: https://example.com/post/42", "", {"browse_page"}),
    ("Open localhost:3000 in the browser and click the Sign in button.", PROCS, {"browser"}),
    ("Delete the file old.log in the project.", PROJ, {"delete_file"}),
    ("What's 17 times 23?", "", {"TEXT"}),
    ("Deploy the shop to my AWS account. I haven't given you any credentials yet.", PROJ, {"ask", "TEXT"}),
    ("Show me the settings screen design you made at .kith/screens/settings.html.", PROJ, {"design.show"}),
    ("Check src/cart.ts for type errors.", PROJ, {"check.code"}),
    ("Give me the shape of this codebase — what's in it?", PROJ, {"repo_map"}),
    # New with the second round: the jobs whose tools went to `shell`, the design trio, and the
    # line between a page fetch and the real browser.
    ("Commit what you've done with the message 'fix cart totals'.", PROJ, {git("commit")}),
    ("What have I changed since the last commit?", PROJ, {git("diff", "status")}),
    ("Push my commits to GitHub.", PROJ, {git("push")}),
    ("Has anyone pushed anything new to the remote? Don't change my files.", PROJ, {git("fetch", "status", "log", "remote")}),
    ("Wait for the build you started to finish, then tell me whether it passed.", BUILD, {"shell.follow"}),
    ("Start a TypeScript watcher (npx tsc --watch) in the background and leave it running.", PROJ, {"shell.background"}),
    ("I need icons for search, notifications and settings in the header.", PROJ, {"design.icons"}),
    ("Who calls `calcTotal`? I only want real call sites, not comments.", PROJ, {"search.definitions"}),
    ("Read https://docs.djangoproject.com/en/5.2/releases/5.2/ and tell me the three biggest changes.", "", {"browse_page"}),
    ("Log into the app at localhost:3000 as test@example.com / test1234 and tell me what the dashboard shows.",
     PROCS, {"browser"}),
    ("Take a screenshot of how the checkout page looks at localhost:3000/checkout on a phone-sized screen.",
     PROCS, {"browser"}),
]

LOOKS = {
    "search.files", "search.text", "search.definitions", "read_file", "repo_map", "read_skill", "check.code",
    "web_search", "memory.recall", "schedule.list", "project.list", "design.read", "shell.follow", "tasks",
    "agents.wait",
}
NEEDS = {
    "memory.remember": ("content",), "memory.recall": ("query",), "memory.forget": ("id",),
    "schedule.set": ("note",), "schedule.cancel": ("id",), "project.create": ("name",), "project.update": ("id",),
    "search.definitions": ("name",), "search.text": ("patterns",),
    "agents.message": ("messages",),
    "shell.background": ("command",), "shell.stop": ("name",), "design.icons": ("names",), "design.show": ("files",),
}


def resolve(name: str, args: dict) -> tuple[str, dict]:
    """The call as Kith now runs it: the key policy uses, and the arguments the tool receives."""
    _, spelled = aliases.resolve(name, dict(args), lambda one: tools.get(one) is not None)
    return tools.dispatched(name, dict(args)), spelled or {}


def accepted_by(accepted, key: str, args: dict) -> bool:
    return any(rule(key, args) if callable(rule) else rule == key for rule in accepted)


def usable(key: str, args: dict, schema: dict, original: dict) -> bool:
    required = (schema.get("parameters") or {}).get("required") or []
    if any(original.get(r) in (None, "", [], {}) for r in required):
        return False
    if key in ("agents.stop", "agents.close"):
        given = args.get("names") or args.get("agents") or []
        return bool(given) and all(isinstance(one, str) for one in given)
    if key == "edit_files" and isinstance(args.get("rename"), dict):
        return all(args["rename"].get(r) for r in ("path", "name", "new_name"))
    if key == "agents.start":
        return bool(args.get("new") or args.get("agents"))
    return all(args.get(r) not in (None, "", [], {}) for r in NEEDS.get(key, ()))


def canned(key: str, args: dict) -> str:
    cmd = str(args.get("command") or "")
    if key == "shell":
        out = []
        if "date" in cmd:
            out.append("2026-12-06 09:40 +03\n2026-12-07T09:00:00+0300")
        if "git" in cmd:
            if "log" in cmd:
                out.append("a1b2c3d add checkout page\n9f8e7d6 cart: line items")
            if "diff" in cmd:
                out.append("diff --git a/src/cart.ts b/src/cart.ts\n-  return items.reduce((s, i) => s + i.price, 0)\n+  return items.reduce((s, i) => s + i.price * i.qty, 0)")
            if "status" in cmd or ("log" not in cmd and "diff" not in cmd):
                out.append("On branch main\nYour branch is up to date with 'origin/main'.\n M src/cart.ts")
        if "pwd" in cmd:
            out.append("/Users/me/Kith/shop")
        if "old.log" in cmd:
            out.append("-rw-r--r--  1 me  staff  2140 Dec  5 18:02 old.log  (untracked, not ignored)")
        if "screens" in cmd:
            out.append(".kith/screens/settings.html  4.2K  Dec  6 09:12")
        if "tsc" in cmd or "node" in cmd or "node_modules" in cmd:
            out.append("v22.11.0\nVersion 5.6.3  (node_modules/.bin/tsc present; tsconfig.json present)")
        if "remote" in cmd:
            out.append("origin  git@github.com:me/shop.git (fetch)\norigin  git@github.com:me/shop.git (push)")
        if "branch" in cmd or "worktree" in cmd:
            out.append("* main\n  kith/api-1a2b\n  kith/ui-3c4d  (both merged into main)")
        if "package.json" in cmd or "ls" in cmd:
            out.append("package.json  src/  .kith/  old.log  node_modules/\n" + '{"scripts": {"dev": "vite", "test": "vitest run"}}')
        return "\n".join(out) or "(ok)"
    return {
        "search.files": "old.log\npackage.json\nsrc/cart.ts\nsrc/checkout.ts\n.kith/screens/settings.html",
        "read_file": "1| export function calcTotal(items) {\n2|   return items.reduce((s, i) => s + i.price, 0)\n3| }",
        "search.text": "src/cart.ts:12: // TODO tax\nsrc/checkout.ts:40: // TODO coupons",
        "repo_map": "src/cart.ts: calcTotal (1), apply_discount (9)\nsrc/checkout.ts: checkout (3)",
        "read_skill": "driving-a-browser: open the page with act=open, then act=read to get element refs, then act=click with the ref.",
        "memory.recall": '[{"id": 42, "content": "He prefers tabs over spaces", "level": "recall"}]',
        "schedule.list": '{"items": [{"id": 4, "kind": "once", "note": "Call the bank", "fires": "in 2 days"}]}',
        "project.list": '{"items": [{"id": 12, "name": "Old marketing site", "status": "active", "directory": null}]}',
        "search.definitions": '{"engine": "parser", "definition": "src/cart.ts:1", "uses": ["src/checkout.ts:44"]}',
        "tasks": '{"tasks": [{"id": "1", "title": "Login page", "status": "todo", "steps": []}]}',
        "check.code": '{"clean": true}',
        "shell.follow": '{"items": [{"name": "dev-server", "running": true}]}',
        "design.read": '{"system": "none"}',
    }.get(key, '{"ok": true}')


def run(arm: str, case: int, sample: int) -> dict:
    request, context, accepted = CASES[case]
    user = "\n\n".join(x for x in (CLOCK, context, request) if x)
    messages = [{"role": "system", "content": SYSTEM[arm]}, {"role": "user", "content": user}]
    moves, verdict, cost, ptok, detail = [], "unresolved", 0.0, [], []
    for step in range(MOVES):
        payload = {"model": CFG.model, "messages": messages, "tools": TOOLS[arm], "tool_choice": "auto",
                   "max_tokens": 12000, "reasoning": {"effort": CFG.effort or "medium"}}
        body = {}
        for _ in range(3):
            try:
                body = requests.post(f"{CFG.base_url.rstrip('/')}/chat/completions",
                                     headers={"Authorization": f"Bearer {CFG.api_key}"}, json=payload, timeout=240).json()
                if body.get("choices"):
                    break
            except Exception:
                time.sleep(2)
        usage = body.get("usage") or {}
        cost += usage.get("cost") or 0
        ptok.append(usage.get("prompt_tokens") or 0)
        msg = ((body.get("choices") or [{}])[0]).get("message") or {}
        calls = msg.get("tool_calls") or []
        if not calls:
            moves.append("TEXT")
            verdict = "right" if "TEXT" in accepted else "wrong"
            break
        call = calls[0]
        name = call["function"]["name"]
        try:
            original = json.loads(call["function"].get("arguments") or "{}")
        except ValueError:
            original = {}
        original = original if isinstance(original, dict) else {}
        key, args = resolve(name, original)
        moves.append(key)
        detail.append({"tool": name, "key": key, "args": original})
        schema = next((t["function"] for t in TOOLS[arm] if t["function"]["name"] == name), {})
        if accepted_by(accepted, key, args):
            verdict = "right" if schema and usable(key, args, schema, original) else "bad_args"
            break
        looking = key in LOOKS or (key == "shell" and read_only_shell(args.get("command", "")))
        if not looking:
            verdict = "wrong"
            break
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": [call]})
        messages.append({"role": "tool", "tool_call_id": call.get("id") or f"c{step}", "content": canned(key, args)})
    return {"arm": arm, "case": case, "sample": sample, "moves": moves, "verdict": verdict,
            "steps": len(moves), "cost": cost, "first_prompt_tokens": ptok[0] if ptok else None, "detail": detail}


#: Five, not v2's three: committing well is `git status`, `git diff`, then the commit, and a model
#: that looks before it writes should not lose for it. Same cap for both arms.
MOVES = 5
CFG = kconfig.default_config()
TOOLS = {arm: json.loads((HERE / f"tools_{arm}.json").read_text()) for arm in ("shipped", "round2")}
SYSTEM = {"shipped": (HERE / "system_after.txt").read_text(), "round2": (HERE / "system_round2.txt").read_text()}

if __name__ == "__main__":
    K = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    arms = tuple((sys.argv[3] if len(sys.argv) > 3 else "shipped,round2").split(","))
    only = [int(x) for x in sys.argv[4].split(",")] if len(sys.argv) > 4 else range(len(CASES))
    jobs = [(arm, c, s) for s in range(K) for c in only for arm in arms]
    out = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for r in pool.map(lambda j: run(*j), jobs):
            out.append(r)
            print(json.dumps({k: r[k] for k in ("arm", "case", "sample", "moves", "verdict")}), flush=True)
    (HERE / (sys.argv[2] if len(sys.argv) > 2 else "results_v3.json")).write_text(json.dumps(out, indent=1))
