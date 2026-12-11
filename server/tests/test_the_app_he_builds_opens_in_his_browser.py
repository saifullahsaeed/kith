"""A dev server he starts opens in his Browser tab, and a UI edit nobody can see says so.

Measured on 2026-12-07 over his transcripts since Oct 28: of 100 turns that edited a UI file,
41 looked at the result in the browser — 49 of 83 when a dev server was running. The research
the same day ranked "the harness owns the preview" second among what makes an agent check its own
UI work (Claude's desktop app opens its browser pane when a dev server starts). What makes it
structural here is the edit's own answer: `after_edit` says what the page did with an edit, but
only while a tab shows the app — so the start of the server is where the tab gets opened.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kith.engine.run import processes as process_service
from kith.infra import renderer
from kith.kernel import session_context
from kith.tools import browser as browser_tool


@pytest.fixture
def shell(monkeypatch) -> dict:
    """A shell with tabs, that records opens."""
    state: dict = {"tabs": [], "opened": [], "after_edit": {"reacted": ""}}

    def browse(act: str, owner: str = "", args: dict | None = None) -> dict:
        if act == "tabs":
            return {"tabs": state["tabs"]}
        if act == "open":
            state["opened"].append(args["url"])
            state["tabs"].append({"id": f"t{len(state['tabs']) + 1}", "url": args["url"]})
            return {"url": args["url"], "title": "App", "tab": state["tabs"][-1]["id"]}
        if act == "after_edit":
            return state["after_edit"]
        return {}

    monkeypatch.setattr(renderer, "browse", browse)
    monkeypatch.setattr(renderer, "available", lambda: True)
    monkeypatch.setattr(browser_tool, "_served", {})
    return state


@pytest.fixture
def server(monkeypatch) -> dict:
    """A background process whose output is what the test says."""
    proc = {"output": "", "alive": True}
    monkeypatch.setattr(process_service.processes, "full_output", lambda name: proc["output"])
    monkeypatch.setattr(process_service.processes, "elapsed", lambda name: 3.0 if proc["alive"] else None)
    monkeypatch.setattr(browser_tool, "_URL_WAIT_SECONDS", 0.6)
    return proc


@pytest.mark.parametrize(
    ("printed", "url"),
    [
        (
            "\x1b[32m  ➜  Local:   \x1b[1mhttp://localhost:\x1b[22m5173\x1b[1m/\x1b[22m\x1b[39m\n  ➜  Network: use --host",
            "http://localhost:5173/",
        ),
        ("Serving HTTP on 0.0.0.0 port 8000 (http://0.0.0.0:8000/) ...", "http://localhost:8000/"),
        (
            "   - Local:        http://localhost:3000\n   - Network:      http://192.168.1.5:3000",
            "http://localhost:3000",
        ),
        (
            "INFO:     Uvicorn running on http://127.0.0.1:8001 (Press CTRL+C to quit)",
            "http://127.0.0.1:8001",
        ),
        ("webpack compiled successfully", ""),
    ],
)
def test_the_address_a_server_prints_is_found(printed: str, url: str):
    assert browser_tool.served_url(printed) == url


def test_a_dev_server_he_starts_opens_in_his_browser(shell, server):
    with session_context.working_in("chat-1"):
        said = browser_tool.preview_server(
            "dev", {"alive": True, "command": "npm run dev", "output": "  ➜  Local:   http://localhost:5173/"}
        )

    assert shell["opened"] == ["http://localhost:5173/"]
    assert "opened in your Browser tab (t1)" in said


def test_it_waits_a_moment_for_a_server_to_say_where_it_is(shell, server):
    """The start answers 0.4s in; Vite and Next print their address a second or two later."""
    server["output"] = "VITE v6 ready in 300 ms\n  ➜  Local:   http://localhost:5173/"

    with session_context.working_in("chat-1"):
        said = browser_tool.preview_server("dev", {"alive": True, "command": "npx vite", "output": ""})

    assert shell["opened"] == ["http://localhost:5173/"]
    assert said


def test_a_tab_already_showing_it_is_not_opened_again(shell, server):
    shell["tabs"] = [{"id": "t1", "url": "http://127.0.0.1:5173/settings"}]

    with session_context.working_in("chat-1"):
        said = browser_tool.preview_server(
            "dev", {"alive": True, "command": "npm run dev", "output": "Local: http://localhost:5173/"}
        )

    assert shell["opened"] == []
    assert "already open in your Browser tab (t1)" in said


def test_nothing_is_opened_for_a_command_that_never_says_where(shell, server):
    with session_context.working_in("chat-1"):
        said = browser_tool.preview_server(
            "build", {"alive": True, "command": "npm run build -- --watch", "output": "watching"}
        )

    assert said == ""
    assert shell["opened"] == []


def test_nothing_is_opened_without_the_app(shell, server, monkeypatch):
    monkeypatch.setattr(renderer, "available", lambda: False)

    with session_context.working_in("chat-1"):
        said = browser_tool.preview_server(
            "dev", {"alive": True, "command": "npm run dev", "output": "Local: http://localhost:5173/"}
        )

    assert said == ""


def test_a_ui_edit_nobody_can_see_says_so_once_a_turn(shell, server):
    """The app's server is running and no tab shows it: the edit's answer says the page was not
    seen, once — the second UI edit in the same turn says nothing more."""
    with session_context.working_in("chat-1"):
        browser_tool._served[("chat-1", "dev")] = "http://localhost:5173/"
        with session_context.a_turn():
            first = browser_tool.after_edit([str(Path("src/App.tsx"))], 0.0)
            second = browser_tool.after_edit([str(Path("src/Nav.tsx"))], 0.0)

    assert "Not seen in the browser: http://localhost:5173/ (from `dev`)" in first
    assert second == ""


def test_a_ui_edit_on_an_app_that_is_open_says_nothing_extra(shell, server):
    shell["tabs"] = [{"id": "t1", "url": "http://localhost:5173/"}]
    with session_context.working_in("chat-1"):
        browser_tool._served[("chat-1", "dev")] = "http://localhost:5173/"
        with session_context.a_turn():
            said = browser_tool.after_edit(["src/App.tsx"], 0.0)

    assert said == ""
