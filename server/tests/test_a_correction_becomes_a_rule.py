"""What the person corrected about how a screen looks is written down, or he says why not.

2026-12-22: the person opened a page that had just gone live, picked a card in the browser and said
its content had no padding. The card was fixed. The rule behind it, that this card draws no padding
of its own, was written nowhere, so the next screen built on it would have shipped the same way.

So a correction is kept in the record, and a turn that changed screens after one and wrote no rule
is asked for the line, once. The hard half is telling a correction from a message that only mentions
design: a check that fires on "make sure nothing overlaps" is one that gets argued with.
"""

from __future__ import annotations

import uuid

import pytest

from kith.api.routes import chat as route
from kith.infra import workspace
from kith.kernel import session_context
from kith.services import agents, canvas_view, conversations, corrections, evidence, finishing, steering
from kith.tools import run_tool

PICK = "[from the browser] `main > div.card` · 480×220 on <http://localhost:5173/settings> — `Model`"
DRAWN = "[from the canvas] `button.cta` · 120×32 in `a.html` — `Continue`"
VIEW = {"canvas": "Sign-in flow", "visible": ["a.html"]}


@pytest.fixture
def chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


def _say(chat: str, text: str, extra: dict | None = None) -> None:
    conversations.record(evidence.AGENT_DB_PATH, chat, "user", text, extra=extra)


def _heard(chat: str) -> list[str]:
    return [one["words"] for one in evidence.all_of(chat, "correction") if "kept" not in one]


def _edited(chat: str, *paths: str) -> None:
    evidence.note(chat, "edit", {"paths": list(paths), "lines": 3})


class TestWhatIsACorrection:
    @pytest.mark.parametrize(
        "text",
        [
            "no padding on the cards",
            "There's no padding inside this card, the labels touch the border",
            "the settings page is crammed",
            "the whole thing is so cramed",
            "Everything is misaligned.",
            "the two columns are not alligned",
            "The text is too small on a phone",
            "the buttons are inconsistent with the other pages",
            "this page looks bad",
            "why is the header so cramped?",
            "can you fix the misaligned icons?",
            "I don't like how the table looks",
            "Good, but the font is too small",
            "the title gets cut off on the detail page",
            "It works now. The spacing between the sections is off though",
            "the form needs more padding",
            "there is no space between the buttons",
            "the icons are not centered",
            "the layout is broken on mobile",
            "the design is bad, honestly",
            "fix the spacing in the sidebar",
            "when I resize the window the title is cut off",
            "the dropdown is too narrow",
        ],
    )
    def test_plain_words_that_say_the_look_is_wrong(self, db, chat, text):
        _say(chat, text)
        assert _heard(chat), "not heard"

    @pytest.mark.parametrize(
        "text",
        [
            "Design a settings page with good padding and consistent spacing",
            "Make sure nothing overlaps and the text is not too small",
            "avoid a cluttered layout",
            "What padding do the cards use?",
            "Is the header misaligned?",
            "The new page looks great, the spacing is much better",
            "It no longer looks cramped, thanks",
            "The timeout is too small and the retries are inconsistent",
            "The numbers in the export look wrong",
            "write a test for the padding helper",
            "the page takes too long to load",
            "if the title is too wide, wrap it",
            "there should be no overlapping text",
            "the api returns inconsistent field names",
            "the table is too big for one query",
            "the spacing helper is wrong in tests",
            "the design doc is inconsistent with the code",
            "the totals don't line up with the bank",
            "The design tokens live in theme.css, move them to one file",
            "this looks bad",  # nothing on screen to be about: he has changed no screen here
            "> The cards look crammed\n\nwhat did you mean by this?",
            "```css\n/* no padding */\n```\nwhat does this rule do?",
            "read `no padding` in the notes and tell me who wrote it",
        ],
    )
    def test_a_message_that_only_mentions_design_is_not_one(self, db, chat, text):
        _say(chat, text)
        assert _heard(chat) == []

    def test_a_long_paste_is_not_read_for_complaints(self, db, chat):
        """A design document says "too small" on every page and corrects nothing."""
        _say(chat, "Read this first.\n" + "The label is too small in the old design. " * 200)
        assert _heard(chat) == []

    def test_this_means_the_screen_when_a_screen_is_what_he_changed_last(self, db, chat):
        _edited(chat, "/p/src/Page.tsx")
        _say(chat, "it looks bad")
        assert _heard(chat) == ["it looks bad"]

    def test_and_not_when_he_changed_something_else_since(self, db, chat):
        _edited(chat, "/p/src/Page.tsx")
        _edited(chat, "/p/server/totals.py")
        _say(chat, "it looks wrong")
        assert _heard(chat) == []


class TestAPickedElement:
    @pytest.mark.parametrize("pick", [PICK, DRAWN])
    @pytest.mark.parametrize("words", ["make this bigger", "too small", "this needs less space around it"])
    def test_a_pick_with_a_complaint_or_a_change_is_one(self, db, chat, pick, words):
        """The caption goes in the box first, and what they type follows it on the same line."""
        _say(chat, f"{pick} {words}")
        assert _heard(chat) == [words]

    @pytest.mark.parametrize("pick", [PICK, DRAWN])
    @pytest.mark.parametrize("words", ["what does this do?", "make this open the billing page", ""])
    def test_a_pick_with_neither_is_not(self, db, chat, pick, words):
        _say(chat, f"{pick} {words}")
        assert _heard(chat) == []

    def test_the_words_on_the_element_are_not_the_persons(self, db, chat):
        _say(
            chat, "[from the browser] `#a` · 80×20 on <http://x.test/> — `The text is too small` who owns it"
        )
        assert _heard(chat) == []

    def test_a_label_with_a_backtick_in_it_does_not_leak(self, db, chat):
        _say(chat, "[from the browser] ``a[href='`']`` · 80×20 — `` `no padding` `` where is this?")
        assert _heard(chat) == []

    def test_an_element_picked_on_the_canvas_arrives_beside_the_words(self, db, chat):
        """The `[On the canvas …]` line is made from the view the message carried, not typed."""
        picked = {**VIEW, "picked": {"file": "a.html", "selector": "button.cta"}}
        _say(chat, "make this bigger", {"canvas": canvas_view.parse(picked)})
        assert _heard(chat) == ["make this bigger"]

    def test_the_canvas_being_open_is_not_a_complaint(self, db, chat):
        for words in ("what is the plan for this one", "the timeout is too small"):
            _say(chat, words, {"canvas": canvas_view.parse(VIEW)})
        assert _heard(chat) == []

    def test_but_it_means_the_drawing_while_the_canvas_is_in_front(self, db, chat):
        _say(chat, "it looks bad", {"canvas": canvas_view.parse(VIEW)})
        assert _heard(chat) == ["it looks bad"]

    def test_a_sticky_that_complains_is_heard(self, db, chat):
        view = canvas_view.parse({**VIEW, "notes": ["too tight", "ask legal about this"]})
        _say(chat, "see my notes", {"canvas": view})
        assert _heard(chat) == ["too tight"]


class TestWhoSaidIt:
    COMPLAINT = "the settings page is crammed"

    def test_a_message_sent_while_a_turn_runs_is_heard_when_it_is_delivered(self, db, chat):
        steering.steer(chat, self.COMPLAINT)
        assert _heard(chat) == [], "it can still be taken back"
        route._deliver_steer(chat)
        assert _heard(chat) == [self.COMPLAINT]

    def test_what_the_person_writes_to_an_agent_is_theirs(self, db, chat):
        words = f"[From your person]\n\n{self.COMPLAINT}"
        _say(chat, words, {"from": dict(agents.PERSON_FROM)})
        assert _heard(chat) == [self.COMPLAINT]

    def test_mail_from_a_handler_is_not(self, db, chat):
        """It is recorded as `user`, because the handler is that agent's person."""
        sender = {"id": "c1", "name": "conductor", "kind": "message"}
        _say(chat, f"[From conductor]\n\n{self.COMPLAINT}", {"from": sender})
        assert _heard(chat) == []

    @pytest.mark.parametrize("role", ["system", "assistant"])
    def test_nor_is_the_harness_or_kith(self, db, chat, role):
        conversations.record(evidence.AGENT_DB_PATH, chat, role, self.COMPLAINT)
        assert _heard(chat) == []

    def test_a_fault_in_it_never_costs_the_message(self, db, chat, monkeypatch):
        def broken(*_):
            raise RuntimeError("a bug in the check")

        monkeypatch.setattr(corrections, "complaint", broken)
        _say(chat, self.COMPLAINT)
        assert conversations.messages(chat)[-1]["content"] == self.COMPLAINT


class TestAskingForTheRule:
    def test_screens_changed_after_it_and_no_rule_is_asked_about(self, db, chat):
        _say(chat, "There is no padding inside this card")
        _edited(chat, "/p/src/Page.tsx")

        one = corrections.hold(chat)

        assert one is not None and one.key == "corrections"
        assert "There is no padding inside this card" in one.said
        assert "conventions" in one.said
        assert "test" in one.said and "this screen only" in one.said
        assert not one.blocks and not one.report

    def test_nothing_is_asked_before_the_screen_is_changed(self, db, chat):
        _edited(chat, "/p/src/Page.tsx")
        _say(chat, "There is no padding inside this card")
        assert corrections.hold(chat) is None
        _edited(chat, "/p/server/models.py")
        assert corrections.hold(chat) is None

    def test_rounds_on_a_drawing_are_asked_about_once_when_the_screen_is_built(self, db, chat):
        """Correcting a drawing is what a canvas is for. Asked after every round, it would be a nag
        he learns to talk past; asked at the build, it is the list of what they settled."""
        for round_ in ("make this bigger", "too tight", "make this darker", "no padding"):
            _say(chat, f"{DRAWN} {round_}")
            _edited(chat, "/w/canvases/sign-in/a.dc.html")
            assert corrections.hold(chat) is None, f"asked after {round_!r}"

        _edited(chat, "/p/src/SignIn.tsx")

        one = corrections.hold(chat)
        assert one is not None
        assert "make this darker" in one.said and "and 1 more" in one.said

    @pytest.mark.parametrize("above", ["testing", "tests", "build", "rules"])
    def test_the_folder_a_project_is_kept_in_says_nothing_about_its_files(
        self, db, chat, tmp_path, monkeypatch, above
    ):
        """Paths in the record are absolute. Under `testing/`, every screen read as a test, so the
        fix itself was taken for the rule and the question was never asked."""
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path / "work"))
        app = tmp_path / above / "app"
        (app / ".git").mkdir(parents=True)
        (app / "src").mkdir()
        _say(chat, "There is no padding inside this card")
        _edited(chat, str(app / "src" / "notes.md"), str(app / "src" / "Page.tsx"))
        assert corrections.hold(chat) is not None
        _edited(chat, str(app / "src" / "Page.test.tsx"))
        assert corrections.hold(chat) is None

    def test_a_long_complaint_is_shortened(self, db, chat):
        _say(chat, "the cards are crammed " + "and the labels run into each other " * 20)
        _edited(chat, "/p/src/Page.tsx")
        one = corrections.hold(chat)
        assert one is not None and len(one.said) < 900 and "…" in one.said

    @pytest.mark.parametrize(
        "path",
        [
            "/p/.kith/design/conventions.md",
            "/p/AGENTS.md",
            "/p/admin/CLAUDE.md",
            "/p/.cursor/rules/ui.mdc",
            "/p/docs/ui-rules.md",
            "/p/src/__tests__/Card.tsx",
            "/p/src/Card.test.tsx",
        ],
    )
    def test_a_rule_or_a_test_settles_it(self, db, chat, path):
        _say(chat, "There is no padding inside this card")
        _edited(chat, "/p/src/Page.tsx")
        _edited(chat, path)

        assert corrections.hold(chat) is None
        assert evidence.all_of(chat, "correction")[-1]["kept"] == path

    def test_a_rule_written_before_it_does_not(self, db, chat):
        _edited(chat, "/p/AGENTS.md")
        _say(chat, "There is no padding inside this card")
        _edited(chat, "/p/src/Page.tsx")
        assert corrections.hold(chat) is not None

    def test_the_call_it_asks_for_works_where_nothing_is_written_yet(self, db, chat, tmp_path, monkeypatch):
        """A `design` update is refused in a project with no design system, which is most real apps:
        it wants a colour first. So the call is the file itself, where the next screen finds it."""
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        rules = tmp_path / "app" / ".kith" / "design" / "conventions.md"
        with session_context.a_turn(), session_context.working_in(chat):
            _say(chat, "There is no padding inside this card")
            assert run_tool("write_file", {"path": "app/src/Page.tsx", "content": "<p/>\n"}, db)["ok"]
            one = corrections.hold(chat)
            assert one is not None and f'write_file(path="{rules}"' in one.said

            line = "- a card draws no padding of its own: fill it through its body\n"
            assert run_tool("write_file", {"path": str(rules), "content": line}, db)["ok"]

            assert corrections.hold(chat) is None
        with session_context.a_turn(), session_context.working_in(f"{chat}-next"):
            read = run_tool("read_file", {"paths": ["app/src/Page.tsx"]}, db)
        assert line.strip() in read["result"], "and it comes with the next screen anyone opens"

    def test_it_adds_to_what_is_written_and_never_over_it(self, db, chat, tmp_path, monkeypatch):
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        rules = tmp_path / "app" / ".kith" / "design" / "conventions.md"
        rules.parent.mkdir(parents=True)
        rules.write_text("- one primary button\n")
        with session_context.a_turn(), session_context.working_in(chat):
            _say(chat, "There is no padding inside this card")
            assert run_tool("write_file", {"path": "app/src/Page.tsx", "content": "<p/>\n"}, db)["ok"]
            one = corrections.hold(chat)
        assert one is not None
        assert f'edit_files(edits=[{{"path": "{rules}"' in one.said
        assert "write_file" not in one.said

    def test_the_rules_of_the_whole_workspace_are_not_this_projects(self, db, chat, tmp_path, monkeypatch):
        """The workspace is a repository too, so walking up from a screen reaches its conventions,
        which every product there reads."""
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        (tmp_path / ".git").mkdir()
        (tmp_path / ".kith" / "design").mkdir(parents=True)
        (tmp_path / ".kith" / "design" / "conventions.md").write_text("- for everything\n")
        with session_context.a_turn(), session_context.working_in(chat):
            _say(chat, "There is no padding inside this card")
            assert run_tool("write_file", {"path": "app/src/Page.tsx", "content": "<p/>\n"}, db)["ok"]
            one = corrections.hold(chat)
        assert one is not None
        assert f'write_file(path="{tmp_path / "app" / ".kith" / "design" / "conventions.md"}"' in one.said

    def test_a_design_update_settles_it_too(self, db, chat, tmp_path, monkeypatch):
        """Through the real tool. `design` writes the file itself, so nothing about it looked like
        an edit in the record, and he would have been asked for the line he had just written."""
        monkeypatch.setattr(workspace.paths.settings, "WORKSPACE_DIR", str(tmp_path))
        with session_context.a_turn(), session_context.working_in(chat):
            _say(chat, "There is no padding inside this card")
            assert run_tool("write_file", {"path": "app/Page.tsx", "content": "<p/>\n"}, db)["ok"]
            assert corrections.hold(chat) is not None
            colours = {"action": "update", "name": "App", "colors": {"ink": "#111111"}}
            assert run_tool("design", colours, db)["ok"]
            assert corrections.hold(chat) is not None, "a colour is not the rule"

            rule = {"action": "update", "conventions": "- a card pads its own content\n"}
            assert run_tool("design", rule, db)["ok"]

            assert corrections.hold(chat) is None
        kept = evidence.all_of(chat, "correction")[-1]["kept"]
        assert kept == str(tmp_path / ".kith" / "design" / "conventions.md")

    def test_it_is_said_once_and_a_new_correction_is_its_own_question(self, db, chat):
        with session_context.a_turn():
            _say(chat, "There is no padding inside this card")
            _edited(chat, "/p/src/Page.tsx")
            assert "no padding inside" in finishing.before_ending(chat)
            _edited(chat, "/p/src/Page.tsx")
            assert finishing.before_ending(chat) == "", "more edits are not a new fact"
        with session_context.a_turn():
            _say(chat, "The header is misaligned")
            _edited(chat, "/p/src/Header.tsx")
            said = finishing.before_ending(chat)
            assert "header is misaligned" in said
            assert "no padding inside" not in said, "that one has been answered"

    def test_two_corrections_in_one_turn_are_one_question(self, db, chat):
        _say(chat, "There is no padding inside this card")
        _say(chat, "The header is misaligned")
        _edited(chat, "/p/src/Page.tsx")
        one = corrections.hold(chat)
        assert one is not None
        assert "no padding inside" in one.said and "header is misaligned" in one.said

    def test_a_kept_one_is_not_read_as_a_new_correction(self, db, chat):
        _say(chat, "There is no padding inside this card")
        _edited(chat, "/p/src/Page.tsx")
        _edited(chat, "/p/AGENTS.md")
        assert corrections.hold(chat) is None
        _edited(chat, "/p/src/Page.tsx")
        assert corrections.hold(chat) is None
        assert len(evidence.all_of(chat, "correction")) == 2, "what they said, and that it was kept"
