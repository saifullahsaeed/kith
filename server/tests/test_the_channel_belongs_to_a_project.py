"""The notification channel is scoped to what the conversation is about.

Same bleed as memory, on the channel. `messages_block` injected the last eight messages every
turn whatever the chat was about, so a brand-new chat about anything opened with a security
engagement's reach-outs — "I need an answer: the June test accounts are dead", "Finished Wave
3C". A message already knows where it came from: its `link` is `/chat/<id>`, which resolves to a
project (`/tasks/<id>` did too, until the board went on 2026-12-06; it is global now). `add_message` stamps that, and the stamp is still what scoped reads
of the inbox filter on.

Scoping turned out to be the wrong layer. With a project bound it narrowed the eight rows; with
none — most chats — every budget stop and every question parked in an unbound chat was global,
so a new "hey" still opened on eight of them. They were never conversation in the first place,
and the prompt no longer reads the channel.
"""

from __future__ import annotations

import pytest

from kith.infra.db import repositories as repo
from kith.services import conversations
from kith.services.turn import prompt as turn_prompt


@pytest.fixture
def channel(db):
    """A conversation under each of two projects, and a linkless note — so a message can be
    stamped from a link, and one stays global."""
    p_sec = repo.projects.add_project(db, "Security", "")
    p_erp = repo.projects.add_project(db, "ERP", "")
    sec_chat = conversations.start(db, "security chat")
    repo.conversations.set_project(db, sec_chat["id"], p_sec["id"])
    convo = conversations.start(db, "erp chat")
    repo.conversations.set_project(db, convo["id"], p_erp["id"])
    return db, p_sec["id"], p_erp["id"], sec_chat["id"], convo["id"]


class TestAMessageIsStampedFromItsLink:
    def test_a_chat_link_gives_the_conversation_s_project(self, channel):
        db, _sec, erp, _sec_chat, cid = channel
        made = repo.messages.add_message(db, "I need an answer", link=f"/chat/{cid}", kind="asked")
        assert made["project_id"] == erp

    def test_a_task_link_is_global_now_that_the_board_is_gone(self, channel):
        """An old `/tasks/<id>` link names a row nothing reads any more."""
        db, *_ = channel
        made = repo.messages.add_message(db, "Finished it", link="/tasks/12", kind="note")
        assert made["project_id"] is None

    def test_a_linkless_note_is_global(self, channel):
        db, *_ = channel
        made = repo.messages.add_message(db, "just a thought")
        assert made["project_id"] is None

    def test_a_dangling_link_does_not_raise_and_stays_global(self, channel):
        db, *_ = channel
        made = repo.messages.add_message(db, "orphan", link="/chat/no-such-conversation", kind="asked")
        assert made["project_id"] is None


class TestNoneOfItReachesThePrompt:
    """The scoping above is what the inbox is filtered by. The prompt no longer reads the channel
    at all: every row in it was the harness's note about some other conversation, shown to him as
    "You: …", and a new chat that said "hey" was answered with eight of them."""

    def _msgs(self, channel, monkeypatch):
        db, sec, _erp, sec_chat, cid = channel
        monkeypatch.setattr(turn_prompt, "AGENT_DB_PATH", db)
        repo.messages.add_message(db, "SEC: found an IDOR", link=f"/chat/{sec_chat}", kind="asked")
        repo.messages.add_message(db, "I need an answer: odoo is slow", link=f"/chat/{cid}", kind="asked")
        repo.messages.add_message(db, "I stopped this session at $10.04", link="/messages", kind="stuck")
        repo.messages.add_message(db, "GLOBAL: two github accounts", kind="reachout")
        return db, sec

    def test_a_brand_new_unbound_chat_carries_none_of_it(self, channel, monkeypatch):
        db, _sec = self._msgs(channel, monkeypatch)
        state = turn_prompt._present_state(conversations.start(db, "hey")["id"], about="hey")
        for said in ("found an IDOR", "odoo is slow", "stopped this session", "two github accounts"):
            assert said not in state
        assert "Your channel with your person" not in state

    def test_a_project_chat_carries_none_of_its_own_either(self, channel, monkeypatch):
        db, sec = self._msgs(channel, monkeypatch)
        chat = conversations.start(db, "sec chat")
        repo.conversations.set_project(db, chat["id"], sec)
        assert "found an IDOR" not in turn_prompt._present_state(chat["id"], about="the IDOR")


class TestTheInboxStillSeesEverything:
    """Scoping is for the prompt, not the inbox. The default reader is unscoped, so the API and
    the inbox panel show the whole channel exactly as before — nothing is hidden, only un-dumped."""

    def test_the_default_list_is_not_scoped(self, channel):
        db, _sec, _erp, sec_chat, cid = channel
        repo.messages.add_message(db, "SEC msg", link=f"/chat/{sec_chat}", kind="asked")
        repo.messages.add_message(db, "ERP msg", link=f"/chat/{cid}", kind="asked")
        bodies = [m["body"] for m in repo.messages.list_messages(db)]
        assert "SEC msg" in bodies and "ERP msg" in bodies
