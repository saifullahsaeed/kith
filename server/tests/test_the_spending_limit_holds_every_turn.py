"""The spending limit stops every turn that passes it, not only the first.

It was a limit per conversation, counted since the server started, and it latched: once a
conversation passed it, `_session_capped` held its id for good and `charge_session` stopped
metering it at all. Every later turn in that conversation ran with no limit until a restart.
That did not matter while a turn could only run a fixed number of rounds. With the round cap gone
(2026-12-04), it is the brake, and a brake that works once is not one.

So the limit is per turn: each turn starts its meter at zero, and stopping one turn says nothing
about the next. A person who says "carry on" after a turn was stopped gets a fresh limit, which is
what the note telling them so has always promised.
"""

from __future__ import annotations

import pytest

from kith.services import activity, tuning


@pytest.fixture
def limit(monkeypatch, never_the_real_database):
    caps = {"session_cost_cents": 100, "session_token_cap": 1_000_000}
    real = tuning.value
    monkeypatch.setattr(tuning, "value", lambda key: caps[key] if key in caps else real(key))
    return activity.Feed()


def test_a_turn_past_the_limit_is_stopped(limit):
    limit.new_turn("c1")
    assert limit.charge_session("c1", 1000, 0.60) is False
    assert limit.charge_session("c1", 1000, 0.60) is True


def test_the_next_turn_is_stopped_too(limit):
    limit.new_turn("c1")
    limit.charge_session("c1", 1000, 0.60)
    assert limit.charge_session("c1", 1000, 0.60) is True

    limit.new_turn("c1")
    assert limit.charge_session("c1", 1000, 0.60) is False, "a new turn starts from zero"
    assert limit.charge_session("c1", 1000, 0.60) is True, "and is stopped at the limit again"


def test_one_conversation_s_turn_does_not_reset_another_s(limit):
    limit.new_turn("c1")
    limit.new_turn("c2")
    limit.charge_session("c1", 1000, 0.90)
    limit.new_turn("c2")
    assert limit.charge_session("c1", 1000, 0.20) is True


def test_each_turn_s_recorder_starts_the_meter(monkeypatch, never_the_real_database):
    from kith.api.routes import chat as route

    started: list[str] = []
    monkeypatch.setattr(route.feed, "new_turn", started.append)

    route._MindFeed("c9", "hello")

    assert started == ["c9"]
