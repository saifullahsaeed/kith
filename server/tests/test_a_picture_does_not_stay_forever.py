"""What a look at an image costs, and how many times it gets charged.

Measured on a real turn — "review my CV" — before any of this existed:

    round  5   prompt    61,844
    round  6   prompt   616,415   <- three page renders arrive
    round 20   prompt   686,748   <- and are still there, fifteen rounds later

    TOTALS     prompt 10,105,837   uncached 2,759,572

Two separate faults, and each one alone would have been enough.

The first is that the base64 was never removed from the tool result. The line meant to do
it spread the *outer* envelope — `{**result, "image": "..."}` — while the data URI sat on
the inner dict, so it added a decorative key and left 228,000 characters exactly where they
were. Every picture therefore went in twice: once as an image part, which a provider counts
as a few hundred tokens, and once as text, which it counts at about one token per character.

The second is that an image rides as its own user message, and the compactor only ever
walked `role == "tool"`. Nothing could take a picture out of the conversation once it was
in, so looking at one page cost the same as looking at it on every round that followed.
"""

from __future__ import annotations

import json

import pytest

from kith.services import tuning
from kith.services.agent_loop import _images_from, without_image
from kith.services.turn import history as turn_history
from kith.services.turn.history import _carries_image, _compact_images

BIG = "data:image/jpeg;base64," + "A" * 228_000


def wrapped(path: str = "/x/page-1.jpg") -> dict:
    """A tool result in the shape the loop actually receives: inside the {ok, result}
    envelope the runner wraps every handler's return value in."""
    return {
        "ok": True,
        "result": {"path": path, "bytes": 171_000, "image": BIG, "note": "Look at it."},
    }


def looked_at(path: str) -> dict:
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": f"Here is {path}:"},
            {"type": "image_url", "image_url": {"url": BIG}},
        ],
    }


class TestTheBase64LeavesTheToolResult:
    def test_the_picture_is_still_found_inside_the_envelope(self):
        assert [one["image"] for one in _images_from(wrapped())] == [BIG]

    def test_and_is_gone_from_the_result_that_goes_into_the_conversation(self):
        text = json.dumps(without_image(wrapped()))
        assert "AAAA" not in text
        # The 228,169-character message that used to be sent every round.
        assert len(text) < 1_000

    def test_it_says_where_the_picture_went_rather_than_going_quiet(self):
        cleaned = without_image(wrapped())
        assert "shown to you" in cleaned["result"]["image"]

    def test_the_rest_of_the_result_survives(self):
        cleaned = without_image(wrapped())
        assert cleaned["result"]["path"] == "/x/page-1.jpg"
        assert cleaned["result"]["bytes"] == 171_000
        assert cleaned["ok"] is True

    def test_an_unwrapped_result_is_handled_too(self):
        """Being right about only today's shape is what caused this in the first place."""
        text = json.dumps(without_image({"path": "/x.png", "image": BIG}))
        assert "AAAA" not in text

    def test_a_result_with_no_picture_is_untouched(self):
        same = {"ok": True, "result": {"output": "hello", "exitCode": 0}}
        assert without_image(same) == same

    def test_a_result_that_is_not_a_dict_is_returned_as_is(self):
        assert without_image("just text") == "just text"


#: One picture's characters, as the conversation carries them.
PICTURE = len(BIG)


def sent(convo: list[dict]) -> list[str]:
    """Each message as it goes out, so a test can say whether one already sent was rewritten."""
    return [json.dumps(m) for m in convo]


def held(convo: list[dict]) -> int:
    """Characters of picture data still riding whole."""
    return sum(
        len(part["image_url"]["url"])
        for m in convo
        if isinstance(m.get("content"), list)
        for part in m["content"]
        if isinstance(part, dict) and part.get("type") == "image_url"
    )


class TestAPictureStaysUntilThereIsAReasonToLetItGo:
    """Setting a picture down rewrites a message that has already been sent, and everything after
    it is then billed again uncached.

    The rule this replaces kept the newest two picture messages and set down the third-newest on
    every new look. The comment beside it said that message was "a round or two back"; it was
    wherever the look before last happened. Measured 2026-12-07 on the driving-simulator turn:
    all 11 history rewrites came the round after a screenshot read, one of them rewrote message 9
    of 142 and re-billed 174k tokens, and together they were 12% of the chat. Dec 4-7 overall:
    96 rounds, $3.61. A picture costs ~1,200 tokens, so carrying one to the next fold costs about
    $0.008 against $0.058 for an average set-down.

    So pictures stay. A fold takes the ones in the middle with it, and only bytes are capped: a
    block of picture data (`PICTURE_BLOCK_CHARS`), counted from the first picture, and when the
    newest look starts a new block everything before it goes in one rewrite instead of one per look.
    """

    def test_pictures_under_the_block_are_all_kept(self):
        convo = [looked_at(f"/p{n}.jpg") for n in range(6)]
        _compact_images(convo)
        assert all(_carries_image(m) for m in convo)

    def test_a_new_picture_leaves_everything_already_sent_as_it_was(self):
        convo: list[dict] = []
        for n in range(6):
            before = sent(convo)
            convo.append(looked_at(f"/p{n}.jpg"))
            convo.append({"role": "assistant", "content": f"page {n} looks fine"})
            _compact_images(convo)
            assert sent(convo)[: len(before)] == before, f"look {n} rewrote history"

    def test_past_the_block_the_older_ones_go_together(self, monkeypatch):
        monkeypatch.setattr(turn_history, "PICTURE_BLOCK_CHARS", 3 * PICTURE, raising=False)
        convo: list[dict] = []
        rewrites = 0
        for n in range(9):
            before = sent(convo)
            convo.append(looked_at(f"/p{n}.jpg"))
            _compact_images(convo)
            rewrites += sent(convo)[: len(before)] != before
        # At the fourth and seventh look, each setting down three, not once per look past the second.
        assert rewrites == 2
        assert [_carries_image(m) for m in convo] == [False] * 6 + [True] * 3

    def test_what_rides_whole_never_passes_the_block_and_one_more(self, monkeypatch):
        """The bound that keeps the Oct 21 failure away: a request body of 18MB of screenshots."""
        block = 3 * PICTURE
        monkeypatch.setattr(turn_history, "PICTURE_BLOCK_CHARS", block, raising=False)
        convo: list[dict] = []
        for n in range(10):
            convo.append(looked_at(f"/p{n}.jpg"))
            _compact_images(convo)
            assert held(convo) <= block + PICTURE

    def test_an_older_one_keeps_its_name(self, monkeypatch):
        """So he can tell a picture he looked at from one he never opened."""
        monkeypatch.setattr(turn_history, "PICTURE_BLOCK_CHARS", PICTURE, raising=False)
        convo = [looked_at("/work/page-1.jpg"), looked_at("/work/page-2.jpg")]
        _compact_images(convo)
        assert "/work/page-1.jpg" in convo[0]["content"]
        assert "read the file again" in convo[0]["content"].lower()

    def test_running_it_twice_changes_nothing_the_second_time(self, monkeypatch):
        monkeypatch.setattr(turn_history, "PICTURE_BLOCK_CHARS", PICTURE, raising=False)
        convo = [looked_at("/a.jpg"), looked_at("/b.jpg")]
        _compact_images(convo)
        once = json.dumps(convo)
        _compact_images(convo)
        assert json.dumps(convo) == once

    def test_ordinary_messages_are_left_alone(self):
        convo = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
            {"role": "tool", "tool_name": "shell", "content": '{"output": "ok"}'},
        ]
        before = json.dumps(convo)
        _compact_images(convo)
        assert json.dumps(convo) == before


class TestTheCountKnobIsGone:
    def test_keep_images_is_not_a_setting_any_more(self):
        """A count of pictures is the wrong unit: the cost is a rewrite, and the limit is bytes."""
        from kith.domain.tuning import for_key

        with pytest.raises(ValueError):
            for_key("keep_images")


class TestAnOldWriteLetsGoOfTheFile:
    """The third channel, and the last one nothing was watching.

    `read_file` and `shell` cap their output at 8,000 characters and the compactor trims
    those results as they age. But `write_file`'s `content` argument *is* the file, and it
    travels on the assistant message — past every limit in the system, because none of them
    were looking at the calls.
    """

    def call(self, path: str, body: str) -> dict:
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {
                        "name": "write_file",
                        "arguments": json.dumps({"path": path, "content": body}),
                    },
                }
            ],
        }

    def args(self, message: dict) -> dict:
        return json.loads(message["tool_calls"][0]["function"]["arguments"])

    def test_an_old_write_keeps_its_path_and_drops_its_content(self):
        from kith.services.turn.history import _compact_call_arguments

        tuning.apply({"keep_full_tool_results": 1, "tool_stub_chars": 100})
        convo = [self.call("/big.py", "x" * 40_000), self.call("/small.py", "y" * 40_000)]
        _compact_call_arguments(convo)

        old = self.args(convo[0])
        assert old["path"] == "/big.py"  # still says what he wrote, and where
        assert "40,000 characters" in old["content"]
        assert "xxxx" not in old["content"]
        # The most recent one is untouched — he may still be working on it.
        assert self.args(convo[1])["content"] == "y" * 40_000

    def test_the_arguments_stay_valid_json(self):
        """A provider rejects the whole request otherwise, which would turn a saving into
        an outage."""
        from kith.services.turn.history import _compact_call_arguments

        tuning.apply({"keep_full_tool_results": 1, "tool_stub_chars": 100})
        convo = [self.call("/x.py", "z" * 5_000), self.call("/y.py", "z" * 5_000)]
        _compact_call_arguments(convo)
        assert isinstance(self.args(convo[0]), dict)
        assert "5,000 characters" in self.args(convo[0])["content"]

    def test_a_small_write_is_left_alone(self):
        from kith.services.turn.history import _compact_call_arguments

        tuning.apply({"keep_full_tool_results": 1, "tool_stub_chars": 1_200})
        convo = [self.call("/tiny.py", "print('hi')"), self.call("/other.py", "pass")]
        before = json.dumps(convo)
        _compact_call_arguments(convo)
        assert json.dumps(convo) == before

    def test_an_edit_drops_both_halves_of_the_replacement(self):
        from kith.services.turn.history import _compact_call_arguments

        tuning.apply({"keep_full_tool_results": 1, "tool_stub_chars": 100})
        edit = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {
                        "name": "edit_file",
                        "arguments": json.dumps({"path": "/a.py", "old": "o" * 9_000, "new": "n" * 9_000}),
                    },
                }
            ],
        }
        convo = [edit, self.call("/later.py", "x")]
        _compact_call_arguments(convo)
        args = self.args(convo[0])
        assert "9,000 characters" in args["old"] and "9,000 characters" in args["new"]
        assert args["path"] == "/a.py"

    def test_unparseable_arguments_are_left_alone_rather_than_corrupted(self):
        from kith.services.turn.history import _compact_call_arguments

        tuning.apply({"keep_full_tool_results": 1, "tool_stub_chars": 10})
        convo = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "write_file", "arguments": "{not json at all"}}
                ],
            },
            self.call("/later.py", "x"),
        ]
        before = json.dumps(convo)
        _compact_call_arguments(convo)
        assert json.dumps(convo) == before

    def test_running_it_twice_changes_nothing(self):
        from kith.services.turn.history import _compact_call_arguments

        tuning.apply({"keep_full_tool_results": 1, "tool_stub_chars": 100})
        convo = [self.call("/x.py", "q" * 20_000), self.call("/later.py", "x")]
        _compact_call_arguments(convo)
        once = json.dumps(convo)
        _compact_call_arguments(convo)
        assert json.dumps(convo) == once

    def test_the_floor_cannot_be_set_to_zero_so_a_lone_write_survives(self):
        """`keep_full_tool_results` has a minimum of 1, which three earlier versions of these
        tests did not know — they set it to 0, got 1, and asserted against a conversation
        where nothing was old enough to trim. All three passed without exercising a line."""
        from kith.domain.tuning import for_key

        assert for_key("keep_full_tool_results").coerce(0) == 1


class TestEveryRequestCarriesWhatTheLastOneDid:
    """`_compact_images` runs at the top of `_make_room` on every round.

    It used to keep only the newest two pictures, after the 2026-10-21 Though School conversation
    sent 63 screenshots, 18.3MB of base64, on every round, and four turns in a row died with "The
    write operation timed out" (urllib3 sends the body under the 10s *connect* timeout). The bound
    on bytes stays; what changed is that it is a block, not a count.
    """

    def roomy(self, convo: list[dict]):
        from kith.domain.chat import Config
        from kith.llm import ledger
        from kith.llm.budget import ContextBudget
        from kith.services import agent_loop

        events = agent_loop._make_room(
            convo,
            [],
            ContextBudget(window=1_000_000),
            take_reading=lambda: ledger.take(convo, [], window=1_000_000),
            config=Config(
                model="m", num_ctx=0, num_predict=0, system="", think=False, context_window=1_000_000
            ),
            host="",
        )
        while True:
            try:
                next(events)
            except StopIteration:
                return

    def look(self, convo: list[dict], n: int) -> None:
        convo.append({"role": "user", "content": f"look at page {n}"})
        convo.append(looked_at(f"/p{n}.jpg"))
        convo.append({"role": "assistant", "content": f"page {n} looks fine"})

    def history(self, pictures: int) -> list[dict]:
        convo: list[dict] = [{"role": "system", "content": "persona"}]
        for n in range(pictures):
            self.look(convo, n)
        return convo

    def test_a_conversation_with_room_to_spare_keeps_its_pictures(self):
        tuning.apply({"fold_at_tokens": 1_000_000})
        convo = self.history(6)
        self.roomy(convo)
        assert sum(_carries_image(m) for m in convo) == 6

    def test_the_next_turn_sends_the_same_bytes_this_one_ended_on(self, monkeypatch):
        """The turn grows a look at a time; the next turn's replay hands every picture back whole
        at once. The rule has to land both on the same messages, or the next turn re-bills from
        the first one they disagree on."""
        monkeypatch.setattr(turn_history, "PICTURE_BLOCK_CHARS", 3 * PICTURE, raising=False)
        tuning.apply({"fold_at_tokens": 1_000_000})
        ended: list[dict] = [{"role": "system", "content": "persona"}]
        for n in range(8):
            self.look(ended, n)
            self.roomy(ended)
        assert any("set down" in str(m["content"]) for m in ended), "the block was never crossed"
        replayed = [*self.history(8), {"role": "user", "content": "next"}]
        self.roomy(replayed)
        assert sent(replayed)[: len(ended)] == sent(ended)

    def test_a_fold_settles_the_pictures_in_the_same_request(self, monkeypatch):
        """The fold takes the middle, and with it the picture data counted before the tail, so the
        tail's place in the blocks moves. Settled in the request the fold already rewrote, it is
        free; left to the next round's pass, it rewrites a message the fold just sent."""
        from kith.services import agent_loop, compaction

        monkeypatch.setattr(turn_history, "PICTURE_BLOCK_CHARS", 3 * PICTURE, raising=False)
        tuning.apply({"fold_at_tokens": 1_000_000})
        convo = self.history(5)  # pictures at 2, 5, 8, 11, 14; the last two in the second block

        def fold(c, ask, *_rest, **_how):
            del c[1:4]  # the first look, picture and all
            return compaction.Folded("notes", c[1:])

        monkeypatch.setattr(agent_loop.history, "fold_due", lambda used, window: True)
        monkeypatch.setattr(compaction, "can_fold", lambda c, *a, **k: True)
        monkeypatch.setattr(compaction, "fold", fold)
        self.roomy(convo)

        pictures = [m for m in convo if m["role"] == "user" and str(m["content"]).find("/p") >= 0]
        names = [("/p3.jpg" in json.dumps(m), _carries_image(m)) for m in pictures]
        assert (True, False) in names, "page 3 is in the old block now and should be set down"
        assert _carries_image(convo[-2])
