"""`check_design.py` draws an artboard at the size the canvas draws it, with his saved tweaks.

The checker exists so its screenshot is the frame he sees. On a canvas the frame's size is not in
the file: it is the board's `w`×`h` in that folder's `canvas.json`, a page (`expand: "fill"`)
grows with its content while a fixed frame clips at `h`, and a `.dc.html` component is drawn with
the `props` he saved in the Tweaks panel. A checker that read only the file would screenshot a
phone screen at 1200 wide, or a tweaked accent at its default, and judge a design nobody sees.

Rendering is not tested here (no Playwright in the suite's venv): only the lookup, which is the
part that decides what gets rendered. Outside a canvas a file is sized as it always was.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from kith import settings


@pytest.fixture
def checker():
    """`check_design.py`, imported by path the way the other checker tests import it."""
    script = settings.SERVER_ROOT / "skills" / "designing-a-screen" / "scripts" / "check_design.py"
    if "check_design_under_test" in sys.modules:
        return sys.modules["check_design_under_test"]
    spec = importlib.util.spec_from_file_location("check_design_under_test", script)
    assert spec is not None and spec.loader is not None, script
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[spec.name] = module
    return module


COMPONENT = """<!doctype html><html><head><script src="./support.js"></script></head><body>
<x-dc><h1>{{ title }}</h1></x-dc>
<script type="text/x-dc" data-dc-script data-props='{"accent": {"editor": "color", "default": "#2F6B5E"}, "$preview": "desktop"}'>
class Component extends DCLogic { renderVals() { return { title: "Hi" }; } }
</script></body></html>"""

PLAIN = "<!doctype html><html><body><main>Plain</main></body></html>"


def _canvas(root: Path, boards: dict) -> Path:
    folder = root / "canvases" / "sign-in"
    folder.mkdir(parents=True)
    index = {
        "v": 3,
        "title": "Sign in",
        "pages": [{"id": "p1", "name": "Page 1"}],
        "boards": boards,
        "order": list(boards),
        "notes": {},
    }
    (folder / "canvas.json").write_text(json.dumps(index), encoding="utf-8")
    return folder


def _board(w: int, h: int, **more) -> dict:
    return {"x": 0, "y": 0, "w": w, "h": h, **more}


def test_an_artboard_takes_its_size_and_saved_props_from_the_canvas(checker, tmp_path):
    folder = _canvas(tmp_path, {"sign-in.dc.html": _board(390, 844, props={"accent": "#123456"})})
    page = folder / "sign-in.dc.html"
    page.write_text(COMPONENT, encoding="utf-8")

    frame = checker._frame_for(page, COMPONENT)

    # The canvas's size, not the file's own `$preview` (desktop).
    assert (frame["w"], frame["h"]) == (390, 844)
    assert frame["fill"] is False
    assert frame["props"] == {"accent": "#123456"}
    assert frame["root"] == folder.resolve()
    assert frame["name"] == "canvas"


def test_a_page_board_grows_and_carries_no_props(checker, tmp_path):
    folder = _canvas(tmp_path, {"home.html": _board(1440, 900, expand="fill")})
    page = folder / "home.html"
    page.write_text(PLAIN, encoding="utf-8")

    frame = checker._frame_for(page, PLAIN)

    assert (frame["w"], frame["h"], frame["fill"], frame["props"]) == (1440, 900, True, {})


def test_an_artboard_in_a_subfolder_is_named_by_its_path_in_the_canvas(checker, tmp_path):
    folder = _canvas(tmp_path, {"round-2/sign-in.dc.html": _board(834, 1194, props={"dense": True})})
    page = folder / "round-2" / "sign-in.dc.html"
    page.parent.mkdir()
    page.write_text(COMPONENT, encoding="utf-8")

    frame = checker._frame_for(page, COMPONENT)

    assert (frame["w"], frame["h"], frame["props"]) == (834, 1194, {"dense": True})
    # Served from the canvas folder, so `../styles.css` and the folder's other files resolve.
    assert frame["root"] == folder.resolve()


def test_a_file_in_the_folder_but_not_on_the_canvas_is_drawn_as_the_canvas_will_place_it(checker, tmp_path):
    """The next `canvas` call adopts it (or an `add` with no size places it): `$preview`, else its
    `data-k-frame`, else 1440x900 for a component and 1200x900 for a plain page, as a fixed frame
    (`canvas_layout.size_of`). Not drawn whole at a size the canvas will never give it."""
    folder = _canvas(tmp_path, {})
    page = folder / "draft.dc.html"
    page.write_text(COMPONENT, encoding="utf-8")

    frame = checker._frame_for(page, COMPONENT)

    assert (frame["w"], frame["h"], frame["props"]) == (1440, 900, {})  # its `$preview`, desktop
    assert frame["fill"] is False
    assert frame["name"] == "unplaced"
    assert frame["root"] == folder.resolve()

    phone = folder / "phone.dc.html"
    text = COMPONENT.replace('"desktop"', '"mobile"')
    phone.write_text(text, encoding="utf-8")
    assert (checker._frame_for(phone, text)["w"], checker._frame_for(phone, text)["h"]) == (390, 844)

    bare = folder / "bare.dc.html"
    text = "<x-dc><h1>Hi</h1></x-dc>"
    bare.write_text(text, encoding="utf-8")
    assert [checker._frame_for(bare, text)[k] for k in ("w", "h", "fill")] == [1440, 900, False]

    plain = folder / "about.html"
    plain.write_text(PLAIN, encoding="utf-8")
    assert [checker._frame_for(plain, PLAIN)[k] for k in ("w", "h", "fill")] == [1200, 900, False]

    framed = folder / "tablet.html"
    text = '<html><body data-k-frame="tablet"><main>t</main></body></html>'
    framed.write_text(text, encoding="utf-8")
    # The canvas's tablet (a frame, 834x1194), not the checker's old viewport (834x1112).
    assert (checker._frame_for(framed, text)["w"], checker._frame_for(framed, text)["h"]) == (834, 1194)

    # Only a top-level page never taken off is adopted by the next call; the rest wait for `add`.
    index = json.loads((folder / "canvas.json").read_text())
    (folder / "canvas.json").write_text(json.dumps({**index, "kept_off": ["about.html"]}))
    assert checker._frame_for(plain, PLAIN)["name"] == "unlisted"
    deeper = folder / "round-2" / "x.dc.html"
    deeper.parent.mkdir()
    deeper.write_text(COMPONENT, encoding="utf-8")
    assert checker._frame_for(deeper, COMPONENT)["name"] == "unlisted"
    assert checker._frame_for(page, COMPONENT)["name"] == "unplaced"


def test_the_canvas_names_its_project_s_design_system(checker, tmp_path, monkeypatch):
    """A canvas folder sits in `~/Kith/canvases/`, nowhere near its project, so walking up from
    it finds the workspace's system (or none) and never the project's. The `canvas` tool writes
    the one its project resolves to into `canvas.json` as `system`; the checker takes that first."""
    monkeypatch.delenv("KITH_DESIGN_SYSTEM", raising=False)
    monkeypatch.setattr(checker, "_SKILLS_DIR", str(tmp_path / "no-skills"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "design-system.json").write_text(json.dumps({"name": "Walked", "colors": {"ink": "#000000"}}))
    project = tmp_path / "pace" / ".kith" / "design" / "system.json"
    project.parent.mkdir(parents=True)
    project.write_text(json.dumps({"name": "Pace", "colors": {"ink": "#123456"}}))

    folder = _canvas(tmp_path, {"home.html": _board(1440, 900, expand="fill")})
    index = json.loads((folder / "canvas.json").read_text())
    (folder / "canvas.json").write_text(json.dumps({**index, "project": 3, "system": str(project)}))
    page = folder / "home.html"
    page.write_text(PLAIN, encoding="utf-8")

    frame = checker._frame_for(page, PLAIN)
    assert frame["system"] == str(project)
    assert checker._system(page, frame["system"])["name"] == "Pace"
    # A file not on the canvas yet belongs to it all the same.
    stray = folder / "stray.html"
    stray.write_text(PLAIN, encoding="utf-8")
    assert checker._frame_for(stray, PLAIN)["system"] == str(project)

    # Gone since it was written down: the walk, as before, rather than no system at all.
    project.unlink()
    assert checker._system(page, frame["system"])["name"] == "Walked"
    # Off a canvas there is nothing written down.
    loose = tmp_path / "loose.html"
    loose.write_text(PLAIN, encoding="utf-8")
    assert checker._frame_for(loose, PLAIN)["system"] is None


def test_a_page_is_shown_to_the_canvas_s_height_cap(checker):
    """A page frame grows with its content up to 6000px (`MAX_HEIGHT` in the canvas protocol);
    the checker's picture stops where the canvas does. A fixed frame shows its own height."""
    page = {"w": 1440, "h": 900, "fill": True}
    assert checker._shown(page, 2400) == 2400
    assert checker._shown(page, 9000) == 6000
    assert checker._shown({**page, "fill": False}, 9000) == 900


class _Route:
    """What `_serve` is handed by Playwright, holding what it answered."""

    def __init__(self, url: str, kind: str = "document"):
        self.request = type("Request", (), {"url": url, "resource_type": kind})()
        self.answer: dict | None = None
        self.went_on = False

    def fulfill(self, **answer):
        self.answer = answer

    def continue_(self):
        self.went_on = True

    def abort(self):
        self.answer = {"aborted": True}


def test_the_checker_seals_the_page_as_the_canvas_does(checker, tmp_path):
    """Served under the canvas's own policy (`seal.canvas_policy` for its origin): `sandbox
    allow-scripts` gives the page an opaque origin, so `localStorage`, an iframe or a form fails
    in the checker as it fails on the canvas, and every file it is served carries CORS, so a
    `<dc-import>` fetch from that opaque origin still arrives."""
    from kith.domain import seal

    base = checker._ORIGIN + "/"
    assert seal.canvas_policy(base) == checker._POLICY

    (tmp_path / "styles.css").write_text("p{}", encoding="utf-8")
    runtime = tmp_path / "dc"
    runtime.mkdir()
    (runtime / "support.js").write_text("/* runtime */", encoding="utf-8")

    def served(rel: str) -> _Route:
        route = _Route(base + rel)
        checker._serve(route, tmp_path, "a.dc.html", "<x-dc></x-dc>", runtime)
        return route

    page = served("a.dc.html").answer
    assert page["headers"]["Content-Security-Policy"] == checker._POLICY
    assert page["body"] == "<x-dc></x-dc>"
    for rel in ("a.dc.html", "styles.css", "support.js", "deep/support.js"):
        headers = served(rel).answer["headers"]
        assert headers["Access-Control-Allow-Origin"] == "*", rel
        assert headers["X-Content-Type-Options"] == "nosniff", rel
    # A file that is not there is a 404 without CORS, as the canvas's own 404 is.
    missing = served("nope.css").answer
    assert missing["status"] == 404
    assert "Access-Control-Allow-Origin" not in (missing.get("headers") or {})
    # Stylesheets and fonts from the font CDNs go through, as the canvas's policy lets them;
    # anything else on the network does not.
    assert checker._FONT_HOSTS == seal.FONT_HOSTS
    for url, kind in (
        ("https://fonts.googleapis.com/css2?family=Inter", "stylesheet"),
        ("https://cdn.jsdelivr.net/npm/@fontsource/urbanist/files/u.woff2", "font"),
    ):
        web = _Route(url, kind)
        checker._serve(web, tmp_path, "a.dc.html", "", runtime)
        assert web.went_on, url
    for url, kind in (
        ("https://example.com/x.png", "image"),
        ("https://cdn.jsdelivr.net/npm/x/x.js", "script"),
        ("https://example.com/api", "fetch"),
        ("https://example.com/look.css?secret=1", "stylesheet"),
        ("https://evil.example/font.woff2", "font"),
        ("http://fonts.googleapis.com/css2?family=Inter", "stylesheet"),
    ):
        elsewhere = _Route(url, kind)
        checker._serve(elsewhere, tmp_path, "a.dc.html", "", runtime)
        assert elsewhere.answer == {"aborted": True}, url


def test_a_sealed_page_that_reaches_for_local_storage_is_a_runtime_error(
    checker, tmp_path, capsys, monkeypatch
):
    """Drawn for real, where Playwright is installed (the suite's venv has none)."""
    pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(checker, "SHOTS", tmp_path / "shots")
    page = tmp_path / "saved.html"
    page.write_text(
        "<!doctype html><html><head><title>S</title></head><body><main>x</main>"
        "<script>localStorage.setItem('k', '1')</script></body></html>",
        encoding="utf-8",
    )
    checker.check(page)
    said = capsys.readouterr().out
    runtime = next(line for line in said.splitlines() if line.startswith("runtime"))
    assert "localStorage" in runtime, said


def test_a_broken_index_is_no_canvas_and_no_crash(checker, tmp_path):
    folder = tmp_path / "canvases" / "broken"
    folder.mkdir(parents=True)
    (folder / "canvas.json").write_text("{not json", encoding="utf-8")
    page = folder / "a.html"
    page.write_text(PLAIN, encoding="utf-8")

    frame = checker._frame_for(page, PLAIN)

    assert (frame["w"], frame["h"], frame["name"], frame["props"]) == (1200, 800, "default", {})


def test_outside_a_canvas_a_file_is_sized_as_before(checker, tmp_path):
    screens = tmp_path / "project" / ".kith" / "screens"
    screens.mkdir(parents=True)
    phone = screens / "phone.html"
    text = '<html><body data-k-frame="mobile"><main>x</main></body></html>'
    phone.write_text(text, encoding="utf-8")

    frame = checker._frame_for(phone, text)
    assert (frame["w"], frame["h"], frame["name"], frame["fill"]) == (390, 844, "mobile", True)
    assert frame["root"] == screens.resolve()

    bare = screens / "bare.html"
    bare.write_text(PLAIN, encoding="utf-8")
    assert checker._frame_for(bare, PLAIN)["w"] == 1200

    # A component outside any canvas: the size its `$preview` asks for, as the canvas would place it.
    component = screens / "card.dc.html"
    component.write_text(COMPONENT, encoding="utf-8")
    assert (checker._frame_for(component, COMPONENT)["w"], checker._frame_for(component, COMPONENT)["h"]) == (
        1440,
        900,
    )


def test_a_component_is_an_x_dc_document_not_a_file_name(checker):
    """As the server decides it (`canvas_frames.document`): a component gets the runtime and no
    tokens; anything else is a plain page, whatever its name."""
    assert checker._is_component(COMPONENT)
    assert not checker._is_component(PLAIN)
    assert not checker._is_component("<html><body><p>about the x-dc format</p></body></html>")


def test_the_runtime_is_found_where_the_server_finds_it(checker, tmp_path, monkeypatch):
    named = tmp_path / "named"
    named.mkdir()
    (named / "support.js").write_text("/* runtime */", encoding="utf-8")
    dist = tmp_path / "dist"
    (dist / "dc").mkdir(parents=True)
    (dist / "dc" / "support.js").write_text("/* runtime */", encoding="utf-8")

    monkeypatch.setenv("KITH_DC_RUNTIME", str(named))
    monkeypatch.setenv("KITH_UI_DIST", str(dist))
    assert checker._runtime() == named

    monkeypatch.setenv("KITH_DC_RUNTIME", str(tmp_path / "not-built"))
    assert checker._runtime() == dist / "dc"


def test_an_unbuilt_runtime_is_said_in_a_sentence(checker, tmp_path, monkeypatch):
    monkeypatch.setenv("KITH_DC_RUNTIME", str(tmp_path / "not-built"))
    monkeypatch.delenv("KITH_UI_DIST", raising=False)
    monkeypatch.setattr(checker, "_CHECKOUT_RUNTIME", tmp_path / "no-checkout")

    assert checker._runtime() is None
    said = checker._no_runtime()
    assert "support.js" in said and "build:runtime" in said
