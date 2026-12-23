"""Each thing he said in a turn stays its own paragraph.

A turn is several rounds, and he says a line in most of them: "Checking the build now." then
"The build is green." The turn's stored message was those lines put end to end with nothing in
between — "…the build now.The build is green." — and the line a conversation shows in the sidebar
was the first of them, so a finished piece of work read as whatever he had said on the way in.
"""

from __future__ import annotations

import pytest

from kith.api.routes import chat
from kith.services import conversations


@pytest.fixture
def chat_db(db, monkeypatch):
    """The route writes to the database it names itself, so the test's has to be the one it names."""
    monkeypatch.setattr(chat, "AGENT_DB_PATH", db)
    return db


def _a_turn(cid: str, *rounds: str) -> None:
    recorder = chat._Recorder(cid)
    for text in rounds:
        recorder.saw({"type": "delta", "role": "text", "text": text})
        recorder.saw({"type": "stats", "stats": {}})
    recorder.finish()


def _stored(cid: str) -> str:
    return [m["content"] for m in conversations.messages(cid) if m["role"] == "assistant"][-1]


def test_two_rounds_of_words_are_two_paragraphs(chat_db):
    cid = conversations.start(chat_db, "ship it")["id"]
    _a_turn(cid, "Checking the build now.", "Done: it is live.")
    assert _stored(cid) == "Checking the build now.\n\nDone: it is live."


def test_words_streamed_in_pieces_are_still_one_sentence(chat_db):
    """A round's text arrives a few characters at a time, and only a new round is a new paragraph."""
    cid = conversations.start(chat_db, "ship it")["id"]
    recorder = chat._Recorder(cid)
    for piece in ("Done: ", "it is", " live."):
        recorder.saw({"type": "delta", "role": "text", "text": piece})
    recorder.finish()
    assert _stored(cid) == "Done: it is live."


def test_the_sidebar_shows_where_the_turn_ended_and_not_how_it_began(chat_db):
    cid = conversations.start(chat_db, "ship it")["id"]
    _a_turn(cid, "Checking the build now.", "Done: it is live.")
    assert conversations.get(chat_db, cid)["lastSaid"] == "Done: it is live."


def test_the_turn_log_keeps_the_answer_as_the_outcome(chat_db):
    feed = chat._MindFeed(conversations.start(chat_db, "ship it")["id"], "ship it")
    for text in ("Checking the build now.", "Done: it is live."):
        feed.saw({"type": "delta", "role": "text", "text": text})
        feed.saw({"type": "stats", "stats": {}})
    assert feed.said == "Done: it is live."
