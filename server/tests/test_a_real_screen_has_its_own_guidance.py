"""What makes a screen good is written for real screens, in one place, and reaches every install.

2026-12-22: three agents built a product's new admin screens. The skill about screens was 4,600
words on drawing mock-ups for a canvas, so none of them opened it, and one put raw fields straight
into a card that draws no padding of its own. The page went live with its text against the edge.

So the judgment half is a short skill of its own, for somebody about to edit a real screen, and the
mock-up skill points at it. These pin what was wrong with the old shape: too long, about the wrong
thing, and one half of it hidden behind the other.
"""

from __future__ import annotations

import re
import shutil

import pytest

from kith import settings
from kith.infra import seed
from kith.services import skills

SHIPPED = settings.SERVER_ROOT / "skills"
REAL = SHIPPED / "building-a-screen" / "SKILL.md"
MOCKUP = SHIPPED / "designing-a-screen" / "SKILL.md"


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


class TestTheSkillForARealScreen:
    def test_it_is_short_enough_to_arrive_with_a_file(self):
        """It is attached to a read nobody asked to make longer, so its length is the price."""
        assert len(REAL.read_text().split()) < 900

    @pytest.mark.parametrize(
        "said",
        [
            r"own parts",  # reuse before inventing
            r"draws? no padding",  # what a card expects inside it: the failure that shipped
            r"never touches the edge",
            r"question someone has",  # neither decoration nor bareness
            r"longest name",
            r"\bempty\b",
            r"\bloading\b",
            r"\berror\b",
            r"\bphone\b.*\bdesktop\b",  # both widths
            r"worst thing",  # look, then fix something
        ],
    )
    def test_it_says_what_a_real_screen_needs(self, said):
        assert re.search(said, REAL.read_text(), re.I | re.S), f"nothing about {said!r}"

    def test_it_is_not_about_the_canvas(self):
        text = REAL.read_text()
        for word in ("artboard", ".dc.html", "sticky", "check_design"):
            assert word not in text, f"{word!r} belongs to the mock-up skill"


class TestNothingIsKeptTwice:
    def test_no_sentence_is_in_both(self):
        """Two copies drift, and the one that is corrected is never the one being read."""

        def runs(text: str) -> set[tuple[str, ...]]:
            words = _words(skills.split_frontmatter(text)[1])
            return {tuple(words[at : at + 8]) for at in range(len(words) - 7)}

        both = runs(REAL.read_text()) & runs(MOCKUP.read_text())
        assert not both, f"in both skills: {[' '.join(one) for one in sorted(both)[:3]]}"

    def test_the_mockup_skill_sends_him_there_before_the_plan(self):
        text = MOCKUP.read_text()
        assert "`building-a-screen`" in text
        assert text.index("`building-a-screen`") < text.index("## The plan comes before the file")

    def test_the_mockup_skill_no_longer_points_at_sections_that_left(self):
        text = MOCKUP.read_text()
        for gone in ("two halves", "section below on what makes", "## What makes a screen look designed"):
            assert gone not in text


class TestItReachesAnInstallThatIsAlreadyThere:
    def test_a_machine_seeded_by_the_last_release_gets_it(self, tmp_path, monkeypatch):
        """A skill only new installs receive is a skill for nobody who had the problem.

        Built the way a real machine is: the folder a release seeded, its manifest beside it, and
        no trace of the new skill anywhere, which must read as "new" and not "they removed it".
        """
        # What releases carried, up to the one before it: later ones record it, as they should.
        carried = {key: one for key, one in seed.released().items() if "building-a-screen" not in key}
        monkeypatch.setattr(seed, "released", lambda: carried)
        live = tmp_path / "data" / "skills"
        before = tmp_path / "last-release"
        shutil.copytree(SHIPPED, before, ignore=shutil.ignore_patterns("building-a-screen", "__pycache__"))
        seed.sync("skills", before, live)
        assert not (live / "building-a-screen").exists()

        seed.sync("skills", SHIPPED, live)

        assert (live / "building-a-screen" / "SKILL.md").read_bytes() == REAL.read_bytes()
