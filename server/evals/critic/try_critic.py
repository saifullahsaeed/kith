"""What does the critic say about this screen? The prompt in `services/critic`, tried by hand.

Sends the pictures you name to the model you name, exactly as `design` critique does, and prints the
verdict, what it cost and how long it took. Nothing is recorded: no conversation, no usage, no
evidence. Every run without `--dry-run` is a paid request, one for each `--times`.

    cd kith/server
    .venv/bin/python evals/critic/try_critic.py LIVE_DATA --model maker/name --asked "their words" \\
        --picture new-page.png [--picture new-page-phone.png] [--against finished-page.png] \\
        [--conventions path/to/conventions.md] [--effort low] [--times 3] [--dry-run]

LIVE_DATA is the data folder of a Kith that has a connection set up. The endpoint, key and effort are
read from its `config.db`, and the key is never printed.

What to look for, in this order: does it find the fault you can see; is "where" a place you can put a
finger on; does a good screen come back with nothing to change; and with `--times`, does it say the
same thing twice.
"""

from __future__ import annotations

import argparse
import base64
import mimetypes
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main() -> int:
    ask = argparse.ArgumentParser(
        description="Send pictures of a screen to the critic and print what it says."
    )
    ask.add_argument("live", type=Path, help="data folder to read the endpoint and key from")
    ask.add_argument("--model", default="", help="model id; the one in LIVE_DATA's settings when left out")
    ask.add_argument("--picture", action="append", required=True, type=Path, help="a picture to judge")
    ask.add_argument("--against", action="append", default=[], type=Path, help="a finished screen beside it")
    ask.add_argument("--asked", required=True, help="what the person asked for, in their words")
    ask.add_argument("--conventions", type=Path, help="the project's conventions.md")
    ask.add_argument("--effort", default=None, help="how hard to think; the settings' own when left out")
    ask.add_argument("--times", type=int, default=1, help="how many times to ask")
    ask.add_argument("--dry-run", action="store_true", help="print what would be sent, and send nothing")
    given = ask.parse_args()

    # Host ranking keeps a record of what each host charged. Its own empty one, so that neither the
    # live database nor one in this checkout is opened by a script.
    os.environ["KITH_DATA_DIR"] = tempfile.mkdtemp(prefix="kith-critic-")

    from kith import settings
    from kith.domain.chat import Config
    from kith.infra.db import config_store, migrations
    from kith.services import critic, tuning

    conventions = given.conventions.read_text(encoding="utf-8") if given.conventions else ""
    messages = critic.request(
        [_picture(one) for one in given.picture],
        [_picture(one) for one in given.against],
        given.asked,
        conventions,
    )
    if given.dry_run:
        print(messages[0]["content"], end="\n\n---\n\n")
        for part in messages[1]["content"]:
            print(part.get("text") or f"  <picture, {len(part['image_url']['url']):,} characters>")
        return 0

    stored = config_store.load_settings(given.live / "config.db")
    migrations.init(settings.AGENT_DB_PATH)
    # Their routing: a pinned host, a price ceiling, hosts that keep no data. Read, never written.
    tuning.use_file(given.live / "settings.json")
    config = Config(
        model=given.model or str(stored.get("model") or ""),
        num_ctx=0,
        num_predict=critic.ANSWER_TOKENS,
        system="",
        think=bool(stored.get("think", True)),
        effort=str(stored.get("effort") or "") if given.effort is None else given.effort,
        base_url=str(stored.get("base_url") or "").rstrip("/"),
        api_key=str(stored.get("api_key") or ""),
        session_id="kith-critic-eval",
    )
    if not (config.base_url and config.api_key):
        print(f"No endpoint and key in {given.live / 'config.db'}.", file=sys.stderr)
        return 1

    for at in range(given.times):
        began = time.monotonic()
        verdict = critic.judge(messages, config)
        stats = verdict.stats or {}
        print(
            f"\n[{at + 1}/{given.times}] {config.model} · {time.monotonic() - began:.1f}s"
            f" · ${float(stats.get('costUsd') or 0):.4f} · {stats.get('responseTokens') or 0} tokens out"
        )
        if verdict.failed:
            print(f"No verdict: {verdict.failed}\n{verdict.said}")
        elif not verdict.worst:
            print("Nothing needs changing.")
        for number, one in enumerate(verdict.worst, start=1):
            print(
                f"{number}. {'MUST FIX  ' if one.must_fix else ''}picture {one.picture or '?'}: {one.where}"
            )
            print(f"   wrong:  {one.wrong}\n   change: {one.change}")
    return 0


def _picture(path: Path) -> dict:
    kind = mimetypes.guess_type(path.name)[0] or "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode()
    return {"path": str(path), "image": f"data:{kind};base64,{encoded}"}


if __name__ == "__main__":
    raise SystemExit(main())
