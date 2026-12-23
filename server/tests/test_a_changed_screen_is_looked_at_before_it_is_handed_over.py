"""A screen that was changed and never opened is said so, by name, before the work is called done.

2026-12-22: three agents edited a product's screen files 41 times and opened none of them. The
page that went live was cramped, and the person saw it two minutes later. Nothing between the
edit and the person had asked the one question the record could answer: has a picture of this
file reached him since he last changed it?

These pin which files are asked about, what counts as having looked, that a thing already said is
not said again, and that it stays quiet where it cannot be sure.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

import kith.config
from kith.services import evidence, screens

PAGE = "export function Logs() {\n  return <main>Logs</main>;\n}\n"


@pytest.fixture
def chat() -> str:
    return f"test-{uuid.uuid4().hex[:10]}"


@pytest.fixture(autouse=True)
def sees(monkeypatch) -> dict:
    """What the model can be given. These are about a model that can see, but for the one that is not."""
    can = {"images": True}
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: can)
    return can


@pytest.fixture
def app(tmp_path: Path) -> Path:
    """An app in a repository: two pages, a stylesheet, and files that draw nothing."""
    here = tmp_path / "product" / "admin"
    (here / "src" / "pages").mkdir(parents=True)
    (tmp_path / "product" / ".git").mkdir()
    (here / "package.json").write_text('{"name": "admin"}')
    (here / "index.html").write_text("<div id=root></div>")
    (here / "src" / "pages" / "Logs.tsx").write_text(PAGE)
    (here / "src" / "pages" / "Users.tsx").write_text(PAGE)
    (here / "src" / "theme.css").write_text("main { padding: 8px }")
    (here / "src" / "useLogs.tsx").write_text("export const useLogs = <T,>(one: T) => one;\n")
    return here


def edited(chat: str, *paths: Path, **more) -> None:
    evidence.note(chat, "edit", {"paths": [str(one) for one in paths], "lines": 1, **more})


def looked(chat: str, *paths: Path | str, url: str = "http://localhost:5173/", **more) -> str:
    drawn = [str(one) for one in paths]
    return screens.looked(chat, url, pictures=["/shots/1.png"], drawn_by=drawn, **more)


def names(paths: list[str]) -> list[str]:
    return sorted(Path(one).name for one in paths)


class TestWhichScreensWereNeverSeen:
    def test_a_changed_screen_is_unseen_until_a_picture_of_it_reaches_him(self, db, chat, app):
        logs = app / "src/pages/Logs.tsx"
        edited(chat, logs)
        assert screens.unseen(chat) == [str(logs)]
        looked(chat, logs)
        assert screens.unseen(chat) == []

    def test_a_look_at_one_page_is_not_a_look_at_another(self, db, chat, app):
        edited(chat, app / "src/pages/Logs.tsx", app / "src/pages/Users.tsx")
        looked(chat, app / "src/pages/Logs.tsx")
        assert names(screens.unseen(chat)) == ["Users.tsx"]

    def test_an_edit_after_the_look_makes_it_unseen_again(self, db, chat, app):
        logs = app / "src/pages/Logs.tsx"
        edited(chat, logs)
        looked(chat, logs)
        edited(chat, logs)
        assert screens.unseen(chat) == [str(logs)]

    def test_an_app_opened_once_at_the_end_is_enough_for_the_page_it_shows(self, db, chat, app):
        """Twenty edits and one look at the result is a person's way of working too."""
        logs = app / "src/pages/Logs.tsx"
        for _ in range(20):
            edited(chat, logs)
        looked(chat, logs)
        assert screens.unseen(chat) == []

    def test_a_file_that_draws_nothing_is_not_asked_about(self, db, chat, app):
        """`useLogs.tsx` is a hook with a type parameter: no page will ever name it, so asking to
        see it is a question with no answer."""
        edited(chat, app / "src/useLogs.tsx", app / "package.json")
        assert screens.unseen(chat) == []

    def test_a_deleted_file_is_not_asked_about(self, db, chat, app):
        logs = app / "src/pages/Logs.tsx"
        edited(chat, logs)
        logs.unlink()
        edited(chat, logs)
        assert screens.unseen(chat) == []

    def test_a_page_written_to_try_something_is_not_a_screen(self, db, chat, app):
        scratch = app / ".kith" / "scratch" / "try.html"
        scratch.parent.mkdir(parents=True)
        scratch.write_text("<p>")
        edited(chat, scratch)
        assert screens.unseen(chat) == []


class TestWhichFilesALookCovers:
    def test_the_stylesheet_and_the_shell_of_the_app_that_was_looked_at(self, db, chat, app):
        """No page names the stylesheet it was drawn with, or the `index.html` it was put in."""
        edited(chat, app / "src/theme.css", app / "index.html")
        looked(chat, app / "src/pages/Logs.tsx")
        assert screens.unseen(chat) == []

    def test_but_not_the_stylesheet_of_another_app_in_the_repository(self, db, chat, app):
        other = app.parent / "portal"
        other.mkdir()
        (other / "package.json").write_text("{}")
        (other / "index.html").write_text("<div>")
        (other / "portal.css").write_text("a {}")
        edited(chat, other / "portal.css")
        looked(chat, app / "src/pages/Logs.tsx")
        assert names(screens.unseen(chat)) == ["portal.css"]

    def test_a_shared_package_is_part_of_whichever_app_shows_it(self, db, chat, app):
        """A design system in a package of its own is never served alone, so there is no look at it."""
        shared = app.parent / "packages" / "ui"
        shared.mkdir(parents=True)
        (shared / "package.json").write_text("{}")
        (shared / "tokens.css").write_text(":root {}")
        edited(chat, shared / "tokens.css")
        looked(chat, app / "src/pages/Logs.tsx")
        assert screens.unseen(chat) == []

    def test_a_name_as_the_dev_server_serves_it(self, db, chat, app):
        """Without a source map all the page knows is `/src/pages/Logs.tsx`, from its own root."""
        edited(chat, app / "src/pages/Logs.tsx", app / "src/pages/Users.tsx")
        looked(chat, "/src/pages/Logs.tsx")
        assert names(screens.unseen(chat)) == ["Users.tsx"]

    def test_a_name_from_inside_a_container(self, db, chat, app):
        edited(chat, app / "src/pages/Logs.tsx", app / "src/pages/Users.tsx")
        looked(chat, "/srv/app/src/pages/Logs.tsx")
        assert names(screens.unseen(chat)) == ["Users.tsx"]

    def test_the_same_file_in_another_copy_of_the_project_is_not_it(self, db, chat, app, tmp_path):
        """An agent in a worktree looking at the server its person runs sees the old screen."""
        other = tmp_path / "copy" / "src/pages/Logs.tsx"
        other.parent.mkdir(parents=True)
        other.write_text(PAGE)
        edited(chat, app / "src/pages/Logs.tsx")
        looked(chat, other)
        assert names(screens.unseen(chat)) == ["Logs.tsx"]

    def test_a_built_page_covers_the_changed_files_he_says_it_shows(self, db, chat, app):
        edited(chat, app / "src/pages/Logs.tsx", app / "src/pages/Users.tsx")
        said = looked(chat, shows=["src/pages/Logs.tsx"])
        assert said == "" and names(screens.unseen(chat)) == ["Users.tsx"]

    def test_only_what_he_changed_can_be_named(self, db, chat, app):
        """The names are checked against the list, or one look could be said to show anything."""
        edited(chat, app / "src/pages/Logs.tsx")
        said = looked(chat, shows=["src/pages/Orders.tsx"])
        assert "src/pages/Orders.tsx" in said
        assert names(screens.unseen(chat)) == ["Logs.tsx"]

    def test_a_name_that_could_be_two_files_is_neither(self, db, chat, app):
        for page in ("a", "b"):
            (app / page).mkdir()
            (app / page / "page.tsx").write_text(PAGE)
        edited(chat, app / "a/page.tsx", app / "b/page.tsx")
        said = looked(chat, shows=["page.tsx"])
        assert "page.tsx" in said and len(screens.unseen(chat)) == 2
        assert looked(chat, shows=["a/page.tsx"]) == ""
        assert screens.unseen(chat) == [str(app / "b/page.tsx")]

    def test_a_page_that_says_nothing_about_itself_asks_which_it_shows(self, db, chat, app):
        """Said on the look, while he is on the page, and not first as a complaint at the end."""
        edited(chat, app / "src/pages/Logs.tsx")
        assert "`files`" in looked(chat)
        assert names(screens.unseen(chat)) == ["Logs.tsx"]
        assert looked(chat, url="https://example.com/") == "", "a website is not his app"

    def test_a_page_that_names_part_of_itself_asks_about_the_rest(self, db, chat, app):
        """What a server drew carries no file, beside a button that does. Without this the button's
        name stood for the whole page, and the screen round it was asked about for ever."""
        logs, users = app / "src/pages/Logs.tsx", app / "src/pages/Users.tsx"
        edited(chat, logs, users)
        assert looked(chat, logs, unnamed=True) == (
            "This page does not say every file that drew it. If it shows a screen you changed, look "
            "with `files` naming it: `admin/src/pages/Users.tsx`."
        )
        assert looked(chat, logs) == "", "it named all it was drawn by, and Users.tsx is not in it"
        assert looked(chat, logs, shows=["Users.tsx"], unnamed=True) == ""
        assert screens.unseen(chat) == []

    def test_names_from_the_root_of_the_app_are_names(self, db, chat, app):
        """React 19 under Vite says `/src/pages/Users.tsx`, which is no path on this disk. It was
        taken for a page that names nothing, and he was asked to claim a screen he was not on."""
        edited(chat, app / "src/pages/Logs.tsx", app / "index.html", app / "src/theme.css")
        assert looked(chat, "/src/pages/Users.tsx") == ""
        assert names(screens.unseen(chat)) == ["Logs.tsx"], "the app's shell and styles were on it"
        edited(chat, app / "index.html")
        looked(chat, "/src/of/another/App.tsx")
        assert names(screens.unseen(chat)) == ["Logs.tsx", "index.html"]

    def test_a_plain_site_is_the_page_at_that_address(self, db, chat, tmp_path):
        """Its dev server names the stylesheet and nothing else, for no component drew it."""
        site = tmp_path / "site"
        site.mkdir()
        for page in ("index.html", "about.html"):
            (site / page).write_text("<p>Hello")
        (site / "look.css").write_text("p {}")
        edited(chat, site / "index.html", site / "about.html")
        assert looked(chat, site / "look.css") == ""
        assert names(screens.unseen(chat)) == ["about.html"]
        assert "about.html" in looked(chat, site / "look.css", url="http://localhost:5173/about")

    def test_a_built_app_whose_shell_was_changed_too_still_asks(self, db, chat, app):
        """`/` is its `index.html`, which says nothing of the pages that were put in it."""
        edited(chat, app / "index.html", app / "src/pages/Logs.tsx")
        said = looked(chat)
        assert "Logs.tsx" in said and "index.html" not in said
        assert names(screens.unseen(chat)) == ["Logs.tsx"]

    def test_an_app_that_is_in_no_repository_has_one_shell_and_its_styles(self, db, chat, tmp_path):
        """Not every folder he builds in has git, and there each folder was an app of its own: the
        stylesheet in one was never on the page in another."""
        here = tmp_path / "loose"
        for name in ("package.json", "index.html", "src/pages/Home.jsx", "src/styles/look.css"):
            (here / name).parent.mkdir(parents=True, exist_ok=True)
            (here / name).write_text("export const Home = () => <p>Hi</p>;\n")
        edited(chat, here / "index.html", here / "src/styles/look.css", here / "src/pages/Home.jsx")
        looked(chat, here / "src/pages/Home.jsx")
        assert screens.unseen(chat) == []

    def test_a_page_opened_from_its_file_shows_itself_and_what_it_names(self, db, chat, tmp_path):
        site = tmp_path / "site"
        site.mkdir()
        (site / "index.html").write_text('<link rel=stylesheet href="look.css"><p>Hello')
        (site / "look.css").write_text("p {}")
        (site / "about.html").write_text("<p>About")
        edited(chat, site / "index.html", site / "look.css", site / "about.html")
        looked(chat, page=str(site / "index.html"))
        assert names(screens.unseen(chat)) == ["about.html"]

    def test_the_look_is_kept_with_what_it_covered(self, db, chat, app):
        """The critic judges these pictures, so it has to know which screens they are of."""
        edited(chat, app / "src/pages/Logs.tsx", app / "src/theme.css")
        looked(chat, app / "src/pages/Logs.tsx", app / "src/App.tsx", sizes=["phone 390×844"])
        kept = evidence.last(chat, "look")
        assert kept is not None
        assert names(kept["files"]) == ["Logs.tsx", "theme.css"], "App.tsx is not on this disk"
        assert kept["pictures"] == ["/shots/1.png"] and kept["sizes"] == ["phone 390×844"]


class TestLooksSinceTheLastEdit:
    def test_only_the_looks_after_the_last_screen_edit(self, db, chat, app):
        edited(chat, app / "src/pages/Logs.tsx")
        looked(chat, app / "src/pages/Logs.tsx", url="http://localhost:5173/before")
        edited(chat, app / "src/pages/Logs.tsx")
        looked(chat, app / "src/pages/Logs.tsx", url="http://localhost:5173/after")
        edited(chat, app / "server.py")
        assert [one["url"] for one in screens.looks_since_edit(chat)] == ["http://localhost:5173/after"]

    def test_with_no_screen_changed_there_are_none(self, db, chat, app):
        looked(chat, app / "src/pages/Logs.tsx")
        assert screens.looks_since_edit(chat) == []


class TestTheHold:
    def test_it_names_the_files_and_the_call_that_settles_it(self, db, chat, app):
        edited(chat, app / "src/pages/Logs.tsx", app / "src/theme.css")
        held = screens.hold(chat)
        assert held is not None and held.key == "screens" and held.blocks
        assert held.said.startswith("2 screen files changed")
        assert "`admin/src/pages/Logs.tsx`" in held.said and "`look`" in held.said
        assert "check_design" not in held.said, "that is for a drawing on a canvas"
        assert "`admin/src/theme.css`" in held.report

    def test_a_drawing_on_a_canvas_is_settled_by_its_own_picture(self, db, chat, tmp_path):
        board = tmp_path / "canvases" / "sign-in" / "sign-in.dc.html"
        board.parent.mkdir(parents=True)
        board.write_text("<p>")
        edited(chat, board)
        held = screens.hold(chat)
        assert held is not None and "check_design.py" in held.said and "`look`" not in held.said

    def test_nothing_changed_is_nothing_said(self, db, chat, app):
        assert screens.hold(chat) is None
        edited(chat, app / "src/pages/Logs.tsx")
        looked(chat, app / "src/pages/Logs.tsx")
        assert screens.hold(chat) is None

    def test_a_model_that_cannot_see_pictures_is_not_asked_to_look(self, db, chat, app, sees):
        edited(chat, app / "src/pages/Logs.tsx")
        sees["images"] = False
        assert screens.hold(chat) is None
        assert screens.unseen(chat), "the record says the same whoever reads it"

    def test_it_is_about_the_same_thing_however_often_the_file_is_edited(self, db, chat, app):
        logs = app / "src/pages/Logs.tsx"
        edited(chat, logs)
        first = screens.hold(chat)
        edited(chat, logs)
        looked(chat, app / "src/pages/Users.tsx")
        again = screens.hold(chat)
        assert first and again and first.about == again.about

    def test_looked_at_and_then_changed_again_is_a_new_thing(self, db, chat, app):
        logs = app / "src/pages/Logs.tsx"
        edited(chat, logs)
        first = screens.hold(chat)
        looked(chat, logs)
        edited(chat, logs)
        again = screens.hold(chat)
        assert first and again and first.about != again.about

    def test_looking_at_one_of_two_is_not_news_about_the_other(self, db, chat, app):
        """Told of two, he opens one: what is left was already said, and saying it again is nagging."""
        logs, users = app / "src/pages/Logs.tsx", app / "src/pages/Users.tsx"
        edited(chat, logs, users)
        first = screens.hold(chat)
        assert first is not None
        evidence.note(chat, "held", {"key": "screens", "about": first.about})
        looked(chat, logs)
        rest = screens.hold(chat)
        assert rest is not None and rest.about == first.about and "Logs.tsx" not in rest.said
        edited(chat, logs)
        more = screens.hold(chat)
        assert more is not None and more.about != first.about
