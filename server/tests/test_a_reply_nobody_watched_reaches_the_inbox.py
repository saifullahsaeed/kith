"""What a woken turn says goes to the inbox, because nobody was watching it say it.

A reminder comes due or a background job finishes, and a turn runs in that conversation with
nobody asking. Its reply landed in the conversation and nowhere else; the one way it reached the
person was `reach_out`, a tool he had to remember, and in four conversations out of hundreds he
did. So "remind me at nine" usually meant a reply in a chat nobody opened. Since 2026-12-06 the
harness sends the reply itself (`scheduler.report_back`) and `reach_out` is gone.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from kith.infra.db import repositories as repo
from kith.services import conversations, scheduler


@pytest.fixture
def chat(db: Path, monkeypatch) -> str:
    monkeypatch.setattr(scheduler, "AGENT_DB_PATH", db)
    conv = conversations.start(db, "remind me to renew the certificate")["id"]
    conversations.record(db, conv, "user", "remind me at nine to renew the certificate")
    conversations.record(db, conv, "assistant", "Set for nine.")
    return conv


def _inbox(db: Path) -> list[dict]:
    return [m for m in repo.messages.list_messages(db) if m.get("sender") != "user"]


class TestTheReplyIsTheMessage:
    def test_what_the_woken_turn_said_is_posted_and_links_back(self, db, chat):
        conversations.record(db, chat, "system", "One of your reminders just fired.\n\n- renew it")
        conversations.record(db, chat, "assistant", "Time to renew the SSL certificate — it expires Friday.")

        scheduler.report_back(chat)

        [posted] = _inbox(db)
        assert posted["body"] == "Time to renew the SSL certificate — it expires Friday."
        assert posted["kind"] == "reachout"
        assert posted["link"] == f"/chat/{chat}"

    def test_a_turn_that_said_nothing_does_not_repost_the_last_one(self, db, chat):
        """The reply before the wake is an old turn's, and already read."""
        conversations.record(db, chat, "system", "One of your reminders just fired.\n\n- renew it")

        assert scheduler.report_back(chat) is None
        assert _inbox(db) == []

    def test_a_turn_that_failed_says_so(self, db, chat):
        """A reminder that silently failed is the same as one that never fired."""
        conversations.record(db, chat, "system", "One of your reminders just fired.\n\n- renew it")

        scheduler.report_back(chat, failed="the provider timed out")

        [posted] = _inbox(db)
        assert "the provider timed out" in posted["body"]

    def test_it_is_a_kind_the_quietest_setting_still_lets_through(self):
        from kith.infra import notify

        assert "reachout" in notify._ALLOWED[notify.Level.REACHOUT]


class TestOnlyATurnNobodyAskedFor:
    """The route decides when: a wake, not stopped, not an agent. Driven through `begin_turn` with
    the model replaced, so what is checked is the call site and not a copy of its condition."""

    def _run(self, monkeypatch, conv: str, *, kind: str | None) -> list[str]:
        from kith.api.routes import chat as route
        from kith.kernel import turns

        posted: list[str] = []
        monkeypatch.setattr(route.scheduler, "report_back", lambda cid, failed="": posted.append(cid))
        monkeypatch.setattr(route, "_build_messages", lambda *a, **k: [])
        monkeypatch.setattr(route, "_record_present", lambda *a, **k: None)
        monkeypatch.setattr(route, "_tool_block_chars", lambda: 0)
        monkeypatch.setattr(
            route.tools, "host", lambda *a, **k: type("H", (), {"schemas": lambda self: []})()
        )
        monkeypatch.setattr(route, "_turn", lambda *a, **k: iter(['{"type": "done"}\n']))
        monkeypatch.setattr(route.turns, "ended", lambda request: None)
        supervised = turns.Request(conv, lane="wake", kind=kind) if kind else None

        live = route.begin_turn(conv, None, lambda: [], supervised=supervised)
        for _ in range(200):
            if live.done:
                break
            time.sleep(0.01)
        time.sleep(0.05)  # `finish` releases readers before the report-back runs
        return posted

    def test_a_wake_reports_back(self, monkeypatch, db, chat):
        assert self._run(monkeypatch, chat, kind="wake") == [chat]

    def test_a_turn_the_person_typed_does_not(self, monkeypatch, db, chat):
        assert self._run(monkeypatch, chat, kind=None) == []

    def test_mail_in_the_agent_tree_does_not(self, monkeypatch, db, chat):
        assert self._run(monkeypatch, chat, kind="mail") == []


def test_the_removed_tools_say_what_to_do_instead(db):
    from kith import tools

    for name in ("reach_out", "sources", "search_sources", "read_source"):
        answer = tools.run_tool(name, {}, db)
        assert answer["ok"] is False
        assert "removed" in answer["error"], answer
