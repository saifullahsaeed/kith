"""v2: up to three moves. Read-only looking is allowed and answered with a canned result; the
score is where the model lands. Same harness, cases and arms as eval_tools.py."""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import eval_tools as E

CLOCK = "[Right now]\nIt's Sunday, 6 Dec 2026, 9:40 AM (morning). Timezone Asia/Riyadh (+03:00)."
LOOK_TOOLS = {"glob", "read_file", "grep", "repo_map", "read_skill", "changes", "check_code", "web_search",
              "memory.recall", "schedule.list", "project.list", "symbols.find", "design_system.read",
              "sources.search", "process.check", "tasks"}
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
    cmd = re.sub(r"\d?>\s*/dev/null|2>&1|>&2", "", cmd)
    return bool(cmd.strip()) and not WRITE_SHELL.search(cmd)


def canned(move: str, name: str, args: dict) -> str:
    cmd = str(args.get("command") or "")
    if name == "shell":
        out = []
        if "date" in cmd:
            out.append("2026-12-06 09:40 +03\n2026-12-07T09:00:00+0300")
        if "git" in cmd:
            out.append("* main\n  kith/api-1a2b\n  kith/ui-3c4d\n(all branches merged into main; working tree clean)")
        if "package.json" in cmd or "ls" in cmd:
            out.append("package.json  src/  .kith/  old.log  node_modules/\n" + '{"scripts": {"dev": "vite", "test": "vitest run"}}')
        return "\n".join(out) or "(ok)"
    table = {
        "glob": "old.log\npackage.json\nsrc/cart.ts\nsrc/checkout.ts\n.kith/screens/settings.html",
        "read_file": "1| export function calcTotal(items) {\n2|   return items.reduce((s, i) => s + i.price, 0)\n3| }",
        "grep": "src/cart.ts:12: // TODO tax\nsrc/checkout.ts:40: // TODO coupons",
        "repo_map": "src/cart.ts: calcTotal (1), apply_discount (9)\nsrc/checkout.ts: checkout (3)",
        "read_skill": "driving-a-browser: open the page with act=open, then act=read to get element refs, then act=click with the ref.",
        "memory.recall": '[{"id": 42, "content": "He prefers tabs over spaces", "level": "recall"}]',
        "schedule.list": '{"items": [{"id": 4, "kind": "once", "note": "Call the bank", "fires": "in 2 days"}]}',
        "project.list": '{"items": [{"id": 12, "name": "Old marketing site", "status": "active", "directory": null}]}',
        "symbols.find": '{"engine": "parser", "definition": "src/cart.ts:1", "uses": ["src/checkout.ts:44"]}',
        "tasks": '{"tasks": [{"id": "1", "title": "Login page", "status": "todo", "steps": []}]}',
        "changes": "M src/cart.ts\nM src/checkout.ts",
        "check_code": '{"clean": true}',
        "process.check": '{"items": [{"name": "dev-server", "running": true}]}',
    }
    return table.get(move, '{"ok": true}')


def run(arm: str, case: int, sample: int) -> dict:
    request, context, accepted = E.CASES[case]
    user = "\n\n".join(x for x in (CLOCK, context, request) if x)
    messages = [{"role": "system", "content": E.SYSTEM[arm]}, {"role": "user", "content": user}]
    moves, verdict, cost, ptok, detail = [], "unresolved", 0.0, [], []
    for step in range(3):
        payload = {"model": E.CFG.model, "messages": messages, "tools": E.TOOLS[arm], "tool_choice": "auto",
                   "max_tokens": 12000, "reasoning": {"effort": E.CFG.effort or "medium"}}
        body = {}
        for _ in range(3):
            try:
                body = __import__("requests").post(f"{E.CFG.base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {E.CFG.api_key}"}, json=payload, timeout=240).json()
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
            args = json.loads(call["function"].get("arguments") or "{}")
        except ValueError:
            args = {}
        move = E.key(name, args if isinstance(args, dict) else {}, set())
        moves.append(move)
        detail.append({"move": move, "args": args})
        schema = next((t["function"] for t in E.TOOLS[arm] if t["function"]["name"] == name), {})
        if move in accepted:
            verdict = "right" if schema and E.usable(name, args, schema, move) else "bad_args"
            break
        looking = move in LOOK_TOOLS or (name == "shell" and read_only_shell(args.get("command", "")))
        if not looking:
            verdict = "wrong"
            break
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": [call]})
        messages.append({"role": "tool", "tool_call_id": call.get("id") or f"c{step}", "content": canned(move, name, args)})
    return {"arm": arm, "case": case, "sample": sample, "moves": moves, "verdict": verdict,
            "steps": len(moves), "cost": cost, "first_prompt_tokens": ptok[0] if ptok else None, "detail": detail}


if __name__ == "__main__":
    K = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    arms = tuple((sys.argv[3] if len(sys.argv) > 3 else "before,after").split(","))
    only = [int(x) for x in sys.argv[4].split(",")] if len(sys.argv) > 4 else range(len(E.CASES))
    jobs = [(arm, c, s) for s in range(K) for c in only for arm in arms]
    out = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for r in pool.map(lambda j: run(*j), jobs):
            out.append(r)
            print(json.dumps(r), flush=True)
    (Path(__file__).parent / (sys.argv[2] if len(sys.argv) > 2 else "results_v2.json")).write_text(json.dumps(out, indent=1))
