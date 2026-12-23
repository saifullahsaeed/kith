"""Every way the browser shows him a page is written down, with the files that page was drawn by.

Whether a screen was looked at is asked of the record (`services/screens`), so a look that is left
out of it is an accusation: "nobody opened this" to someone who has just done so. And a picture that
never reached him — a check that passed, a model that cannot see — must not be in it, or the record
says a screen was seen that nobody saw.
"""

from __future__ import annotations

import base64
import uuid
from pathlib import Path

import pytest

import kith.config
from kith.infra import renderer, workspace
from kith.kernel import session_context
from kith.services import evidence, screens
from kith.tools import browser as tool

PNG = base64.b64encode(b"\x89PNG a picture").decode()
APP = "http://localhost:5173"
PAGE = "export const Page = () => <main>Hello</main>;\n"


class Shell:
    """The desktop app with one tab: what each page is drawn by, as the shell reports it on a look."""

    def __init__(self) -> None:
        self.url = f"{APP}/logs"
        self.drawn: dict[str, list[str]] = {}
        self.picture: dict = {"png": PNG, "width": 1280, "height": 800}
        self.sent: list[dict] = []

    def __call__(self, act: str, owner: str = "", args: dict | None = None) -> dict:
        args = args or {}
        out: dict = {"url": self.url, "title": "App"}
        if act == "open":
            self.url = args["url"]
            return {**out, "url": self.url}
        if act != "look":
            return out
        self.sent.append(args)
        drawn = {"drawn_by": self.drawn.get(self.url, [])}
        if args.get("ref"):
            return {**out, **self.picture, **drawn, "selector": "button"}
        sizes = args.get("sizes") or [""]
        return {**out, "pictures": [{**self.picture, **drawn, **({"size": s} if s else {})} for s in sizes]}


@pytest.fixture
def sees(monkeypatch, tmp_path: Path) -> dict:
    can = {"images": True}
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: can)
    monkeypatch.setattr(tool, "_shots", lambda: tmp_path / "shots")
    return can


@pytest.fixture
def shell(monkeypatch, db: Path, sees) -> Shell:
    made = Shell()
    monkeypatch.setattr(renderer, "browse", made)
    tool._last_passed.clear()
    return made


@pytest.fixture
def chat():
    name = f"test-{uuid.uuid4().hex[:10]}"
    with session_context.working_in(name), session_context.a_turn():
        yield name


@pytest.fixture
def pages(chat, shell) -> dict[str, Path]:
    """Two pages of an app, both just changed, each drawn at an address of its own."""
    folder = Path(workspace.base_dir()) / f"app-{uuid.uuid4().hex[:6]}" / "src"
    folder.mkdir(parents=True)
    made = {name: folder / f"{name}.tsx" for name in ("Logs", "Users")}
    for name, file in made.items():
        file.write_text(PAGE)
        shell.drawn[f"{APP}/{name.lower()}"] = [str(file)]
    evidence.note(chat, "edit", {"paths": [str(one) for one in made.values()], "lines": 2})
    return made


def ask(act: str, **args) -> dict:
    return tool.browser(Path(), {"act": act, **args})


def left(chat: str) -> list[str]:
    return [Path(one).stem for one in screens.unseen(chat)]


class TestALook:
    def test_it_is_kept_with_the_page_the_picture_and_what_drew_it(self, chat, shell, pages):
        answer = ask("look")
        look = evidence.last(chat, "look")
        assert look is not None
        assert look["url"] == f"{APP}/logs" and look["files"] == [str(pages["Logs"])]
        assert look["pictures"] == [answer["shot"]] and Path(answer["shot"]).exists()
        assert left(chat) == ["Users"]
        assert "drawn_by" not in answer, "for the record: he has the element list for this"

    def test_a_page_that_could_not_name_all_of_itself_is_asked_about(self, chat, shell, pages):
        """The shell says so on the picture, whichever way the picture was taken."""
        shell.picture["unnamed"] = True
        script = 'open("http://localhost:5173/logs")\nlook()'
        for args in ({"act": "look"}, {"act": "look", "ref": "e4"}, {"act": "script", "script": script}):
            with session_context.a_turn():
                answer = ask(**args)
            assert "Users.tsx" in str(answer) and "`files`" in str(answer), args
            assert "unnamed" not in str(answer), "for the record, like the files"

    def test_several_sizes_are_one_look_at_one_page(self, chat, shell, pages):
        ask("look", sizes=["phone", "desktop"])
        looks = evidence.all_of(chat, "look")
        assert [one["sizes"] for one in looks] == [["phone", "desktop"]]
        assert len(looks[0]["pictures"]) == 2 and left(chat) == ["Users"]

    def test_a_picture_of_one_thing_on_the_page(self, chat, shell, pages):
        ask("look", ref="e4")
        assert left(chat) == ["Users"]

    def test_several_moments_in_one_picture(self, chat, shell, pages):
        ask("look", count=6, hold=3000)
        assert left(chat) == ["Users"]

    def test_nothing_has_changed_since_your_last_look_is_a_look(self, chat, shell, pages):
        """No picture is sent, because he has it: an edit that moved no dot would otherwise leave
        the screen unseen however often he looked."""
        shell.picture = {"png": "", "width": 1280, "height": 800, "same": "nothing has changed"}
        ask("look")
        assert left(chat) == ["Users"]
        ask("script", script=f'open("{APP}/users")\nlook()')
        assert left(chat) == []

    def test_opening_a_page_and_reading_it_is_not_looking_at_it(self, chat, shell, pages):
        ask("open", url=f"{APP}/logs")
        ask("read")
        assert evidence.all_of(chat, "look") == []

    def test_a_picture_that_did_not_reach_him_is_not_a_look(self, chat, shell, pages, sees):
        shell.picture["png"] = base64.b64encode(b"x" * (tool.MAX_PICTURE_BYTES + 1)).decode()
        assert "too large" in ask("look")["note"]
        shell.picture["png"] = PNG
        sees["images"] = False
        ask("look")
        ask("look", sizes=["phone", "desktop"])
        assert evidence.all_of(chat, "look") == []

    def test_a_page_opened_from_its_file_is_a_look_at_that_file(self, chat, shell, monkeypatch):
        site = Path(workspace.base_dir()) / f"site-{uuid.uuid4().hex[:6]}"
        site.mkdir()
        (site / "index.html").write_text("<p>Hello")
        evidence.note(chat, "edit", {"paths": [str(site / "index.html")], "lines": 1})
        opened = ask("open", url=str(site / "index.html"))
        assert "error" not in opened
        ask("look")
        look = evidence.last(chat, "look")
        assert look is not None and look["url"].startswith("file://") and left(chat) == []


class TestAPageThatNamesNothing:
    """A production build has no sources in it, so he is the only one who can say what it shows."""

    def test_he_says_which_changed_screens_it_shows(self, chat, shell, pages):
        shell.drawn.clear()
        first = ask("look")
        assert "`files`" in first["note"] and left(chat) == ["Logs", "Users"]
        assert "note" not in ask("look"), "once a turn is enough"
        answer = ask("look", files=["src/Logs.tsx", "src/Orders.tsx"])
        assert "src/Orders.tsx" in answer["note"] and "src/Logs.tsx" not in answer["note"]
        assert left(chat) == ["Users"]
        assert all("files" not in one for one in shell.sent), "it is nothing the page can use"

    def test_and_in_a_script(self, chat, shell, pages):
        shell.drawn.clear()
        ask(
            "script", script=f'look(files=["src/Logs.tsx"])\nopen("{APP}/users")\nlook(files="src/Users.tsx")'
        )
        assert left(chat) == []


class TestAScript:
    def test_each_page_it_looked_at_is_a_look_of_its_own(self, chat, shell, pages):
        ask("script", script=f'look()\nlook(sizes=["phone"])\nopen("{APP}/users")\nlook()')
        looks = evidence.all_of(chat, "look")
        assert [(one["url"], len(one["pictures"])) for one in looks] == [
            (f"{APP}/logs", 2),
            (f"{APP}/users", 1),
        ]
        assert left(chat) == []

    def test_a_saved_check_that_passed_showed_him_nothing(self, chat, shell, pages):
        ask("script", name="logs", script=f'open("{APP}/logs")\nlook()')
        ask("script", name="users", script=f'open("{APP}/users")')
        before = len(evidence.all_of(chat, "look"))
        assert before == 1, "kept for the first time, with its picture"
        ask("script", name="logs")
        ask("script", all=True)
        assert len(evidence.all_of(chat, "look")) == before

    def test_a_saved_check_that_failed_showed_him_where(self, chat, shell, pages, monkeypatch):
        ask("script", name="users", script=f'open("{APP}/users")\nexpect("Users")')
        assert left(chat) == ["Logs"]

    def test_a_page_held_to_a_kept_picture(self, chat, shell, pages):
        """Kept, he is shown it. The same as it was kept, he is told so and shown nothing."""
        shell.picture = {"png": "", "width": 1280, "height": 800, "baseline": "same", "same": "the same"}
        ask("look", name="logs")
        assert left(chat) == ["Logs", "Users"]
        shell.picture = {"png": PNG, "width": 1280, "height": 800, "baseline": "kept", "key": "1280x800@1"}
        ask("look", name="logs")
        assert left(chat) == ["Users"]


class TestPlaywrightOfHisOwn:
    """Of 15 agents that ran their own browser in December 2026, `playwright` is where they are sent."""

    @pytest.fixture
    def ran(self, monkeypatch, shell):
        def run(command: str, timeout: int = 0):
            import json
            import shlex

            job = json.loads(Path(shlex.split(command)[2]).read_text())
            Path(job["answer"]).write_text(json.dumps({"url": self.at, "shot": PNG}))

        self.at = f"{APP}/logs"
        monkeypatch.setattr(workspace, "run_command", run)

    def test_its_picture_is_a_look(self, chat, shell, pages, ran):
        ask("playwright", code="1", files=["src/Logs.tsx"])
        assert left(chat) == ["Users"]
        ask("playwright", code="1")
        assert left(chat) == [], "said of no screen in particular, so of all of them"

    def test_but_not_one_of_a_website(self, chat, shell, pages, ran):
        self.at = "https://example.com/"
        ask("playwright", code="1")
        assert left(chat) == ["Logs", "Users"]
