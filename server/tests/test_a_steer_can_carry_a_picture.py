"""A picture said to a running turn reaches it.

Steers were words only. The queue held strings, `/steer` read `message` and nothing else, and the
loop appended a plain-text user message. So a screenshot taken *because* of what he was doing —
the page he had just broken — could not reach the turn it was about: with words beside it the
words went and the picture stayed in the box; on its own, the window fell through to an ordinary
send and started a second turn beside the first.

Now a steer carries what is attached to it, the way a message does, and is turned into the
model's message by the same step — saved to his inbox, shown if the model can see, pointed at if
it cannot.
"""

from __future__ import annotations

import base64

import pytest

from kith import tools
from kith.config import default_config
from kith.infra import workspace as ws
from kith.kernel import live_turns
from kith.services import agent_loop, steering
from kith.services.turn import prompt

PNG = base64.b64encode(
    bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
        "00000049454e44ae426082"
    )
).decode()


def image(name="shot.png"):
    return {"kind": "image", "name": name, "mediaType": "image/png", "data": f"data:image/png;base64,{PNG}"}


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    monkeypatch.setattr(ws.paths.settings, "WORKSPACE_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(prompt, "model_capabilities", lambda: {"images": True, "known": True})
    steering.forget_everything()
    yield
    steering.forget_everything()
    live_turns._LIVE.clear()


class TestTheQueue:
    def test_a_picture_alone_is_something_to_say(self):
        assert steering.steer("c-1", "", [image()])
        assert steering.pending("c-1") == [""]
        assert steering.attached("c-1") == [["shot.png"]]

    def test_an_attachment_with_no_bytes_is_not(self):
        assert not steering.steer("c-1", "  ", [{"kind": "image", "name": "x.png", "data": ""}])

    def test_taking_it_takes_the_pictures_too(self):
        steering.steer("c-1", "this page", [image()])
        steering.steer("c-1", "and this one", [image("two.png")])
        taken = steering.take_message("c-1")
        assert taken["content"] == "this page\n\nand this one"
        assert [a["name"] for a in taken["attachments"]] == ["shot.png", "two.png"]
        assert steering.take_message("c-1") == {"content": "", "attachments": []}


class TestDelivery:
    def test_it_reaches_the_model_as_a_picture(self, db, monkeypatch, tmp_path):
        from kith.api.routes import chat as route
        from kith.services import conversations

        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        id = str(conversations.start(db, "hello")["id"])
        steering.steer(id, "it's white again", [image()])

        delivered = route._deliver_steer(id)

        assert isinstance(delivered, dict)
        kinds = [part["type"] for part in delivered["content"]]
        assert kinds == ["text", "image_url"]
        assert "it's white again" in delivered["content"][0]["text"]
        assert "inbox/shot.png" in delivered["content"][0]["text"]
        assert (tmp_path / "inbox" / "shot.png").is_file()
        assert delivered["said"] == "it's white again\n\n[attached shot.png]"

    def test_a_picture_alone_is_recorded_as_something(self, db, monkeypatch):
        """The transcript keeps text, not bytes. An empty user message is a blank bubble on reload
        and a turn boundary some providers refuse."""
        from kith.api.routes import chat as route
        from kith.services import conversations

        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        id = str(conversations.start(db, "hello")["id"])
        steering.steer(id, "", [image()])

        route._deliver_steer(id)

        assert conversations.full_messages(id)[-1]["content"] == "[attached shot.png]"

    def test_words_alone_are_delivered_as_they_were(self, db, monkeypatch):
        from kith.api.routes import chat as route
        from kith.services import conversations

        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        id = str(conversations.start(db, "hello")["id"])
        steering.steer(id, "change of plan")
        assert route._deliver_steer(id) == "change of plan"

    def test_the_loop_puts_the_picture_in_the_prompt(self, db, monkeypatch):
        seen: list[list[dict]] = []

        def fake(messages, *_a, **_k):
            seen.append(list(messages))
            yield {"type": "delta", "text": "ok"}

        monkeypatch.setattr(agent_loop, "_stream_once", fake)
        parts = [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:x"}}]
        handed = [{"content": parts, "said": "look\n\n[attached shot.png]"}]

        events = list(
            agent_loop._run_turn(
                [{"role": "user", "content": "the original task"}],
                default_config(),
                "host",
                db,
                tools.host(db, language_server=False),
                max_rounds=4,
                conversation_id="c1",
                steer=lambda: handed.pop() if handed else "",
            )
        )

        assert {"role": "user", "content": parts} in seen[0]
        assert {"type": "steered", "text": "look\n\n[attached shot.png]"} in events


class TestWhatTheTurnNeverRead:
    def test_its_pictures_go_with_it(self, db, monkeypatch):
        from kith.api.routes import chat as route
        from kith.services import conversations

        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        id = str(conversations.start(db, "hello")["id"])
        begun: list = []
        monkeypatch.setattr(route, "begin_turn", lambda *a, **k: begun.append(a) and None)

        route._send_unread_steer(id, "", [image()])

        assert len(begun) == 1
        history = begun[0][2]()
        assert history[-1]["content"] == "[attached shot.png]"
        assert [a["name"] for a in history[-1]["attachments"]] == ["shot.png"]
        # Merged onto the recorded copy, not appended beside it.
        assert sum(1 for m in history if m.get("content") == "[attached shot.png]") == 1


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


class TestTheRoute:
    def test_a_picture_alone_steers_a_running_turn(self, client, monkeypatch):
        from kith.api.routes import chat as route

        monkeypatch.setattr(route.live_turns, "current", lambda _id: object())
        monkeypatch.setattr(route.agents, "is_agent", lambda _id: False)

        answer = client.post("/api/chat/c-9/steer", json={"message": "", "attachments": [image()]})

        assert answer.get_json()["steering"] is True
        assert steering.attached("c-9") == [["shot.png"]]
        waiting = client.get("/api/chat/c-9/steer").get_json()
        assert (waiting["pending"], waiting["attached"]) == ([""], [["shot.png"]])

    def test_nothing_at_all_is_still_refused(self, client):
        assert client.post("/api/chat/c-9/steer", json={"message": " "}).status_code == 400
