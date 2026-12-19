"""What you say while he works waits in one list, and each thing in it can still be changed.

There were two queues. ⏎ put the words in this process, for the running turn's next round. ⌘⏎
kept them in the *window*: one slot for the whole app, polling `/attach` every two seconds to
learn what this process already knew. So a second ⌘⏎ — in any chat — silently replaced the first
after its box had been emptied, closing the pane took the words with it, and after twenty minutes
the window gave up and sent through the one path that aborts the turn it had been waiting for.

And the choice between them was final. On 2026-12-17 a new request typed with ⏎ a minute after a
question landed in the turn answering that question; the reply covered the question and the
request went unreported. Nothing on screen could say "that one is for afterwards".

So there is one list, here, per conversation. Every item has an id and a `when`, a round boundary
takes only what was said *to the turn*, the end of a turn sends what was queued behind it one turn
at a time, and until something takes an item it can be taken back or moved.
"""

from __future__ import annotations

import threading
import time

import pytest

from kith.api.routes import chat as route
from kith.infra.db import repositories as repo
from kith.kernel import events, live_turns
from kith.services import agents, conversations, steering


@pytest.fixture(autouse=True)
def a_clean_queue():
    steering.forget_everything()
    yield
    steering.forget_everything()
    live_turns._LIVE.clear()
    events.log._subscribers.clear()


@pytest.fixture
def client():
    from kith import settings
    from kith.api import auth
    from kith.app import create_app

    made = create_app()
    made.config["TESTING"] = True
    given = made.test_client()
    given.environ_base[f"HTTP_{auth.HEADER.upper().replace('-', '_')}"] = auth.token(settings.DATA_DIR)
    return given


class TestOneList:
    def test_a_round_takes_what_was_said_to_the_turn_and_leaves_what_was_queued_behind_it(self):
        steering.steer("c-1", "use the other file")
        steering.steer("c-1", "then do the UI side", when=steering.AFTER)

        assert steering.take("c-1") == "use the other file"
        assert [one["text"] for one in steering.items("c-1")] == ["then do the UI side"]

    def test_the_end_of_a_turn_sends_one_and_keeps_the_rest_in_order(self):
        """Three requests sent as one message is how the second and third go unanswered."""
        for said in ("first", "second", "third"):
            steering.steer("c-1", said, when=steering.AFTER)

        assert steering.take_next("c-1")["content"] == "first"
        assert [one["text"] for one in steering.items("c-1")] == ["second", "third"]

    def test_a_second_queued_message_does_not_replace_the_first(self):
        steering.steer("c-1", "first", when=steering.AFTER)
        steering.steer("c-1", "second", when=steering.AFTER)
        assert [one["text"] for one in steering.items("c-1")] == ["first", "second"]

    def test_one_chat_queuing_leaves_another_chats_queue_alone(self):
        """The window's slot was one per process: ⌘⏎ in chat B dropped what chat A was holding."""
        steering.steer("c-1", "mine", when=steering.AFTER)
        steering.steer("c-2", "theirs", when=steering.AFTER)
        assert [one["text"] for one in steering.items("c-1")] == ["mine"]

    def test_something_held_for_later_is_not_your_person_said_something(self):
        """`agents` wait keeps the turn on this count, and a message for afterwards is no reason to."""
        steering.steer("c-1", "later", when=steering.AFTER)
        assert steering.waiting("c-1") == 0

    def test_a_picture_goes_with_the_message_it_was_queued_with(self):
        shot = {"kind": "image", "name": "shot.png", "mediaType": "image/png", "data": "AAAA"}
        steering.steer("c-1", "this page", [shot], when=steering.AFTER)

        assert steering.items("c-1")[0]["attached"] == ["shot.png"]
        assert steering.take_next("c-1")["attachments"] == [shot]

    def test_a_full_side_refuses_rather_than_dropping(self):
        for index in range(steering.MAX_WAITING):
            assert steering.steer("c-1", f"steer {index}")
        assert steering.steer("c-1", "one too many") == ""
        assert steering.steer("c-1", "but this can wait", when=steering.AFTER)


class TestChangingYourMind:
    def test_one_can_be_taken_back_and_the_rest_stay(self):
        first = steering.steer("c-1", "first", when=steering.AFTER)
        steering.steer("c-1", "second", when=steering.AFTER)

        assert steering.withdraw("c-1", first) is True
        assert [one["text"] for one in steering.items("c-1")] == ["second"]

    def test_taking_back_what_is_already_gone_says_so(self):
        id = steering.steer("c-1", "gone")
        steering.take("c-1")
        assert steering.withdraw("c-1", id) is False

    def test_a_steer_can_be_made_to_wait(self):
        """The December case: a new request, typed with ⏎, that should have had a turn of its own.
        (A round can take a steer within seconds, so this button is the second chance; ⌘⏎ is the first.)"""
        id = steering.steer("c-1", "put ten agents on the edge cases")

        assert steering.move("c-1", id, steering.AFTER) is True
        assert steering.take("c-1") == ""
        assert steering.take_next("c-1")["content"] == "put ten agents on the edge cases"

    def test_something_queued_can_be_sent_to_the_turn_instead(self):
        id = steering.steer("c-1", "actually this matters now", when=steering.AFTER)

        assert steering.move("c-1", id, steering.NOW) is True
        assert steering.take("c-1") == "actually this matters now"

    def test_moving_what_is_gone_says_so(self):
        assert steering.move("c-1", "nope", steering.NOW) is False


class TestTheRoute:
    def test_it_is_queued_behind_the_running_turn_and_listed(self, client):
        running = live_turns.begin("c-9")
        try:
            answer = client.post("/api/chat/c-9/steer", json={"message": "then the docs", "when": "after"})
            body = answer.get_json()
            assert body["steering"] is True and body["when"] == "after" and body["id"]

            waiting = client.get("/api/chat/c-9/steer").get_json()
            assert waiting["items"] == [
                {"id": body["id"], "text": "then the docs", "attached": [], "when": "after"}
            ]
            assert waiting["pending"] == [], "not something the next round will read"
        finally:
            live_turns.finish(running)

    def test_with_nothing_running_the_window_is_told_to_send_it_itself(self, client):
        body = client.post(
            "/api/chat/c-9/steer", json={"message": "then the docs", "when": "after"}
        ).get_json()
        assert body["steering"] is False
        assert steering.items("c-9") == []

    def test_one_is_taken_back(self, client):
        first = steering.steer("c-9", "first", when=steering.AFTER)
        steering.steer("c-9", "second", when=steering.AFTER)

        assert client.delete(f"/api/chat/c-9/steer/{first}").get_json() == {"withdrawn": True}
        assert [one["text"] for one in steering.items("c-9")] == ["second"]

    def test_send_now_hands_it_to_the_running_turn(self, client, monkeypatch):
        sent: list = []
        monkeypatch.setattr(route, "_send_unread_steer", lambda *a: sent.append(a))
        id = steering.steer("c-9", "now, please", when=steering.AFTER)
        running = live_turns.begin("c-9")
        try:
            assert client.patch(f"/api/chat/c-9/steer/{id}", json={"when": "now"}).get_json() == {
                "moved": True
            }
        finally:
            live_turns.finish(running)

        assert sent == [], "a turn is running, so it goes into that one"
        assert steering.pending("c-9") == ["now, please"]

    def test_send_now_with_nothing_running_starts_a_turn_with_it(self, client, monkeypatch):
        """After a Stop the queue is held, and this is what lets it go."""
        sent: list = []
        monkeypatch.setattr(route, "_send_unread_steer", lambda *a: sent.append(a))
        id = steering.steer("c-9", "go on then", when=steering.AFTER)

        body = client.patch(f"/api/chat/c-9/steer/{id}", json={"when": "now"}).get_json()

        assert body == {"moved": True, "sent": True}
        assert sent == [("c-9", "go on then", [])]
        assert steering.items("c-9") == []

    def test_wait_holds_a_steer_for_after_the_turn(self, client):
        id = steering.steer("c-9", "this can wait")
        running = live_turns.begin("c-9")
        try:
            assert client.patch(f"/api/chat/c-9/steer/{id}", json={"when": "after"}).get_json() == {
                "moved": True
            }
        finally:
            live_turns.finish(running)
        assert steering.pending("c-9") == []
        assert steering.items("c-9")[0]["when"] == "after"


class TestTheEndOfATurn:
    """Through `begin_turn` with the model replaced, so what is checked is the turn's own `finally`
    and not a copy of its condition."""

    def _run(self, monkeypatch, db, lines, *, stop: bool = False) -> tuple[str, list[tuple]]:
        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        conv = str(conversations.start(db, "build the thing")["id"])
        sent: list[tuple] = []
        monkeypatch.setattr(route, "_send_unread_steer", lambda *a: sent.append(a))
        monkeypatch.setattr(route, "_build_messages", lambda *a, **k: [])
        monkeypatch.setattr(route, "_record_present", lambda *a, **k: None)
        monkeypatch.setattr(route, "_tool_block_chars", lambda: 0)
        monkeypatch.setattr(
            route.tools, "host", lambda *a, **k: type("H", (), {"schemas": lambda self: []})()
        )

        def turn(*_a, stop_switch=None, **_k):
            # Said while he works, as the window would: the turn is live by now.
            steering.steer(conv, "then the UI side", when=steering.AFTER)
            steering.steer(conv, "then the docs", when=steering.AFTER)
            if stop:
                stop_switch.set()
            yield from lines

        monkeypatch.setattr(route, "_turn", turn)

        live = route.begin_turn(conv, None, lambda: [])
        for _ in range(200):
            if live.done:
                break
            time.sleep(0.01)
        time.sleep(0.05)  # `finish` releases readers before the unread message is sent
        return conv, sent

    def test_the_first_thing_queued_is_sent_and_the_next_waits_for_that_turn(self, monkeypatch, db):
        conv, sent = self._run(monkeypatch, db, ['{"type": "done"}\n'])

        assert sent == [(conv, "then the UI side", [])]
        assert [one["text"] for one in steering.items(conv)] == ["then the docs"]

    def test_a_stopped_turn_holds_the_queue(self, monkeypatch, db):
        """Queued work starting on top of a turn he just called off is a Stop that did not stop."""
        conv, sent = self._run(monkeypatch, db, ['{"type": "done"}\n'], stop=True)

        assert sent == []
        assert [one["text"] for one in steering.items(conv)] == ["then the UI side", "then the docs"]

    def test_a_failed_turn_holds_the_queue(self, monkeypatch, db):
        conv, sent = self._run(monkeypatch, db, ['{"type": "error", "message": "the provider timed out"}\n'])

        assert sent == []
        assert len(steering.items(conv)) == 2

    def test_a_steer_nobody_read_still_goes_first_even_after_a_stop(self, monkeypatch, db):
        """Unchanged: something said *to* the turn that it never read is sent, stopped or not."""
        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        conv = str(conversations.start(db, "build the thing")["id"])
        sent: list[tuple] = []
        monkeypatch.setattr(route, "_send_unread_steer", lambda *a: sent.append(a))
        monkeypatch.setattr(route, "_build_messages", lambda *a, **k: [])
        monkeypatch.setattr(route, "_record_present", lambda *a, **k: None)
        monkeypatch.setattr(route, "_tool_block_chars", lambda: 0)
        monkeypatch.setattr(
            route.tools, "host", lambda *a, **k: type("H", (), {"schemas": lambda self: []})()
        )

        def turn(*_a, stop_switch=None, **_k):
            steering.steer(conv, "no, the other file")
            steering.steer(conv, "then the docs", when=steering.AFTER)
            stop_switch.set()
            yield '{"type": "done"}\n'

        monkeypatch.setattr(route, "_turn", turn)
        live = route.begin_turn(conv, None, lambda: [])
        for _ in range(200):
            if live.done:
                break
            time.sleep(0.01)
        time.sleep(0.05)

        assert sent == [(conv, "no, the other file", [])]
        assert [one["text"] for one in steering.items(conv)] == ["then the docs"]


class TestOnlyOneTurnStarts:
    """A queued message and an agent's report can both want to start the next turn, at once.

    He ends his turn to wait for his agents now, so the moment a queued message goes is the moment
    reports come in. Each starter asked "is a turn running?" and then began one, without a lock:
    both could hear "no", and `live_turns.begin` replaces the record — the loser is a run nobody
    can see or stop. Through the real `begin_turn` and the real starters, with the model replaced
    by one that holds the turn open.
    """

    @pytest.fixture
    def chat(self, monkeypatch, db):
        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        monkeypatch.setattr(agents, "AGENT_DB_PATH", db)
        monkeypatch.setattr(route, "_build_messages", lambda *a, **k: [])
        monkeypatch.setattr(route, "_record_present", lambda *a, **k: None)
        monkeypatch.setattr(route, "_tool_block_chars", lambda: 0)
        monkeypatch.setattr(
            route.tools, "host", lambda *a, **k: type("H", (), {"schemas": lambda self: []})()
        )
        release = threading.Event()
        begun: list[str] = []

        def turn(*_a, **_k):
            release.wait(timeout=10)
            yield '{"type": "done"}\n'

        monkeypatch.setattr(route, "_turn", turn)
        real = live_turns.begin
        monkeypatch.setattr(
            live_turns,
            "begin",
            lambda conversation_id: begun.append(conversation_id) or real(conversation_id),
        )
        conv = str(conversations.start(db, "build the thing")["id"])
        try:
            yield conv, begun
        finally:
            release.set()
            for _ in range(300):
                if live_turns.current(conv) is None:
                    break
                time.sleep(0.01)
            steering.forget(conv)

    def test_a_queued_message_does_not_start_a_turn_beside_one_that_just_began(self, chat):
        """A report got there first: the message goes back on the list for that turn to read."""
        conv, begun = chat
        route.begin_turn(conv, None, lambda: [])

        route._send_unread_steer(conv, "then the UI side", [])

        assert begun == [conv], "a second turn began in a conversation that had one running"
        assert steering.pending(conv) == ["then the UI side"]

    def test_mail_does_not_start_a_turn_beside_one_that_just_began(self, chat, db):
        conv, begun = chat
        route.begin_turn(conv, None, lambda: [])
        repo.agent_mail.post(db, conv, "", "notice", "a build finished")

        assert route.start_from_mail(conv) is None

        assert begun == [conv]
        assert repo.agent_mail.waiting(db, conv), "the mail was taken by a turn that never started"

    def test_many_starters_at_once_begin_one_turn(self, chat, db):
        """Every door at the same instant: queued messages, mail and a wake. One turn; nothing lost."""
        conv, begun = chat
        repo.agent_mail.post(db, conv, "", "notice", "a build finished")
        gate = threading.Barrier(6)

        def go(start):
            gate.wait(timeout=5)
            start()

        starters = [
            lambda: route._send_unread_steer(conv, "then the UI side", []),
            lambda: route._send_unread_steer(conv, "then the docs", []),
            lambda: route.start_from_mail(conv),
            lambda: route.start_from_mail(conv),
            lambda: route._wake(conv, "a reminder came due"),
            lambda: route._wake(conv, "another came due"),
        ]
        threads = [threading.Thread(target=go, args=(one,)) for one in starters]
        for one in threads:
            one.start()
        for one in threads:
            one.join(timeout=10)

        assert begun == [conv], f"{len(begun)} turns began at once in one conversation"
