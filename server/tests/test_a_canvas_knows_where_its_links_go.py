"""What leads where on a canvas: the links between its screens, read from the files.

Play follows a link from one screen to the next, but nothing said which links there were. He could
not see them, and Kith found a dead end only by playing every screen. The links are in the files
already, so they are read from there: never stored, so they cannot go stale.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from kith import settings, tools
from kith.api import auth
from kith.app import create_app
from kith.kernel import session_context
from kith.services import canvas_layout, canvas_links, canvases


def make(title: str, files: dict[str, str], pages: dict[str, str] | None = None) -> canvases.Canvas:
    canvas = canvases.open_or_create(title)
    for file, body in files.items():
        (canvas.folder / file).write_text(f"<!doctype html><body><x-dc>{body}</x-dc></body>")

    def lay(index: dict) -> dict:
        for page_id in sorted(set((pages or {}).values())):
            index = canvas_layout.pages(index, "add", {"id": page_id, "name": page_id.upper()})
        entries = [
            {"file": file, "interactive": True, **({"page": pages[file]} if pages else {})} for file in files
        ]
        return canvas_layout.add(index, entries, canvas.folder)[0]

    return canvases.update(canvas.slug, lay)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "_cached", None)
    made = create_app().test_client()
    made.environ_base["HTTP_" + auth.HEADER.upper().replace("-", "_")] = auth.token(settings.DATA_DIR)
    return made


def test_a_link_is_read_with_its_words_and_the_state_it_asks_for():
    found = canvas_links.links_in(
        """
        <a class="row" href="./detail.dc.html"><svg><title>x</title></svg><span>INV-204</span>
          <b>Rejected</b></a>
        <a href="detail.dc.html?status=rejected&amp;n=2#history" aria-label="See why"></a>
        """,
        "inbox.dc.html",
    )
    assert found == [
        {"to": "detail.dc.html", "label": "INV-204 Rejected"},
        {"to": "detail.dc.html", "label": "See why", "at": "?status=rejected&n=2#history"},
    ]


def test_what_is_not_a_link_to_a_screen_is_left_out():
    text = """
        <!-- <a href="old.dc.html">gone</a> -->
        <a href="#top">Top</a> <a href="https://example.com/x.html">Out</a> <a href="mailto:a@b.c">Mail</a>
        <a href="{{row.href}}">Row</a> <a href="../../elsewhere.html">Up</a> <a href="notes.pdf">PDF</a>
        <a href="inbox.dc.html">Here</a> <a>nothing</a>
        <script>const s = '<a href="no.dc.html">';</script>
    """
    assert canvas_links.links_in(text, "inbox.dc.html") == []


def test_the_same_screen_linked_twice_the_same_way_is_said_once():
    text = '<a href="a.dc.html">Back</a><a href="a.dc.html">Cancel</a><a href="a.dc.html?x=1">One</a>'
    assert [(one["to"], one.get("at")) for one in canvas_links.links_in(text, "b.dc.html")] == [
        ("a.dc.html", None),
        ("a.dc.html", "?x=1"),
    ]


def test_a_changed_file_is_read_again(db):
    canvas = make("Flow", {"a.dc.html": '<a href="b.dc.html">Go</a>', "b.dc.html": "done"})
    assert [one["to"] for one in canvas_links.links_of(canvas)["a.dc.html"]] == ["b.dc.html"]
    path = canvas.folder / "a.dc.html"
    path.write_text("<x-dc>no links now</x-dc>")
    later = time.time() + 5
    os.utime(path, (later, later))
    assert canvas_links.links_of(canvas).get("a.dc.html") is None


def test_the_flow_says_what_leads_nowhere_and_what_nothing_leads_to(db):
    canvas = make(
        "Flow",
        {
            "home.dc.html": '<a href="list.dc.html">List</a>',
            "list.dc.html": '<a href="home.dc.html">Home</a><a href="missing.dc.html">Item</a>',
            "lost.dc.html": '<a href="home.dc.html">Home</a>',
            "end.dc.html": "no way out",
        },
    )
    flow = canvas_links.flow(canvas)
    assert flow["broken"] == [{"file": "list.dc.html", "to": "missing.dc.html"}]
    # `home` is where the page starts, so nothing has to lead to it.
    assert flow["no_way_in"] == ["lost.dc.html", "end.dc.html"]
    assert flow["no_way_out"] == ["end.dc.html"]


def test_directions_side_by_side_are_not_a_broken_flow(db):
    # Four takes on one screen link nowhere, and that is not a fault to report on any of them.
    canvas = make("Directions", {f"{letter}.dc.html": "one take" for letter in "abcd"})
    assert canvas_links.flow(canvas) == {}


def test_each_page_is_its_own_flow(db):
    canvas = make(
        "Rounds",
        {
            "one.dc.html": "a first idea",
            "two.dc.html": "another",
            "home.dc.html": '<a href="next.dc.html">Next</a>',
            "next.dc.html": '<a href="home.dc.html">Back</a>',
        },
        pages={"one.dc.html": "p1", "two.dc.html": "p1", "home.dc.html": "p2", "next.dc.html": "p2"},
    )
    assert canvas_links.flow(canvas) == {}


def test_the_window_is_told_the_links(db, client):
    canvas = make(
        "Flow", {"a.dc.html": '<a href="b.dc.html">Go</a>', "b.dc.html": '<a href="x.dc.html">?</a>'}
    )
    answer = client.get(f"/api/canvas/{canvas.slug}/links")
    assert answer.status_code == 200
    body = answer.get_json()
    assert body["links"] == {
        "a.dc.html": [{"to": "b.dc.html", "label": "Go"}],
        "b.dc.html": [{"to": "x.dc.html", "label": "?"}],
    }
    assert body["flow"]["broken"] == [{"file": "b.dc.html", "to": "x.dc.html"}]
    assert client.get("/api/canvas/nothing-here/links").status_code == 404


def test_kith_reads_only_what_is_wrong(db: Path):
    with session_context.working_in("c-1"):
        canvas = make(
            "Flow", {"a.dc.html": '<a href="b.dc.html">Go</a>', "b.dc.html": '<a href="x.html">?</a>'}
        )
        answer = tools.run_tool("canvas", {"action": "read", "slug": canvas.slug}, db)
        assert answer["ok"], answer
        assert answer["result"]["flow"] == {"broken": [{"file": "b.dc.html", "to": "x.html"}]}

        (canvas.folder / "b.dc.html").write_text('<x-dc><a href="a.dc.html">Back to the start</a></x-dc>')
        again = tools.run_tool("canvas", {"action": "read", "slug": canvas.slug}, db)
        assert "flow" not in again["result"]


# ---------------------------------------------------------------------------------- organising


def test_the_window_can_add_rename_and_remove_a_page(db, client):
    canvas = make("Flow", {"a.dc.html": "a"})

    def patch(*ops):
        return client.patch(f"/api/canvas/{canvas.slug}", json={"version": "", "ops": list(ops)})

    made = patch({"op": "pages", "do": "add", "page": {"name": "Round 2"}})
    assert made.status_code == 200, made.get_json()
    assert [one["name"] for one in made.get_json()["index"]["pages"]] == ["Page 1", "Round 2"]
    new = made.get_json()["index"]["pages"][1]["id"]
    named = patch({"op": "pages", "do": "rename", "page": {"id": new, "name": "Final"}})
    assert [one["name"] for one in named.get_json()["index"]["pages"]] == ["Page 1", "Final"]
    # A page that still holds screens stays: the window says why rather than losing them.
    assert patch({"op": "pages", "do": "remove", "page": {"id": "p1"}}).status_code == 400
    gone = patch({"op": "pages", "do": "remove", "page": {"id": new}})
    assert [one["name"] for one in gone.get_json()["index"]["pages"]] == ["Page 1"]


def test_screens_sent_to_another_page_line_up_at_its_end(db, client):
    canvas = make(
        "Flow",
        {"a.dc.html": "a", "b.dc.html": "b", "c.dc.html": "c"},
        pages={"a.dc.html": "p1", "b.dc.html": "p1", "c.dc.html": "p2"},
    )
    answer = client.patch(
        f"/api/canvas/{canvas.slug}",
        json={
            "version": "",
            "ops": [
                {
                    "op": "arrange",
                    "artboards": [
                        {"file": file, "page": "p2", "place": "end"} for file in ("a.dc.html", "b.dc.html")
                    ],
                }
            ],
        },
    )
    assert answer.status_code == 200, answer.get_json()
    boards = answer.get_json()["index"]["boards"]
    assert {boards[file]["page"] for file in boards} == {"p2"}
    assert boards["a.dc.html"]["y"] == boards["b.dc.html"]["y"] == boards["c.dc.html"]["y"]
    ends = [boards[file]["x"] for file in ("c.dc.html", "a.dc.html", "b.dc.html")]
    assert ends == sorted(ends) and len(set(ends)) == 3
    assert canvas_layout.overlapping(answer.get_json()["index"]) == []


def test_a_screen_is_found_by_what_it_says(db, client):
    canvas = make(
        "Said",
        {
            "leave.dc.html": "<h1>Layla's leave</h1><style>.reject{}</style><p>You can <b>reject</b>\n  the request.</p>",
            "bill.dc.html": "<p>{{ rejected }}</p><svg><title>reject</title></svg><p>Approve the bill</p>",
            "home.dc.html": "<p>Réglages</p><p><span>Other leave</span><b>None taken</b>.</p>",
        },
    )
    held = canvas.folder / "home.dc.html"
    held.write_text(
        held.read_text()
        + """<script type="text/x-dc">class Component extends DCLogic { renderVals() { return { a: "Two were rejected today" } } }
        // it's not a string from here
        const next = { href: "reject.dc.html", "class": 'btn-reject', b: `${this.props.n} left` };</script>"""
    )
    said = canvas_links.said(canvas, "Reject")
    # Words he can see, not a style, an icon's name or the name of a hole; and a component's own
    # strings, which are what fills its holes.
    assert said == {
        "leave.dc.html": "You can reject the request.",
        "home.dc.html": "Two were rejected today",
    }
    assert list(canvas_links.said(canvas, "reject the")) == ["leave.dc.html"]
    assert list(canvas_links.said(canvas, "reglages")) == ["home.dc.html"]
    for code in ("renderVals", "not a string", "const next", "dc.html", "btn-", "this.props"):
        assert canvas_links.said(canvas, code) == {}
    assert canvas_links.said(canvas, "left") == {"home.dc.html": "left"}
    assert canvas_links.said(canvas, " ") == {}
    assert canvas_links.said(canvas, "other leave") == {"home.dc.html": "Other leave None taken."}

    answer = client.get(f"/api/canvas/{canvas.slug}/find?q=approve")
    assert answer.get_json() == {"said": {"bill.dc.html": "Approve the bill"}}
    assert client.get("/api/canvas/nothing/find?q=a").status_code == 404
