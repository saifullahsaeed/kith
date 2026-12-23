"""Screens that changed are judged once before the work is called done, and at most twice.

2026-12-22: three agents changed an admin portal's screens in 41 edits and handed them over. Every
one of them had read what a good screen looks like. The person saw the cramped page two minutes
after it went live. So a screen that has been opened is also asked about: did anyone but the one who
wrote it say how it looks?

A check that never lets go is worse than none, so most of these are about when it stays quiet.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from kith.infra.db import repositories as repo
from kith.services import conversations, critic, evidence, finishing, screens, tuning

#: One red pixel.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP4z8DwHwAFAAH/VscvDQAAAABJRU5ErkJggg=="
)

PAGE = "/p/admin/src/LogsPage.tsx"
THEME = "/p/admin/src/theme.css"


@pytest.fixture
def chat() -> str:
    made = str(conversations.start(evidence.AGENT_DB_PATH, "make the logs page")["id"])
    conversations.record(evidence.AGENT_DB_PATH, made, "user", "make the logs page")
    return made


@pytest.fixture
def seen(monkeypatch, tmp_path) -> dict:
    """What `services/screens` says: every changed screen opened, and the pictures that were taken."""
    shot = tmp_path / "logs.png"
    shot.write_bytes(PNG)
    says: dict = {"unseen": [], "looks": [{"url": "http://localhost/logs", "pictures": [str(shot)]}]}
    monkeypatch.setattr(screens, "unseen", lambda conversation_id: says["unseen"], raising=False)
    monkeypatch.setattr(screens, "looks_since_edit", lambda conversation_id: says["looks"], raising=False)
    monkeypatch.setattr(critic, "model_capabilities", lambda: {"images": True})
    says["shot"] = str(shot)
    return says


def _edit(chat: str, lines: int, *paths: str) -> None:
    evidence.note(chat, "edit", {"paths": list(paths or (PAGE,)), "lines": lines})


def _judged(chat: str, *worst: str, **more) -> None:
    said = {"pictures": [], "against": [], "worst": list(worst), "must": len(worst), "files": []}
    evidence.note(chat, "critique", {**said, **more})


class TestWhenItIsAsked:
    def test_a_screens_worth_of_changes_that_nobody_judged(self, db, chat, seen):
        _edit(chat, 60, PAGE)
        _edit(chat, 25, THEME)

        held = critic.hold(chat)
        assert held is not None
        assert held.key == "critic" and held.blocks
        assert "85 lines" in held.said and "LogsPage.tsx" in held.said and "theme.css" in held.said

    def test_it_names_the_call_with_the_pictures_already_taken(self, db, chat, seen):
        """A hold that says what to do in words is a rule. This one is the call, ready to make."""
        _edit(chat, 60)
        held = critic.hold(chat)
        assert held is not None
        assert 'design(action="critique"' in held.said
        assert f"pictures={json.dumps([seen['shot']])}" in held.said

    def test_the_latest_picture_of_each_page_and_not_every_one_taken(self, db, chat, seen, tmp_path):
        shots = [str(tmp_path / f"{name}.png") for name in ("old", "new", "home")]
        for one in shots:
            Path(one).write_bytes(PNG)
        seen["looks"] = [
            {"url": "/logs", "pictures": [shots[0]]},
            {"url": "/logs", "pictures": [shots[1]]},
            {"url": "/", "pictures": [shots[2]]},
        ]
        _edit(chat, 60)
        held = critic.hold(chat)
        assert held is not None
        assert shots[1] in held.said and shots[2] in held.said and shots[0] not in held.said

    def test_a_drawing_on_a_canvas_counts(self, db, chat, seen):
        _edit(chat, 90, "/k/Kith/canvases/sign-in/sign-in.dc.html")
        assert critic.hold(chat) is not None

    def test_through_the_one_door_it_is_said_once_and_blocks_the_last_tick(self, db, chat, seen):
        _edit(chat, 60)
        assert [one.key for one in finishing.blocking(chat)] == ["critic"]
        assert "critique" in finishing.before_ending(chat)
        _edit(chat, 4)
        assert finishing.before_ending(chat) == "", "a few more lines of the same screen is not news"

    def test_an_agent_that_leaves_it_undone_tells_its_handler(self, db, chat, seen):
        _edit(chat, 60)
        (line,) = finishing.for_report(chat)
        assert "LogsPage.tsx" in line and "judged" in line


class TestWhenItStaysQuiet:
    def test_a_small_fix(self, db, chat, seen):
        _edit(chat, critic.ENOUGH_LINES - 1)
        assert critic.hold(chat) is None

    def test_changes_that_draw_nothing(self, db, chat, seen):
        _edit(chat, 400, "/p/api/models.py")
        _edit(chat, 200, "/p/admin/src/LogsPage.test.tsx")
        assert critic.hold(chat) is None

    def test_one_call_that_changed_mostly_other_files(self, db, chat, seen):
        """An edit carries one line count for every file it touched. Counting all of it as screen
        would send a server change to the critic because one label moved with it."""
        _edit(chat, 40, PAGE, "/p/a.py", "/p/b.py", "/p/c.py")
        assert critic.hold(chat) is None

    def test_a_screen_nobody_has_opened_yet(self, db, chat, seen):
        """That is `screens`' to say, and there is no picture to judge until it is settled."""
        _edit(chat, 60)
        seen["unseen"] = [PAGE]
        assert critic.hold(chat) is None

    def test_no_picture_that_is_still_there(self, db, chat, seen):
        """Without one there is no call to name, and a hold nobody can settle would hold the last
        step of a list for good."""
        _edit(chat, 60)
        seen["looks"] = [{"url": "/logs", "pictures": ["/gone/shot.png"]}, {"url": "/x"}]
        assert critic.hold(chat) is None

    def test_a_picture_the_call_would_refuse_is_not_named(self, db, chat, seen, tmp_path, monkeypatch):
        """The hold is a call to make as it stands. One that names a file over the limit is refused, settles
        nothing, and is asked for again."""
        monkeypatch.setattr(critic.sandbox.files, "_MAX_IMAGE_BYTES", len(PNG))
        big = tmp_path / "whole-page.png"
        big.write_bytes(PNG + b"\0")
        _edit(chat, 60)
        seen["looks"].append({"url": "http://localhost/whole", "pictures": [str(big)]})
        held = critic.hold(chat)
        assert held is not None and seen["shot"] in held.said and str(big) not in held.said

    def test_a_model_that_cannot_see_pictures(self, db, chat, seen, monkeypatch):
        monkeypatch.setattr(critic, "model_capabilities", lambda: {"images": False})
        _edit(chat, 60)
        assert critic.hold(chat) is None
        tuning.apply({"critic_model": "other/eye"})
        assert critic.hold(chat) is not None, "one that can was named"

    def test_while_nothing_can_say_what_was_seen(self, db, chat, seen, monkeypatch):
        _edit(chat, 60)
        monkeypatch.delattr(screens, "unseen", raising=False)
        assert critic.hold(chat) is None

    def test_work_that_belongs_to_nobody(self, db, seen):
        assert critic.hold("") is None


class TestAfterACritique:
    def test_a_clean_one_settles_it(self, db, chat, seen):
        _edit(chat, 60)
        _judged(chat)
        assert critic.hold(chat) is None
        _edit(chat, 10)
        assert critic.hold(chat) is None, "and a touch-up after it is not a new screen"
        _edit(chat, 40)
        assert critic.hold(chat) is not None, "but another screen's worth is"

    def test_one_that_asked_for_changes_is_shown_the_fix(self, db, chat, seen):
        _edit(chat, 60)
        _judged(chat, "the table: cut off at the right. let it scroll.")
        assert critic.hold(chat) is None, "nothing has changed since it was judged"

        _edit(chat, 3)
        again = critic.hold(chat)
        assert again is not None and again.blocks and "asked for changes" in again.said

    def test_small_things_are_not_worth_a_second_look(self, db, chat, seen):
        """On a finished page it still found something each time, a date that wrapped, and every look
        is a minute the person waits."""
        _edit(chat, 60)
        _judged(chat, "the Checked column: the date wraps. widen it.", must=0)
        _edit(chat, 40)
        assert critic.hold(chat) is None

    def test_the_second_ask_is_not_swallowed_as_the_first_one_again(self, db, chat, seen):
        _edit(chat, 60)
        assert finishing.before_ending(chat)
        _judged(chat, "the table: cut off at the right. let it scroll.")
        _edit(chat, 3)
        assert "asked for changes" in finishing.before_ending(chat)

    def test_never_more_than_two_for_one_batch(self, db, chat, seen):
        """The second may ask for changes too, and those can be a screen's worth. A third would be
        the critic arguing with him while the person waits."""
        _edit(chat, 60)
        _judged(chat, "a: b. c.")
        _edit(chat, 20)
        _judged(chat, "d: e. f.")
        _edit(chat, 80)
        assert critic.hold(chat) is None

    def test_what_the_person_asks_for_next_is_a_new_batch(self, db, chat, seen):
        _edit(chat, 60)
        _judged(chat, "a: b. c.")
        _edit(chat, 20)
        _judged(chat, "d: e. f.")
        _edit(chat, 80)
        conversations.record(evidence.AGENT_DB_PATH, chat, "user", "now the settings page")
        assert critic.hold(chat) is None, "the fixes from before they spoke belong to the last one"
        _edit(chat, 60, "/p/admin/src/SettingsPage.tsx")
        held = critic.hold(chat)
        assert held is not None and "60 lines" in held.said and "LogsPage" not in held.said

    def test_a_critic_that_could_not_be_reached_does_not_hold_the_work(self, db, chat, seen):
        """The last step of a task list waits for this. A provider that is down would keep the list
        open for as long as it was down."""
        _edit(chat, 60)
        _judged(chat, failed="Cloud model returned 503")
        _edit(chat, 60)
        assert critic.hold(chat) is None

    @pytest.mark.parametrize("ending", ["two looks", "a failure"])
    def test_the_next_page_of_the_same_turn_is_still_asked_about(self, db, chat, seen, ending):
        """An agent builds four pages in one turn and nobody speaks to it in between. Two looks at the
        first, or one provider error, must not be the last anyone hears of the other three."""
        _edit(chat, 60)
        if ending == "two looks":
            _judged(chat, "a: b. c.")
            _edit(chat, 20)
            _judged(chat, "d: e. f.")
        else:
            _judged(chat, failed="Cloud model returned 503")
        _edit(chat, 50)
        assert critic.hold(chat) is None, "the page that had its looks"

        _edit(chat, 45, "/p/admin/src/SettingsPage.tsx")
        _edit(chat, 50)
        held = critic.hold(chat)
        assert held is not None
        assert "45 lines" in held.said and "LogsPage" not in held.said, "and only the new one is asked about"

    def test_judging_someone_elses_screen_asks_for_nothing(self, db, chat, seen):
        """ "What do you think of this one?" about a picture they sent is a critique with nothing of
        his behind it. The small edit he makes next is not a fix to it."""
        _judged(chat, "the title: cut off. make it shorter.")
        _edit(chat, 3)
        assert critic.hold(chat) is None


def test_the_row_it_reads_the_model_from_is_there(db, chat):
    row = repo.conversations.get(evidence.AGENT_DB_PATH, chat)
    assert row is not None and "model_used" in row
