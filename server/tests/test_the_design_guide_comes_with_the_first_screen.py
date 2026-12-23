"""What makes a screen good arrives with the first screen file opened, not in a skill nobody reads.

2026-12-22: three agents edited a product's screens 41 times. The guidance existed and none of them
opened it, because nothing about editing a `.tsx` says "read a skill first". A folder's AGENTS.md
does reach them, since it comes attached to the first file under it (`services/instructions`), so
this comes the same way: once for a conversation, again when it changes, and never for a file that
draws nothing.
"""

from __future__ import annotations

import os

import pytest

from kith.infra import workspace
from kith.kernel import session_context
from kith.services import design_guide, instructions, touched
from kith.services import skills as registry
from kith.tools import computer, run_tool

GUIDE = "GUIDE: fill a card the way the other screens do\n"


@pytest.fixture
def guide(tmp_path, monkeypatch):
    """The skill as this install has it: a folder of our own, never the real one."""
    place = tmp_path / "skills"
    (place / design_guide.SKILL).mkdir(parents=True)
    manifest = place / design_guide.SKILL / "SKILL.md"
    manifest.write_text(f"---\nname: {design_guide.SKILL}\ndescription: SECRET FRONTMATTER\n---\n\n{GUIDE}")
    monkeypatch.setattr(registry, "root", lambda: place)
    return manifest


@pytest.fixture
def app(tmp_path, monkeypatch, guide):
    monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path / "work"))
    top = tmp_path / "work" / "app"
    (top / ".git").mkdir(parents=True)
    (top / "src").mkdir()
    (top / "src" / "Page.tsx").write_text("<Card/>\n")
    (top / "src" / "Other.tsx").write_text("<Row/>\n")
    (top / "src" / "words.ts").write_text("export const a = 1\n")
    (top / ".kith" / "design").mkdir(parents=True)
    (top / ".kith" / "design" / "conventions.md").write_text("HOUSE: 16 inside every card\n")
    return top


def _read(db, *paths) -> str:
    return str(computer.read_file(db, {"paths": [str(one) for one in paths]}))


def _turn(chat: str = "conv1"):
    return session_context.a_turn(), session_context.working_in(chat)


class TestWhatBringsIt:
    def test_a_read_of_a_screen_brings_the_guide_and_then_the_house_rules(self, db, app):
        """The project's own come last, because they win."""
        turn, chat = _turn()
        with turn, chat:
            out = _read(db, app / "src" / "Page.tsx")

        assert out.index("<Card/>") < out.index("GUIDE:") < out.index("HOUSE:")
        assert "SECRET FRONTMATTER" not in out

    def test_a_write_brings_it(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            out = computer.write_file(db, {"path": str(app / "src" / "New.tsx"), "content": "<p/>\n"})

        assert "GUIDE:" in str(out) and "HOUSE:" in str(out)

    def test_an_edit_brings_it(self, db, app):
        edit = {"path": str(app / "src" / "Page.tsx"), "old": "<Card/>", "new": "<Card pad/>"}
        turn, chat = _turn()
        with turn, chat:
            out = computer.edit_files(db, {"edits": [edit]})

        assert "GUIDE:" in str(out) and "HOUSE:" in str(out)

    def test_lines_named_in_the_path_are_still_that_file(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" in _read(db, f"{app / 'src' / 'Page.tsx'}:1-1")

    def test_a_file_that_draws_nothing_brings_nothing(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" not in _read(db, app / "src" / "words.ts")

    def test_a_project_kept_in_a_folder_called_build_has_screens_too(self, db, app):
        """What is above the project says nothing about the files in it."""
        there = app.parent / "build" / "site"
        (there / ".git").mkdir(parents=True)
        (there / "Home.vue").write_text("<b/>\n")
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" in _read(db, there / "Home.vue")

    def test_an_artboard_does_not(self, db, app):
        """A drawing has the mock-up skill, which sends him to this text before the plan."""
        board = app / "canvases" / "sign-in" / "sign-in.dc.html"
        board.parent.mkdir(parents=True)
        board.write_text("<x-dc></x-dc>\n")
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" not in _read(db, board)

    def test_a_call_that_failed_brings_nothing_and_the_next_one_does(self, db, app):
        wrong = {"path": str(app / "src" / "Page.tsx"), "old": "not in there", "new": "x"}
        turn, chat = _turn()
        with turn, chat:
            failed = run_tool("edit_files", {"edits": [wrong]}, db)
            out = _read(db, app / "src" / "Page.tsx")

        assert not failed["ok"] and "GUIDE:" not in str(failed)
        assert "GUIDE:" in out

    def test_a_folders_rules_still_come_with_it(self, db, app):
        """Both hang on the same result, and one must not replace the other."""
        (app / "AGENTS.md").write_text("AGENTS RULES\n")
        turn, chat = _turn()
        with turn, chat:
            out = str(computer.write_file(db, {"path": str(app / "src" / "New.tsx"), "content": "<p/>\n"}))

        assert "AGENTS RULES" in out and "GUIDE:" in out


class TestOnce:
    def test_a_second_screen_brings_nothing_again(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            _read(db, app / "src" / "Page.tsx")
            out = _read(db, app / "src" / "Other.tsx")
        assert "GUIDE:" not in out and "HOUSE:" not in out

        turn, chat = _turn()
        with turn, chat:
            out = _read(db, app / "src" / "Page.tsx")
        assert "GUIDE:" not in out and "HOUSE:" not in out, "nor in the next turn"

    def test_house_rules_that_changed_come_back_alone(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            _read(db, app / "src" / "Page.tsx")
        rules = app / ".kith" / "design" / "conventions.md"
        rules.write_text("HOUSE: 24 inside every card\n")
        os.utime(rules, ns=(rules.stat().st_atime_ns, rules.stat().st_mtime_ns + 10**9))
        turn, chat = _turn()
        with turn, chat:
            out = _read(db, app / "src" / "Other.tsx")

        assert "HOUSE: 24" in out and "GUIDE:" not in out

    def test_another_project_brings_its_own_house_rules_and_not_the_guide(self, db, app):
        second = app.parent / "second"
        (second / ".git").mkdir(parents=True)
        (second / "design").mkdir()
        (second / "design" / "conventions.md").write_text("SECOND HOUSE\n")
        (second / "Home.vue").write_text("<b/>\n")
        turn, chat = _turn()
        with turn, chat:
            _read(db, app / "src" / "Page.tsx")
            out = _read(db, second / "Home.vue")

        assert "SECOND HOUSE" in out and "GUIDE:" not in out

    def test_an_agent_is_shown_it_whatever_its_handler_has_read(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            _read(db, app / "src" / "Page.tsx")
        turn, chat = _turn("agent1")
        with turn, chat:
            assert "GUIDE:" in _read(db, app / "src" / "Page.tsx")

    def test_the_skill_opened_by_hand_this_turn_is_not_sent_twice(self, db, app):
        turn, chat = _turn()
        with turn, chat:
            session_context.turn_notes()["skills_read"] = {design_guide.SKILL}
            out = _read(db, app / "src" / "Page.tsx")
            assert "GUIDE:" not in out and "HOUSE:" in out
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" not in _read(db, app / "src" / "Other.tsx"), "he has it from that call"

    def test_house_rules_being_read_are_not_attached_to_themselves(self, db, app):
        rules = app / ".kith" / "design" / "conventions.md"
        turn, chat = _turn()
        with turn, chat:
            assert _read(db, app / "src" / "Page.tsx", rules).count("HOUSE:") == 1

    def test_the_manifest_lists_what_was_attached(self, db, app, guide):
        turn, chat = _turn()
        with turn, chat:
            _read(db, app / "src" / "Page.tsx")
        opened = [row["path"] for row in touched.seen(db, "conv1")]
        assert str(guide) in opened and str(app / ".kith" / "design" / "conventions.md") in opened


class TestWhenItCannot:
    def test_a_project_with_no_house_rules_gets_the_guide_alone(self, db, app):
        (app / ".kith" / "design" / "conventions.md").unlink()
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" in _read(db, app / "src" / "Page.tsx")

    def test_a_skill_somebody_deleted_stays_deleted(self, db, app, guide):
        guide.unlink()
        turn, chat = _turn()
        with turn, chat:
            out = _read(db, app / "src" / "Page.tsx")
        assert "GUIDE:" not in out and "HOUSE:" in out

    def test_a_skill_whose_heading_somebody_broke_still_arrives(self, db, app, guide):
        guide.write_text(f"no frontmatter any more\n\n{GUIDE}")
        turn, chat = _turn()
        with turn, chat:
            assert "GUIDE:" in _read(db, app / "src" / "Page.tsx")

    def test_a_fault_in_it_never_costs_the_read(self, db, app, monkeypatch):
        def broken(*_):
            raise RuntimeError("a bug in the guide")

        monkeypatch.setattr(design_guide, "_attach", broken)
        turn, chat = _turn()
        with turn, chat:
            assert "<Card/>" in _read(db, app / "src" / "Page.tsx")

    def test_long_house_rules_are_cut_at_a_line_and_say_where_the_rest_is(self, db, app, monkeypatch):
        monkeypatch.setattr(instructions, "FILE_CHARS", 200)
        rules = app / ".kith" / "design" / "conventions.md"
        rules.write_text("".join(f"rule {n}\n" for n in range(500)))
        turn, chat = _turn()
        with turn, chat:
            out = _read(db, app / "src" / "Page.tsx")
        assert "rule 0" in out and "rule 499" not in out
        assert f"read `{rules}` for the rest" in out

    def test_what_does_not_fit_beside_a_folders_rules_is_named_and_comes_next_time(
        self, db, app, monkeypatch
    ):
        """One cap for one result, whatever put text on it."""
        (app / "AGENTS.md").write_text("AGENTS RULES " * 10 + "\n")
        monkeypatch.setattr(instructions, "RESULT_CHARS", 150)
        turn, chat = _turn()
        with turn, chat:
            first = _read(db, app / "src" / "Page.tsx")
            second = _read(db, app / "src" / "Other.tsx")
        assert "AGENTS RULES" in first and "GUIDE:" not in first
        assert "not shown for room" in first
        assert "GUIDE:" in second
