"""The server draws a plain page's parts exactly the way the checker and the editor do.

A plain `.html` artboard is served with its `<k-use>` parts expanded and its design system's
tokens in front of it (`kith.domain.design_parts`). The standalone checker keeps its own copy of
the same code, because it is copied into `data/skills` and run with whatever `python3` is on
PATH, so it cannot import `kith`. Two copies drift unless something holds them together: this
holds the server's to `ui/src/lib/design/expand.fixture.json`, byte for byte, the same fixture
`test_a_screen_uses_parts_by_reference.py` holds the checker's to. Its tokens, page ground
included, are held to the checker's own `_with_tokens` output for the same page.
"""

from __future__ import annotations

import importlib.util
import json
import sys

import pytest

import kith.settings as settings
from kith.domain import design_parts

FIXTURE = json.loads(
    (settings.SERVER_ROOT.parent / "ui" / "src" / "lib" / "design" / "expand.fixture.json").read_text()
)


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=[one["why"][:60] for one in FIXTURE["cases"]])
def test_server_parts_match_the_fixture(case):
    assert design_parts.expand(case["input"], FIXTURE["parts"]) == case["output"]


@pytest.fixture
def checker():
    script = settings.SERVER_ROOT / "skills" / "designing-a-screen" / "scripts" / "check_design.py"
    if "check_design_under_test" in sys.modules:
        return sys.modules["check_design_under_test"]
    spec = importlib.util.spec_from_file_location("check_design_under_test", script)
    assert spec is not None and spec.loader is not None, script
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # pragma: no cover - an import failure is a real answer
        pytest.skip(f"the checker could not be imported: {exc}")
    sys.modules[spec.name] = module
    return module


SYSTEM = {
    "colors": {"ink": "#111111", "surface": "#fafafa"},
    "radius": {"card": "12px"},
    "fonts": {"body": "Inter", "display": 'ui-rounded, "SF Pro Rounded", system-ui'},
    "text": {"hero": {"size": "44px", "weight": 600, "tracking": "-0.02em"}},
}


#: Pages shaped every way the checker's placement distinguishes: a head, only `<html>`, only a
#: doctype, a fragment, the markers in capitals, and a `<head>` the parser would not read as one
#: (in a comment, a script's string, a template).
PAGES = [
    "<!doctype html><html><head><title>A</title></head><body><p>a</p></body></html>",
    '<html lang="en"><body><p>no head</p></body></html>',
    "<!doctype html><p>only a doctype</p>",
    "<p>a fragment</p>",
    "<!DOCTYPE html><HTML><HEAD><title>B</title></HEAD><BODY></BODY></HTML>",
    "<!-- an old <head> --><!doctype html><html><head><title>C</title></head></html>",
    '<!doctype html><script>var h = "<head>";</script><html><head><title>D</title></head></html>',
    "<template><head></head></template><html><head></head></html>",
]


@pytest.mark.parametrize(
    "system", [SYSTEM, {"colors": {"ink": "#111111"}}, None], ids=["surface", "no-surface", "none"]
)
@pytest.mark.parametrize(
    "page",
    PAGES,
    ids=["head", "html-only", "doctype-only", "fragment", "capitals", "comment", "script-string", "template"],
)
def test_the_page_gets_what_the_checker_gives_it(checker, page, system):
    """The same `<style>`, page ground included, at the same place in the page.

    The canvas serves a plain page the way the checker renders it, so the screenshot Kith judges
    a screen by is the screen on the canvas: Kith's dark ground and light text unless the system
    names a surface, and the system's variables.
    """
    assert design_parts.with_tokens(page, system) == checker._with_tokens(page, system)


def test_a_head_the_parser_would_not_read_is_skipped():
    page = '<!doctype html><script>var h = "<head>";</script><html><head><title>D</title></head></html>'
    out = design_parts.with_tokens(page, None)
    assert 'var h = "<head>";' in out
    assert out.index("<style>") > out.index("<html><head>")


def test_the_block_is_the_checkers_style(checker):
    served = design_parts.token_block(SYSTEM)
    assert served == checker._with_tokens("", SYSTEM)
    assert "--ds-ink:#111111;" in served
    assert "html{background:var(--kith-bg)} body{margin:0;color:var(--kith-text)}" in served
    assert served.endswith("html{background:#fafafa}</style>")


def test_no_system_is_still_kiths_palette():
    block = design_parts.token_block(None)
    assert "--kith-bg:#1a1713;" in block
    assert "html{background:var(--kith-bg)}" in block
    assert "--ds-" not in block
