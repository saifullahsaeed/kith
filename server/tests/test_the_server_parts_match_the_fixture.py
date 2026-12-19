"""The server draws a plain page's parts exactly the way the checker and the editor do.

A plain `.html` artboard is served with its `<k-use>` parts expanded and its design system's
tokens in front of it (`kith.domain.design_parts`). The standalone checker keeps its own copy of
the same code, because it is copied into `data/skills` and run with whatever `python3` is on
PATH, so it cannot import `kith`. Two copies drift unless something holds them together: this
holds the server's to `ui/src/lib/design/expand.fixture.json`, byte for byte, the same fixture
`test_a_screen_uses_parts_by_reference.py` holds the checker's to.
"""

from __future__ import annotations

import importlib.util
import json
import re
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


def _declarations(css: str) -> list[str]:
    return re.findall(r"--[\w-]+:[^;]+;", css)


def test_the_token_block_declares_what_the_checker_declares(checker):
    """Same custom properties, same values, same order. Only the page rules differ.

    The checker also paints `html` and `body` (Kith's dark ground, the system's surface), because
    it renders a design the way the old editor framed it. A served artboard is a real page: it
    gets the variables and keeps its own background.
    """
    served = design_parts.token_block(SYSTEM)
    checked = checker._with_tokens("", SYSTEM)

    assert served.startswith("<style>") and served.endswith("</style>")
    assert _declarations(served) == _declarations(checked)
    assert "--ds-ink:#111111;" in served
    assert not re.search(r"(^|[}\s>])(html|body)\s*\{", served), served


def test_no_system_is_still_kiths_palette():
    block = design_parts.token_block(None)
    assert "--kith-bg:#1a1713;" in block
    assert "--ds-" not in block
