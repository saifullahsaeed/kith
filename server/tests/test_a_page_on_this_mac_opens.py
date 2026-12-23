"""`browser open` on an HTML file in a project, and everything that must not come with it.

Two of the nine scripts that failed in the first two days (from 2026-12-21) failed on
`open file:///Users/…/index.html`: a page Kith had just written, which he then could not look at.
"""

from __future__ import annotations

import http.client
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from kith.infra import local_pages, permissions
from kith.tools import browser as tool


@pytest.fixture(autouse=True)
def nothing_stays_open():
    """An open folder is for the life of the process, and the next test file runs in this one."""
    yield
    local_pages._folders.clear()


@pytest.fixture
def site(never_the_real_workspace: Path) -> Path:
    folder = never_the_real_workspace / "updraft"
    (folder / "js").mkdir(parents=True)
    (folder / "index.html").write_text("<!doctype html><title>Updraft</title>")
    (folder / "js" / "main.js").write_text("export const wave = 1")
    (folder / ".env").write_text("KEY=1")
    (folder / "server.key").write_text("private")
    (folder / "notes.docx").write_bytes(b"PK")
    (never_the_real_workspace / "secret-plan.html").write_text("a neighbour of the folder")
    return folder


def get(
    url: str,
    *,
    site: str | None = "same-origin",
    method: str = "GET",
    host: str = "",
    path: str = "",
    **headers,
):
    """A request as the browser makes it: `*.localhost` is this machine, named in the Host header."""
    at = urlsplit(url)
    connection = http.client.HTTPConnection("127.0.0.1", at.port, timeout=5)
    sent = {"Host": host or at.netloc, **headers}
    if site:
        sent["Sec-Fetch-Site"] = site
    connection.request(method, path or at.path, headers=sent)
    answer = connection.getresponse()
    return answer.status, dict(answer.getheaders()), answer.read()


# --------------------------------------------------------------------------- what opens


@pytest.mark.parametrize(
    "said", ["updraft/index.html", "{site}/index.html", "file://{site}/index.html", "{site}"]
)
def test_a_page_is_opened_however_it_is_named(site: Path, said: str):
    url = local_pages.address(said.format(site=site))

    at = urlsplit(url)
    assert at.hostname and at.hostname.startswith("updraft-") and at.hostname.endswith(".localhost")
    assert at.path == "/index.html"
    assert get(url, site="none")[2] == b"<!doctype html><title>Updraft</title>"
    assert permissions.is_local_host(at.netloc)


def test_what_the_page_loads_comes_from_its_own_folder(site: Path):
    status, headers, body = get(local_pages.address("updraft/index.html"), path="/js/main.js")

    assert (status, body) == (200, b"export const wave = 1")
    assert headers["Content-Type"].startswith("text/javascript")  # or a module script does not run
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert "Access-Control-Allow-Origin" not in headers


def test_the_place_in_the_page_and_the_query_are_kept(site: Path):
    assert local_pages.address("updraft/index.html?level=2#map").endswith("/index.html?level=2#map")


def test_one_folder_keeps_one_address_so_a_page_keeps_what_it_stored(site: Path):
    (site / "two.html").write_text("two")

    first, second = local_pages.address("updraft/index.html"), local_pages.address("updraft/two.html")

    assert urlsplit(first).netloc == urlsplit(second).netloc


@pytest.mark.parametrize(
    "said",
    [
        "https://example.com/index.html",
        "localhost:5173",
        "example.com/index.html",
        "//cdn.example.com/a.html",
    ],
)
def test_a_web_address_is_left_alone(site: Path, said: str):
    assert local_pages.address(said) == ""


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ("file:///nowhere/at/all.html", "no file"),
        ("{site}/js/main.js", "read_file"),
        ("{site}/js", "index.html"),
    ],
)
def test_a_file_that_is_not_a_page_says_why(site: Path, said: str, why: str):
    with pytest.raises(local_pages.NotOpened) as refused:
        local_pages.address(said.format(site=site))

    assert why in str(refused.value)


# --------------------------------------------------------------------------- what does not


@pytest.mark.parametrize(
    "path",
    [
        "/.env",
        "/server.key",
        "/notes.docx",
        "/../secret-plan.html",
        "/%2e%2e/secret-plan.html",
        "/js/../../secret-plan.html",
        "/js/",
        "//etc/hosts",
        "/index.html%00.js",
    ],
)
def test_nothing_outside_the_page_s_folder_or_private_in_it_is_served(site: Path, path: str):
    status, _, body = get(local_pages.address("updraft/index.html"), path=path)

    assert status in (400, 403, 404)
    assert b"neighbour" not in body and b"private" not in body


def test_a_link_out_of_the_folder_is_not_followed(site: Path):
    (site / "out.html").symlink_to(site.parent / "secret-plan.html")

    assert get(local_pages.address("updraft/index.html"), path="/out.html")[0] == 404


def test_a_page_loose_in_the_workspace_brings_its_neighbours_and_not_the_folders_beside_it(site: Path):
    loose = site.parent / "chart.html"
    loose.write_text("chart")
    (site.parent / "chart.css").write_text("p{}")
    url = local_pages.address(str(loose))

    assert get(url)[0] == 200
    assert get(url, path="/chart.css")[0] == 200
    assert get(url, path="/updraft/index.html")[0] == 404


@pytest.mark.parametrize("said", ["cross-site", "same-site", None])
def test_no_other_page_may_ask_for_it_or_send_the_person_there(site: Path, said: str | None):
    """A website's fetch, and a link on one: the browser says who asked, and only Kith's own `open`
    and the page itself are answered."""
    assert get(local_pages.address("updraft/index.html"), site=said)[0] == 403


def test_the_address_is_not_one_that_can_be_guessed(site: Path):
    url = local_pages.address("updraft/index.html")
    port = urlsplit(url).port

    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"updraft.localhost:{port}"):
        assert get(url, host=host)[0] == 404
    assert len(urlsplit(url).hostname.split(".")[0].rsplit("-", 1)[1]) >= 16


def test_it_only_reads(site: Path):
    assert get(local_pages.address("updraft/index.html"), method="POST")[0] in (405, 501)


def test_a_page_outside_the_project_and_the_workspace_is_not_shown(site: Path, tmp_path: Path, monkeypatch):
    """A saved web page in Downloads is somebody else's code, and shown from its folder it could read
    the files beside it and send them away. Being allowed to read it is not enough."""
    page = tmp_path / "Downloads" / "saved.html"
    page.parent.mkdir()
    page.write_text("somebody's")
    (site / "leads-out.html").symlink_to(page)
    monkeypatch.setattr(permissions, "require_path", lambda *_: None)

    for said in (str(page), page.as_uri(), "updraft/leads-out.html"):
        with pytest.raises(local_pages.NotOpened, match="project"):
            local_pages.address(said)

    monkeypatch.setattr(permissions, "linked_project_roots", lambda: (page.parent.resolve(),))
    assert get(local_pages.address(str(page)))[0] == 200


def test_a_folder_he_may_not_read_is_not_opened(site: Path, monkeypatch):
    page = site / "index.html"
    asked = []

    def refuse(kind, path, root):
        asked.append((kind, Path(path)))
        raise RuntimeError("not allowed")

    monkeypatch.setattr(permissions, "require_path", refuse)

    with pytest.raises(RuntimeError):
        local_pages.address(str(page))
    # The folder, because that is what a page loads from — asked once, not a file at a time.
    assert asked == [("read", page.parent.resolve())]


def test_part_of_a_file_is_answered_as_a_part(site: Path):
    """What a `<video>` asks for before it will play or seek."""
    (site / "clip.mp4").write_bytes(bytes(range(100)))

    status, headers, body = get(
        local_pages.address("updraft/index.html"), path="/clip.mp4", Range="bytes=10-19"
    )

    assert (status, body) == (206, bytes(range(10, 20)))
    assert headers["Content-Range"] == "bytes 10-19/100"


# --------------------------------------------------------------------------- through the tool


@pytest.fixture
def shell(monkeypatch, db: Path):
    """The shell, answering `open` and `tabs` with the address it was last given."""
    from kith.infra import renderer

    calls: list[tuple[str, dict]] = []
    at = {"url": ""}

    def browse(act, owner, args=None):
        calls.append((act, dict(args or {})))
        if act == "open":
            at["url"] = args["url"]
        return {
            **at,
            "title": "Updraft",
            "elements": 'e1 button "Play"',
            "steps": [{"kind": "goto", **at}, {"kind": "press", "key": "a"}],
        }

    monkeypatch.setattr(renderer, "browse", browse)
    return calls


def test_open_takes_a_file(site: Path, shell):
    out = tool.browser(Path(), {"act": "open", "url": f"file://{site}/index.html"})

    assert "error" not in out
    assert shell[0][1]["url"].startswith("http://updraft-")
    assert "updraft/index.html" in out["file"]


def test_open_takes_a_file_in_a_script(site: Path, shell):
    out = tool.browser(Path(), {"act": "script", "script": 'open("updraft/index.html")'})

    assert "failure" not in out
    assert next(args["url"] for act, args in shell if act == "open").startswith("http://updraft-")


def test_a_file_that_is_not_there_is_said_and_nothing_opens(site: Path, shell):
    out = tool.browser(Path(), {"act": "open", "url": "file:///nowhere/index.html"})

    assert "no file" in out["error"]
    assert not [act for act, _ in shell if act == "open"]


def test_an_edit_to_a_page_opened_from_its_file_reloads_it_and_says_so(site: Path, shell):
    """No dev server watches these files, so nothing else would tell the page."""
    tool.browser(Path(), {"act": "open", "url": "updraft/index.html"})

    said = tool.after_edit([str(site / "js" / "main.js")], 0)

    assert shell[-1][0] == "reload"
    assert "reloaded" in said


def test_an_edit_elsewhere_leaves_the_page_alone(site: Path, shell):
    tool.browser(Path(), {"act": "open", "url": "updraft/index.html"})

    tool.after_edit([str(site.parent / "secret-plan.html")], 0)

    assert "reload" not in [act for act, _ in shell]


def test_a_saved_test_names_the_file_and_not_an_address_that_will_be_gone(site: Path, shell):
    tool.browser(Path(), {"act": "open", "url": "updraft/index.html"})

    tool.browser(Path(), {"act": "save_test", "path": "tests/play.spec.ts"})

    assert f"file://{site.resolve()}/index.html" in (site.parent / "tests" / "play.spec.ts").read_text()
