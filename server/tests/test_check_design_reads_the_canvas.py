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
    index = {"v": 3, "title": "Sign in", "pages": [{"id": "p1", "name": "Page 1"}], "boards": boards,
             "order": list(boards), "notes": {}}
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


def test_a_file_in_the_folder_but_not_on_the_canvas_is_sized_by_what_it_declares(checker, tmp_path):
    folder = _canvas(tmp_path, {})
    page = folder / "draft.dc.html"
    page.write_text(COMPONENT, encoding="utf-8")

    frame = checker._frame_for(page, COMPONENT)

    assert (frame["w"], frame["h"], frame["props"]) == (1440, 900, {})  # its `$preview`, desktop
    assert frame["root"] == folder.resolve()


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
