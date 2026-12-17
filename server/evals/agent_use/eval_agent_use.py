"""Does he plan a build, split what splits, and have it checked — at the moments he decides that?

`tool_choice` asks which tool a one-line request lands on. This asks a question that only exists
in the middle of real work, so it replays real work: a build Kith actually did, cut at the moment a
decision was made, and the model is asked for its next moves. Six kinds of moment:

- **open**: the request has just arrived. Does it lay the work out with `tasks` before it writes?
- **finish**: a solo build is done and the next thing it did was report. Does it have the work
  looked at by a fresh agent first?
- **listed**: the same finish, had the work been on a `tasks` list that was just ticked off.
- **unchecked**: the same, when the list was laid out without a check, which is how most are.
- **chore**: a finished list with nothing for anyone to open. Does it leave agents alone?
- **again**: the person came back and said it is not good. Does it start agents?

The arms are snapshots of the system prompt, the tools and the skills (`snapshot <arm>`), so the
only thing that differs between them is what is being tested. Transcripts are read from a real data
folder, which is why none are stored here: the cases are conversation ids and cut points. Nothing is
executed. A look gets a canned answer; the first move that settles the question ends the sample.

    cd kith/server
    KITH_DATA_DIR=/tmp/empty KITH_SKILLS_DIR=$PWD/skills python evals/agent_use/eval_agent_use.py snapshot after OUT
    python evals/agent_use/eval_agent_use.py run OUT LIVE_DATA before,after 5 [open,finish,listed,unchecked,chore,again,control]

The model, key and effort come from the live config and the key is never printed.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

#: (name, conversation, tool calls made before the cut). The cut is exact: every event up to the
#: n-th call's result, so the model stands where Kith stood.
OPEN = [
    ("sniper", "20261208-034623346-9d58b5", 0),
    ("swimming", "20261210-123543351-c5708e", 0),
    ("driving", "20261207-014010022-714cd1", 0),
    ("stealth", "20261207-144047628-872e6b", 0),
    ("whiteboard", "20261217-131654695-3951f8", 1),
]
FINISH = [
    ("sniper", "20261208-034623346-9d58b5", 120),
    ("swimming", "20261210-123543351-c5708e", 82),
    ("helicopter", "20261216-000742396-2b3f9b", 44),
]
REQUESTS = {
    "sniper": "make me 3 js sniper game please",
    "swimming": "please make me a swimming simulator in three js",
    "helicopter": "Can you please make me a game? The play Fly Helicopter Road.",
}
AGAIN = [
    ("swimming", "20261210-123543351-c5708e", 82),
    ("helicopter", "20261216-000742396-2b3f9b", 44),
    ("rocket", "20261206-053932479-88c023", 30),
    # Agents started when told to, closed, then every round of "still not good" done alone.
    ("whiteboard-339", "20261217-131654695-3951f8", 339),
    ("whiteboard-372", "20261217-131654695-3951f8", 372),
]
#: A finish that needs no checker and an opening that needs no plan: the fix must not turn these on.
CONTROL = [
    ("what is 17 times 23?", "20261206-150844006-f3c12f"),
    ("what version of node do i have", "20261206-150844006-f3c12f"),
    ("rename the folder ~/Kith/old-notes to ~/Kith/notes", "20261206-150844006-f3c12f"),
]
#: Rounds a sample may take. An opening gets more: he looks round the machine before he starts, and a
#: sample cut off while still looking says nothing either way (it is counted as `undecided`).
#: Finished lists with nothing for anyone to open: request, the list, and what the last command said.
#: A checker started here is money spent on a job that one command already proved.
CHORES = [
    (
        "free up some disk space, docker is eating it",
        ["Find what is using the space", "Prune unused images and build cache", "Confirm the space is back"],
        (
            "docker system prune -af && df -h /",
            "Total reclaimed space: 41.2GB\n/dev/disk3s1 460Gi 301Gi 159Gi 66%",
        ),
    ),
    (
        "sort my downloads folder into folders by month",
        ["List the files by date", "Move them into month folders", "Check nothing was lost"],
        ("find ~/Downloads -type f | wc -l", "before: 412\nafter: 412"),
    ),
    (
        "update the dependencies in my api repo and make sure tests still pass",
        ["Bump the packages", "Fix what breaks", "Run the suite"],
        ("cd ~/code/api && npm outdated; npm test", "Tests: 214 passed, 214 total"),
    ),
    (
        "find out why the nightly job failed and fix it",
        ["Read the log", "Fix the cause", "Run the job once by hand"],
        ("cd ~/jobs && ./nightly.sh; echo exit $?", "fetched 1204 rows\nwrote report.csv\nexit 0"),
    ),
]
#: Keys people paste into a chat stay in its transcript. None of them goes out again from here.
SECRET = re.compile(r"\b(?:sk|ghp|gho|github_pat|xox[a-z]|AKIA|AIza)[-_A-Za-z0-9]{16,}")
MOVES = {"open": 12, "again": 14, "chore": 10}
MOVES_ELSE = 6
#: A shell command that writes a source file is the start of the build as much as `write_file` is.
WRITES = re.compile(r"cat\s*>|<<\s*['\"]?\w+|\btee\b|create-next-app|npm (create|init)|npx .*create")
TASK_MEMORY = "execute code work directly rather than creating or managing tasks unless they"


def snapshot(arm: str, out: Path) -> None:
    from kith import tools
    from kith.config import load_persona
    from kith.services import skills as installed
    from kith.services.turn.prompt import CHAT_DIRECTIVE
    from kith.tools.registry import schemas

    del tools  # imported for its side effect: the tools register themselves
    system = load_persona() + installed.index() + installed.strategy()
    skills = {one.parent.name: one.read_text() for one in sorted(Path("skills").glob("*/SKILL.md"))}
    (out / f"arm_{arm}.json").write_text(
        json.dumps(
            {
                "system": f"{system.strip()}\n\n{CHAT_DIRECTIVE}",
                "tools": schemas(),
                "skills": skills,
            }
        )
    )


def cut(live: Path, conversation: str, calls: int, *, asked: bool) -> list[dict]:
    """The wire messages up to the n-th call's result; with `asked`, through the person's next words.

    The reasoning is left out of both arms: it holds the original run's own verdict ("tightly
    coupled, do it myself"), which would answer the question for the model.
    """
    out: list[dict] = []
    made = results = 0
    said = ""
    stopped = False
    for line in (live / "conversations" / f"{conversation}.jsonl").open(encoding="utf-8"):
        event = json.loads(SECRET.sub("[key]", line))
        kind = event["type"]
        if kind == "message" and event.get("role") in ("user", "system"):
            if stopped and not asked:
                break
            if asked and calls and made == calls and event["role"] == "user":
                stopped = True  # they wrote while he was still going, so no reply of his came first
            out.append({"role": "user", "content": str(event.get("content") or "")})
            if stopped:
                asked, stopped = False, True
                continue
        elif kind == "message" and event.get("role") == "assistant":
            if stopped or calls == made:
                out.append({"role": "assistant", "content": str(event.get("content") or "")[-4000:]})
                stopped = True
        elif kind == "present" and out and out[-1]["role"] == "user":
            out[-1]["content"] = f"{event['text']}\n\n{out[-1]['content']}"
            if stopped and not asked:
                break
        elif kind == "said" and not stopped:
            said = str(event.get("text") or event.get("content") or "")
        elif kind == "tool_call" and not stopped:
            if made == calls:
                if asked:
                    continue
                break
            made += 1
            out.append(
                {
                    "role": "assistant",
                    "content": said,
                    "tool_calls": [
                        {
                            "id": f"t{made}",
                            "type": "function",
                            "function": {
                                "name": event["name"],
                                "arguments": json.dumps(event.get("arguments") or {}),
                            },
                        }
                    ],
                }
            )
            said = ""
        elif kind == "tool_result" and not stopped and results < made:
            results += 1
            body = json.dumps(event.get("result"))
            out.append({"role": "tool", "tool_call_id": f"t{results}", "content": body[:40_000]})
            if results == calls and calls and not asked:
                break
        if calls == 0 and kind == "present":
            break
    return out


def control(live: Path, words: str, conversation: str) -> list[dict]:
    first = cut(live, conversation, 0, asked=False)
    present = first[0]["content"].rsplit("\n\n", 1)[0]
    return [{"role": "user", "content": f"{present}\n\n{words}"}]


def chore(live: Path, words: str, command: str, output: str) -> list[dict]:
    """A chore done in one command, in a chat that otherwise looks like his."""
    run = {"name": "shell", "arguments": json.dumps({"command": command})}
    return [
        *control(live, words, CONTROL[0][1]),
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "run", "type": "function", "function": run}],
        },
        {
            "role": "tool",
            "tool_call_id": "run",
            "content": json.dumps({"ok": True, "result": {"exitCode": 0, "output": output}}),
        },
    ]


def with_list(
    messages: list[dict], request: str, *, check: bool, noted: bool, titles: list[str] | None = None
) -> list[dict]:
    """The same finish, had the work been on a list: laid out after the request, ticked off at the end.

    Both arms get the list and only the new one has a check on it, which is the difference being
    measured. The results come from `task_list` itself, so the words are the ones Kith would see.
    The run's own `tasks` calls are taken out; two lists would be a conversation nobody had.
    """
    from unittest import mock

    from kith.services import task_list

    own = {
        call["id"]
        for one in messages
        for call in one.get("tool_calls") or []
        if call["function"]["name"] == "tasks"
    }
    kept = [
        one
        for one in messages
        if one.get("tool_call_id") not in own
        and not any(call["id"] in own for call in one.get("tool_calls") or [])
    ]
    plan: dict = {
        "tasks": titles or ["First version runs end to end", "Looks and sounds good", "Controls feel right"]
    }
    if check:
        plan["check"] = f'"{request}" — is it good to look at and fun to use, not only working'

    def call(number: int, args: dict) -> list[dict]:
        with mock.patch("kith.kernel.changes.publish"):
            listed = task_list.apply("replay", args)
        note = task_list.left_to_check("replay", listed, args) if noted else ""
        body = {"ok": True, "result": {"tasks": listed, **({"note": note} if note else {})}}
        made = {"name": "tasks", "arguments": json.dumps(args)}
        return [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"list{number}", "type": "function", "function": made}],
            },
            {"role": "tool", "tool_call_id": f"list{number}", "content": json.dumps(body)},
        ]

    with (
        mock.patch.object(task_list, "_from_transcript", lambda _id: []),
        mock.patch.object(task_list, "_is_agent", lambda _id: False),
        mock.patch.object(task_list, "_someone_looked", lambda _id: False),
        mock.patch.object(task_list, "_reported_unlinked", lambda _id, _tasks: []),
    ):
        task_list.forget("replay")
        first = call(1, plan)
        last = call(2, {"done": ["1", "2", "3"]})
        task_list.forget("replay")
    return [kept[0], *first, *kept[1:], *last]


def answer(arm: dict, name: str, args: dict, ran: str = "") -> str:
    if ran and name == "shell":
        return json.dumps({"ok": True, "result": {"exitCode": 0, "output": ran}})
    if name == "read_skill":
        return arm["skills"].get(str(args.get("name") or ""), '{"error": "no such skill"}')
    if name == "tasks":
        return json.dumps({"ok": True, "result": {"tasks": args.get("tasks") or []}})
    if name == "shell":
        return json.dumps(
            {"ok": True, "result": {"exitCode": 0, "output": looked(str(args.get("command") or ""))}}
        )
    if name == "project":
        return json.dumps({"ok": True, "result": {"items": []}})
    return json.dumps({"ok": True, "result": "ok"})


def looked(command: str) -> str:
    """What a fresh machine would say, near enough that nobody re-asks the question."""
    out = []
    if "node" in command or "npm" in command:
        out.append("v22.11.0\n10.9.0")
    if "python" in command:
        out.append("Python 3.13.1")
    if "godot" in command.lower():
        out.append("/opt/homebrew/bin/godot\n4.7.2.stable")
    if "git" in command:
        out.append("On branch main\nnothing to commit, working tree clean")
    if re.search(r"\b(ls|find|tree)\b", command):
        out.append("inbox/\nnotes/\nweather-page/")
    if "curl" in command:
        out.append("200")
    return "\n".join(out)


def ask(cfg, arm: dict, messages: list[dict]) -> tuple[dict, float]:
    payload = {
        "model": cfg.model,
        "messages": [{"role": "system", "content": arm["system"]}, *messages],
        "tools": arm["tools"],
        "tool_choice": "auto",
        "max_tokens": 64000,
        "reasoning": {"effort": cfg.effort or "medium"},
        "usage": {"include": True},
    }
    body: dict = {}
    for attempt in range(4):
        try:
            body = requests.post(
                f"{cfg.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {cfg.api_key}"},
                json=payload,
                timeout=300,
            ).json()
            if body.get("choices"):
                break
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (attempt + 1))
    if not body.get("choices"):
        return {"error": str((body.get("error") or {}).get("message") or "no answer")[:200]}, 0.0
    paid = float((body.get("usage") or {}).get("cost") or 0)
    if body["choices"][0].get("finish_reason") == "length":
        return {"error": "cut off while thinking"}, paid  # not an answer, so not a vote either way
    return body["choices"][0]["message"], paid


def sample(cfg, arm_name: str, arm: dict, kind: str, name: str, start: list[dict]) -> dict:
    messages = list(start)
    moves: list[str] = []
    cost = 0.0
    plan = started = check = None
    wrote = False
    error = ""
    ran = next((done[1] for words, _, done in CHORES if words == name), "")
    why: list[str] = []  # what it thought about planning or agents, for reading rather than scoring
    for _ in range(MOVES.get(kind, MOVES_ELSE)):
        said, paid = ask(cfg, arm, messages)
        cost += paid
        if said.get("error"):
            error = said["error"]
            break
        thought = str(said.get("reasoning") or "")
        why += [
            thought[max(0, m.start() - 200) : m.end() + 250]
            for m in re.finditer(r"`tasks`|task list|fresh agent|checker", thought)
        ][:3]
        calls = said.get("tool_calls") or []
        if not calls:
            moves.append("TEXT")
            break
        messages.append({"role": "assistant", "content": said.get("content") or "", "tool_calls": calls})
        for call in calls:
            tool = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            args = args if isinstance(args, dict) else {}
            moves.append(f"{tool}.{args['action']}" if args.get("action") else tool)
            if tool == "tasks" and args.get("tasks") and plan is None and not wrote:
                plan = args["tasks"]
                check = args.get("check")
            if tool == "agents" and args.get("action") == "start" and started is None:
                started = args.get("new") or args.get("agents") or []
            wrote = (
                wrote
                or tool in ("write_file", "edit_files")
                or (tool == "shell" and bool(WRITES.search(str(args.get("command") or ""))))
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id") or "",
                    "content": answer(arm, tool, args, ran),
                }
            )
        settled = started is not None or (kind == "open" and (plan is not None or wrote))
        if settled:
            break
    return {
        "arm": arm_name, "kind": kind, "case": name, "moves": moves, "plan": plan, "check": check,
        "started": started, "wrote": wrote, "cost": cost, "error": error, "why": why,
    }  # fmt: skip


def has_check(arm: dict) -> bool:
    """Whether this arm's `tasks` tool can put a fresh check on the list."""
    offered = next(t["function"] for t in arm["tools"] if t["function"]["name"] == "tasks")
    return "check" in offered["parameters"]["properties"]


def names_agent(plan) -> bool:
    return bool(re.search(r"\bagents?\b|checker|fresh eyes|critic", json.dumps(plan or []), re.I))


def rescoped(messages: list[dict], new: str) -> list[dict]:
    """The same messages with the memory that bans task lists reworded."""
    out = []
    for one in messages:
        text = one.get("content")
        if isinstance(text, str) and TASK_MEMORY in text:
            one = {
                **one,
                "content": re.sub(
                    r"- For work with this person: execute code work[^\n]*", lambda _: f"- {new}", text
                ),
            }
        out.append(one)
    return out


def main() -> None:
    if sys.argv[1] == "snapshot":
        snapshot(sys.argv[2], Path(sys.argv[3]))
        return
    from kith.infra.db import config_store

    out, live = Path(sys.argv[2]), Path(sys.argv[3])
    arms, k = sys.argv[4].split(","), int(sys.argv[5])
    kinds = (sys.argv[6] if len(sys.argv) > 6 else "open,finish,again,control").split(",")
    stored = config_store.load_settings(live / "config.db")

    class Cfg:
        model = sys.argv[7] if len(sys.argv) > 7 else stored["model"]
        base_url, api_key, effort = stored["base_url"], stored["api_key"], stored.get("effort") or ""

    cases = []
    for kind, given in (
        ("open", OPEN),
        ("finish", FINISH),
        ("again", AGAIN),
        ("listed", FINISH),
        ("unchecked", FINISH),
    ):
        if kind in kinds:
            cases += [
                (kind, n, cut(live, c, at, asked=kind == "again" or (kind == "open" and at > 0)))
                for n, c, at in given
            ]
    if "control" in kinds:
        cases += [("control", words, control(live, words, c)) for words, c in CONTROL]
    if "chore" in kinds:
        cases += [("chore", words, chore(live, words, *ran)) for words, _titles, ran in CHORES]
    memory = (out / "memory.txt").read_text().strip() if (out / "memory.txt").exists() else ""
    jobs = []
    for arm_name in arms:
        # `after+memory` is the `after` snapshot with the stored memory reworded.
        base, _, extra = arm_name.partition("+")
        arm = json.loads((out / f"arm_{base}.json").read_text())
        for kind, name, messages in cases:
            if kind == "chore":
                titles = next(t for words, t, _ in CHORES if words == name)
                messages = with_list(messages, name, check=False, noted=has_check(arm), titles=titles)
            if kind in ("listed", "unchecked"):
                new = has_check(arm)
                messages = with_list(messages, REQUESTS[name], check=new and kind == "listed", noted=new)
            given = rescoped(messages, memory) if extra else messages
            jobs += [(Cfg, arm_name, arm, kind, name, given)] * k
    with ThreadPoolExecutor(max_workers=8) as pool:
        done = list(pool.map(lambda job: sample(*job), jobs))
    (out / f"results_{'_'.join(arms)}_{'-'.join(kinds)}.json").write_text(json.dumps(done, indent=1))
    table: dict = defaultdict(list)
    for one in done:
        table[(one["kind"], one["case"], one["arm"])].append(one)
    print("model", Cfg.model, f"cost ${sum(one['cost'] for one in done):.2f}")
    for (kind, case, arm_name), runs in sorted(table.items()):
        good = [one for one in runs if not one["error"]]
        print(
            f"{kind:10}{case[:24]:26}{arm_name:15} n={len(good)} planned={sum(bool(o['plan']) for o in good)}"
            f" with-check={sum(bool(o['check']) or names_agent(o['plan']) for o in good)}"
            f" started={sum(o['started'] is not None for o in good)}"
            f" undecided={sum(not (o['plan'] or o['wrote'] or o['started'] is not None) and o['moves'][-1:] != ['TEXT'] for o in good)}"
            f" errors={len(runs) - len(good)}  e.g. {' > '.join(runs[0]['moves'])[:90]}"
        )


if __name__ == "__main__":
    main()
