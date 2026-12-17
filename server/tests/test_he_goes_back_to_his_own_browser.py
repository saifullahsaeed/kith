"""He uses the Browser tab whenever there is one, and says so to himself at the moment he does not.

On 2026-12-17 the app was shut by accident for half an hour. The browser tool said there was no
window, he started a headless Chrome and wrote scripts for it, and with the window open again he
started another one — "why wont you use your own browser". The refusal never said the tab comes
back, the skill said not to retry it, and nothing at the shell said a browser was open. The same
day most of the agents he started were told to keep off "the shared tab", which is not shared.
"""

from __future__ import annotations

import pytest

from kith import settings
from kith.infra import renderer
from kith.services import agents
from kith.tools import browser as browser_tool
from kith.tools import code, computer
from kith.tools.registry import require

CHROME = (
    '"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new '
    "--remote-debugging-port=9333 --user-data-dir=/tmp/x about:blank"
)


@pytest.fixture
def window(monkeypatch):
    def set_to(is_open: bool) -> None:
        monkeypatch.setattr(renderer, "available", lambda: is_open)

    set_to(True)
    return set_to


class TestWithNoWindow:
    def test_the_refusal_says_the_tab_comes_back_and_to_try_it_first(self, monkeypatch, tmp_path):
        monkeypatch.setattr(renderer, "browse", lambda *a, **k: None)
        said = browser_tool.browser(tmp_path, {"act": "read"})["error"]
        assert "No window is open" in said
        assert "reopened" in said and "call `browser` first again" in said

    def test_starting_another_browser_is_not_remarked_on(self, window):
        window(False)
        assert browser_tool.instead_of(CHROME) == ""


class TestWithOne:
    @pytest.mark.parametrize(
        "command",
        [
            CHROME,
            "chromium --headless --screenshot=/tmp/a.png http://localhost:3000",
            "node -e \"require('playwright').chromium.launch({headless:true})\"",
            "cat > shot.mjs <<'EOF'\nconst b = await puppeteer.launch()\nEOF",
        ],
    )
    def test_a_browser_of_his_own_is_pointed_back_to_the_tab(self, window, command):
        assert "Browser tab is open" in browser_tool.instead_of(command)

    @pytest.mark.parametrize(
        "command",
        [
            "godot --headless --path . --quit",
            "npx playwright test",
            "open -a 'Google Chrome' http://localhost:3000",
            "ls /Applications | grep -i chrome",
            "pgrep -fl chrome; godot --headless",
        ],
    )
    def test_other_commands_are_left_alone(self, window, command):
        assert browser_tool.instead_of(command) == ""

    def test_the_shell_says_it_beside_the_output(self, window, monkeypatch):
        class Ran:
            exit_code, output, running = 0, "ok", None

        monkeypatch.setattr(computer.sandbox, "run_command", lambda command: Ran())
        out = computer._shell(CHROME)
        assert out["exitCode"] == 0 and "Browser tab is open" in out["note"]
        assert "note" not in computer._shell("ls")

    def test_so_does_one_started_in_the_background(self, window, monkeypatch, tmp_path):
        monkeypatch.setattr(
            code.process_service.processes, "start", lambda command, name: {"name": name, "started": True}
        )
        out = code.start_process(tmp_path, {"command": CHROME, "name": "chrome"})
        assert out["started"] and "Browser tab is open" in out["note"]


class TestInAnAgent:
    """Nobody is watching an agent, and one told to use "fresh isolated Playwright contexts" spent
    its first steps searching the disk for an install."""

    @pytest.fixture(autouse=True)
    def agent(self, window, monkeypatch, tmp_path):
        monkeypatch.setattr(browser_tool, "_KITH_PLAYWRIGHT", tmp_path)
        row = {"parent_id": "the-chat", "agent_access": ""}
        monkeypatch.setattr(browser_tool.session_context, "current", lambda: "an-agent")
        monkeypatch.setattr(agents, "row", lambda conversation_id: row if conversation_id else None)
        return row

    @pytest.mark.parametrize(
        "command",
        [
            CHROME,
            "ls node_modules | grep -i playwright; cat package.json",
            "find ~ -maxdepth 5 -type d -name playwright",
            "npx playwright install chromium",
            "ls ~/Library/Caches/ms-playwright",
        ],
    )
    def test_it_is_told_where_the_playwright_is(self, command):
        said = browser_tool.instead_of(command)
        assert "act `playwright`" in said and "newContext" in said
        assert "cannot see" not in said

    def test_nothing_is_promised_where_kith_has_none_of_its_own(self, monkeypatch, tmp_path):
        monkeypatch.setattr(browser_tool, "_KITH_PLAYWRIGHT", tmp_path / "missing")
        assert browser_tool.instead_of("npx playwright install chromium") == ""

    def test_one_that_may_only_read_is_not_sent_to_a_tool_it_is_refused(self, agent):
        agent["agent_access"] = agents.READ
        assert browser_tool.instead_of("npx playwright install chromium") == ""

    @pytest.mark.parametrize("command", ["npx playwright test", "ls", "git log --oneline"])
    def test_other_commands_are_left_alone(self, command):
        assert browser_tool.instead_of(command) == ""


def test_the_tool_and_the_skill_say_each_agent_has_its_own_tabs():
    described = require("browser").description
    assert "Each agent has its own tabs" in described
    skill = (settings.BUNDLED_SKILLS_DIR / "driving-a-browser" / "SKILL.md").read_text()
    assert "do not retry it" not in skill
    assert "so does every agent" in skill
