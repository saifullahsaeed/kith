"""A wake sits in the person's slot, and the fold must not mistake it for them.

A reminder firing, a background run reporting back — the harness starting a turn — is stored as
`system` and replayed as `user`, because a request has to end in something to answer. So to
everything that reads the replayed history it looked exactly like the person speaking, and the
fold reads it twice: for the questions it carries forward word for word, and for the recent
turns it keeps whole.

Measured on real conversations: wakes were 94% of the characters one fold carried as "what they
asked", which spent the ceiling on the harness and dropped the person's oldest requests first.
And at one fold the protected tail was five wakes and the new message, so the person's own last
request — one turn further back — was folded into a summary while a reminder's prose stayed
verbatim.

`conversations.full_messages` marks every replayed wake `_wake: True`; these build that shape
directly.
"""

from __future__ import annotations

from kith.services import history


def _person(said: str) -> list[dict]:
    return [{"role": "user", "content": said}, {"role": "assistant", "content": f"re: {said}"}]


def _wake(said: str) -> list[dict]:
    return [{"role": "user", "content": said, "_wake": True}, {"role": "assistant", "content": "noted"}]


class TestWhatTheyAskedIsOnlyThem:
    def test_a_wake_is_not_carried_as_something_they_asked(self):
        convo = [
            *_person("check the VAT column"),
            *_wake("One of your reminders just fired"),
            *_person("and Q3?"),
        ]

        carried = [m["content"] for m in history._what_they_asked(convo, len(convo))]

        assert carried == ["check the VAT column", "and Q3?"]

    def test_wakes_cannot_crowd_their_words_out_of_the_ceiling(self):
        convo = [*_person("the one real request")]
        for _ in range(200):
            convo += _wake("A background run finished: " + "x" * 1_000)

        carried = [m["content"] for m in history._what_they_asked(convo, len(convo))]

        assert carried == ["the one real request"]

    def test_only_their_words_are_carried(self):
        """A message replays with the present-state blocks it was sent with (`_present`). Carried
        past a fold, those would come back beside every copied question — the clock and the
        project board of every day the conversation ran."""
        convo = [{"role": "user", "content": "check it", "_present": ["the clock at 09:00"]}]

        assert history._what_they_asked(convo, 1) == [{"role": "user", "content": "check it"}]


class TestNoNumberOfWakesLosesTheirLastRequest:
    """The measured case: the protected tail was five wakes and the new message, so the person's
    last request — one turn further back — was folded into a summary while a reminder's prose
    stayed word for word."""

    def _convo(self) -> list[dict]:
        convo = [*_person("A" * 2_000), *_person("their real last request " + "B" * 2_000)]
        for n in range(5):
            convo += _wake(f"reminder {n} " + "C" * 2_000)
        return convo

    def test_it_is_kept_word_for_word_wherever_the_cut_falls(self):
        convo = [*self._convo(), *_person("so, where are we?")]

        for keep in (100, 3_000, 9_000):
            kept, made = history.compact(convo, lambda _request: "the brief", max_chars=1, keep_chars=keep)

            assert made is not None
            said = [m["content"] for m in kept if m["role"] == "user"]
            assert [s for s in said if s.startswith("their real last request")], keep

    def test_the_turn_being_answered_is_kept_even_when_it_is_a_wake(self):
        convo = [*self._convo(), *_wake("a background run finished")[:1]]

        kept, made = history.compact(convo, lambda _request: "the brief", max_chars=1, keep_chars=100)

        assert made is not None
        assert kept[-1]["content"] == "a background run finished"

    def test_a_wake_the_fold_cuts_through_is_kept_because_the_turn_is_about_it(self):
        wake = {"role": "user", "content": "check the build", "_wake": True, "_present": ["the clock"]}
        work = [{"role": "assistant", "content": f"step {n} " + "x" * 500} for n in range(10)]

        kept, made = history.compact(
            [*_person("hello"), wake, *work], lambda _request: "the brief", max_chars=1, keep_chars=1_200
        )

        assert made is not None and made["through"] > 3
        assert wake in kept
