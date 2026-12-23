"""A screen is judged by someone who has only its picture, and what they say can be acted on.

2026-12-22: three agents built the new screens of an admin portal. The text on one page touched the
edge of its card and a table's values started to the right of their headings. Whoever wrote a page
has read its code, knows what it is meant to be, and sees that. So `design` critique sends the
pictures and the person's words to a model with no history and no code, and gets back at most three
things: where, what is wrong, what to change.

These pin what is sent, how an answer is read however it is wrapped, that a critic who cannot be
reached never stops the work, and that the request is paid for on the record like any other.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import pytest

from kith.domain.chat import Config
from kith.infra import workspace as ws
from kith.infra.db import repositories as repo
from kith.kernel import live_turns, session_context, stopping
from kith.llm import openai_compat
from kith.services import conversations, critic, evidence, host_costs, tuning
from kith.services.activity import feed
from kith.services.turn import meter
from kith.tools import run_tool

#: One red pixel.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP4z8DwHwAFAAH/VscvDQAAAABJRU5ErkJggg=="
)

ONE = {
    "picture": 1,
    "where": 'the "Recent runs" table, the Status column',
    "wrong": "the values start about 12px to the right of their heading",
    "change": "start the values at the left edge of the heading",
    "must_fix": True,
}


def _config(**over) -> Config:
    base = {
        "model": "maker/sees",
        "num_ctx": 0,
        "num_predict": -1,
        "system": "You are Kith.",
        "think": False,
        "base_url": "http://models.invalid/v1",
        "api_key": "k",
    }
    return Config(**{**base, **over})


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch) -> Path:
    """His folder, with two pictures in it, and a model that can see."""
    here = tmp_path / "work"
    here.mkdir()
    monkeypatch.setattr(ws.paths.settings, "WORKSPACE_DIR", str(here), raising=False)
    for name in ("logs.png", "home.png"):
        (here / name).write_bytes(PNG)
    monkeypatch.setattr(critic, "default_config", _config)
    monkeypatch.setattr(critic, "model_capabilities", lambda: {"images": True})
    return here


@pytest.fixture
def chat() -> str:
    return str(conversations.start(evidence.AGENT_DB_PATH, "make the logs page")["id"])


@pytest.fixture
def answers(monkeypatch):
    """The model's side of it: what it was sent, and what it says back."""

    class Answers:
        def __init__(self):
            self.sent: list[dict] = []
            self.text = json.dumps({"worst": [ONE]})
            self.error = ""
            self.stats = {
                "model": "maker/sees",
                "provider": "host",
                "promptTokens": 3_000,
                "cachedTokens": 1_000,
                "responseTokens": 90,
                "costUsd": 0.0125,
                "finishReason": "stop",
            }

        def stream(self, messages, config, host=None, tools=None, tool_choice="auto", routing=None):
            self.sent.append({"messages": messages, "config": config, "tools": tools})
            if self.error:
                yield {"type": "error", "message": self.error}
                return
            yield {"type": "delta", "role": "reasoning", "text": '{"worst": "thinking aloud"}'}
            yield {"type": "delta", "role": "text", "text": self.text}
            yield {"type": "turn", "content": self.text, "tool_calls": [], "stats": self.stats}

    made = Answers()
    monkeypatch.setattr(openai_compat, "stream_once", made.stream)
    return made


def _asked(chat: str, db: Path, **args):
    call = {"action": "critique", "pictures": ["logs.png"], "asked": "a calm page of what ran", **args}
    with session_context.working_in(chat):
        return run_tool("design", call, db)


def _words(message: dict) -> str:
    return "\n".join(part["text"] for part in message["content"] if part["type"] == "text")


class TestWhatTheCriticIsGiven:
    def test_the_pictures_and_the_persons_words_and_nothing_he_knows(self, db, chat, answers):
        """A critic who has read the code sees what the code meant, which is the thing being checked."""
        _asked(chat, db, against=["home.png"])

        (sent,) = answers.sent
        assert sent["tools"] is None
        assert [one["role"] for one in sent["messages"]] == ["system", "user"]
        assert "You are Kith." not in json.dumps(sent["messages"])
        assert sent["config"].system == "", "the persona is not sent, so it is not claimed either"
        assert "a calm page of what ran" in _words(sent["messages"][1])

    def test_each_picture_is_named_right_before_it(self, db, chat, answers):
        _asked(chat, db, pictures=["logs.png", "home.png"])

        parts = answers.sent[0]["messages"][1]["content"]
        before = [parts[at - 1]["text"] for at, one in enumerate(parts) if one["type"] == "image_url"]
        assert [one.split(",")[0] for one in before] == ["Picture 1", "Picture 2"]
        assert "logs.png" in before[0] and "home.png" in before[1]

    def test_a_comparison_is_what_good_looks_like_and_is_not_judged(self, db, chat, answers):
        _asked(chat, db, against=["home.png"])

        parts = answers.sent[0]["messages"][1]["content"]
        before = [parts[at - 1]["text"] for at, one in enumerate(parts) if one["type"] == "image_url"]
        assert "what good looks like here" in before[1] and "home.png" in before[1]
        assert "Picture" not in before[1]

    def test_the_projects_own_rules_come_with_it(self, db, chat, answers, folder, monkeypatch):
        """Read where they are kept, with or without a palette beside them: a project can have
        written down how its screens look and never have made a design system."""
        project = folder / "portal"
        (project / ".kith" / "design").mkdir(parents=True)
        (project / ".kith" / "design" / "conventions.md").write_text("Tables are dense. No shadows.\n")
        monkeypatch.setattr(critic.sandbox, "base_dir", lambda: project)

        _asked(chat, db, pictures=[str(folder / "logs.png")])
        assert "Tables are dense. No shadows." in _words(answers.sent[0]["messages"][1])

    def test_another_products_rules_do_not(self, db, chat, answers, folder):
        """The design system falls through to his folder's when a project has none. Read that way,
        one product would be judged by another's rules."""
        kept = folder / ".kith" / "design"
        kept.mkdir(parents=True)
        (kept / "system.json").write_text(json.dumps({"colors": {"ink": "#111111"}}))
        (kept / "conventions.md").write_text("Everything is purple.\n")

        _asked(chat, db)
        assert "purple" not in json.dumps(answers.sent[0]["messages"])

    def test_too_many_pictures_are_left_out_by_name(self, db, chat, answers, folder):
        """Twenty megabytes of screenshots once timed out four turns in a row. What is not sent is
        said, so a page nobody judged is not taken for one that passed."""
        names = [f"s{at}.png" for at in range(critic.MOST_PICTURES + 1)]
        for name in names:
            (folder / name).write_bytes(PNG)

        out = _asked(chat, db, pictures=names)["result"]
        assert len([p for p in answers.sent[0]["messages"][1]["content"] if p["type"] == "image_url"]) == (
            critic.MOST_PICTURES
        )
        assert [Path(one).name for one in out["not_shown"]] == [names[-1]]

    def test_a_file_that_is_not_a_picture_is_refused_before_anything_is_sent(self, db, chat, answers, folder):
        (folder / "Logs.tsx").write_text("export const Logs = () => null;\n")
        out = _asked(chat, db, pictures=["Logs.tsx"])
        assert out["ok"] is False and "Logs.tsx" in out["error"]
        assert answers.sent == []

    @pytest.mark.parametrize("missing", ["pictures", "asked"])
    def test_it_needs_the_pictures_and_the_words(self, db, chat, answers, missing):
        out = _asked(chat, db, **{missing: ""})
        assert out["ok"] is False and f"`{missing}`" in out["error"]
        assert answers.sent == []


class TestThePrompt:
    """Pinned by what it covers and not by its wording, so it can be improved by trying it
    (`evals/critic`) without a test standing in the way."""

    @pytest.mark.parametrize(
        "fault",
        [
            "padding",
            "touch",
            "line up",
            "gap",
            "first",
            "cut off",
            "wrap",
            "empty",
            "control",
            "comparison",
        ],
    )
    def test_it_names_what_a_person_sees(self, fault):
        assert fault in critic.PROMPT.lower()

    def test_it_asks_for_a_place_and_not_for_three_faults(self):
        assert "where" in critic.PROMPT and "must_fix" in critic.PROMPT
        assert re.search(r"never .{0,40}reach three", critic.PROMPT, re.I)
        assert "nothing needs changing" in critic.PROMPT.lower()

    def test_it_does_not_ask_for_decoration(self):
        assert "decoration" in critic.PROMPT.lower()


class TestReadingTheAnswer:
    @pytest.mark.parametrize(
        "wrapped",
        [
            "{body}",
            "```json\n{body}\n```",
            "Looking at the picture, here is what I see.\n\n{body}\n\nHope that helps {{and more}}!",
            "<answer>{body}</answer>",
        ],
    )
    def test_however_it_is_wrapped(self, wrapped):
        text = wrapped.replace("{body}", json.dumps({"worst": [ONE]}, indent=2))
        (found,) = critic.read(text) or []
        assert found.where == ONE["where"] and found.change == ONE["change"] and found.must_fix

    def test_a_bare_list_and_a_trailing_comma(self):
        body = json.dumps([ONE])[:-2] + ",}]"
        assert [one.wrong for one in critic.read(body) or []] == [ONE["wrong"]]

    def test_one_broken_item_does_not_lose_the_others(self):
        body = '{"worst": [' + json.dumps(ONE) + ', {"where": "the "quoted" title", "wrong": "x"}]}'
        assert [one.wrong for one in critic.read(body) or []] == [ONE["wrong"]]

    def test_never_more_than_three(self):
        many = [{**ONE, "wrong": f"fault {at}"} for at in range(5)]
        found = critic.read(json.dumps({"worst": many})) or []
        assert [one.wrong for one in found] == ["fault 0", "fault 1", "fault 2"]

    @pytest.mark.parametrize("must", ["true", "yes", True, 1])
    def test_must_fix_however_it_is_spelled(self, must):
        assert (critic.read(json.dumps({"worst": [{**ONE, "must_fix": must}]})) or [])[0].must_fix
        assert not (critic.read(json.dumps({"worst": [{**ONE, "must_fix": "no"}]})) or [])[0].must_fix

    @pytest.mark.parametrize(
        "text", ['{"worst": []}', '```\n{"worst": []}\n```', '{"worst": null}', "Nothing needs changing."]
    )
    def test_nothing_needs_changing_is_an_answer(self, text):
        assert critic.read(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "The table is misaligned and the title is cut off.",
            '{"worst": [{"where": "the header"}]}',
            "Nothing needs changing in the header, but the table is cut off at the right.",
            '{"score": 7}',
        ],
    )
    def test_what_cannot_be_read_is_not_taken_for_a_pass(self, text):
        assert critic.read(text) is None


class TestTheVerdict:
    def test_he_is_told_where_what_and_what_to_change(self, db, chat, answers):
        out = _asked(chat, db)["result"]
        assert out["judged"] is True
        assert [(one["where"], one["change"], one["must_fix"]) for one in out["worst"]] == [
            (ONE["where"], ONE["change"], True)
        ]
        assert out["worst"][0]["picture"].endswith("logs.png")
        assert "once more" in out["next"], "a critique that asked for changes is followed by one more"

    def test_small_things_alone_are_not_followed_by_another_look(self, db, chat, answers):
        answers.text = json.dumps({"worst": [{**ONE, "must_fix": False}]})
        out = _asked(chat, db)["result"]
        assert "once more" not in out["next"] and "last look" in out["next"]

    def test_it_is_on_the_record(self, db, chat, answers, folder):
        evidence.note(chat, "edit", {"paths": ["/p/Logs.tsx", "/p/words.ts"], "lines": 80})
        evidence.note(
            chat, "look", {"url": "u", "pictures": [str(folder / "logs.png")], "files": ["/p/Logs.tsx"]}
        )
        _asked(chat, db, against=["home.png"])

        noted = evidence.last(chat, "critique")
        assert noted is not None
        assert [Path(one).name for one in noted["pictures"]] == ["logs.png"]
        assert [Path(one).name for one in noted["against"]] == ["home.png"]
        assert noted["files"] == ["/p/Logs.tsx"]
        assert ONE["where"] in noted["worst"][0] and ONE["change"] in noted["worst"][0]

    def test_nothing_needs_changing(self, db, chat, answers):
        answers.text = '{"worst": []}'
        out = _asked(chat, db)["result"]
        assert out["judged"] is True and out["worst"] == []
        noted = evidence.last(chat, "critique")
        assert noted is not None and noted["worst"] == [] and "failed" not in noted


class TestACriticThatCannotAnswer:
    """The work goes on, and what he says about it stays true: not judged, rather than passed."""

    def test_a_request_that_fails_is_said_and_is_not_an_error(self, db, chat, answers):
        answers.error = "Cloud model returned 503"
        envelope = _asked(chat, db)
        assert envelope["ok"] is True and "error" not in envelope["result"]
        assert envelope["result"]["judged"] is False and "503" in envelope["result"]["why"]
        noted = evidence.last(chat, "critique")
        assert noted is not None and noted["failed"] and noted["worst"] == []

    def test_an_answer_that_cannot_be_read_is_handed_over_as_it_came(self, db, chat, answers):
        """It was paid for, and he can read prose."""
        answers.text = "The title is cut off on the right."
        out = _asked(chat, db)["result"]
        assert out["judged"] is False and out["said"] == answers.text

    def test_an_answer_that_was_cut_off_is_not_a_verdict(self, db, chat, answers):
        answers.stats["finishReason"] = "length"
        out = _asked(chat, db)["result"]
        assert out["judged"] is False and "cut off" in out["why"]

    def test_a_bug_in_the_client_does_not_reach_him(self, db, chat, monkeypatch):
        def broken(*args, **kwargs):
            raise RuntimeError("socket went away")

        monkeypatch.setattr(openai_compat, "stream_once", broken)
        out = _asked(chat, db)["result"]
        assert out["judged"] is False and "socket went away" in out["why"]

    def test_stop_ends_it_and_leaves_nothing_on_the_record(self, db, chat, answers):
        switch = stopping.arm(chat)
        switch.set()
        try:
            out = _asked(chat, db)["result"]
        finally:
            stopping.disarm(chat, switch)
        assert out["judged"] is False
        assert evidence.last(chat, "critique") is None, "a look nobody finished is not that look"

    def test_a_model_that_cannot_see_is_not_asked(self, db, chat, answers, monkeypatch):
        monkeypatch.setattr(critic, "model_capabilities", lambda: {"images": False})
        out = _asked(chat, db)["result"]
        assert out["judged"] is False and "cannot see pictures" in out["why"]
        assert answers.sent == []


class TestWhoJudges:
    def test_the_conversations_own_model_unless_another_is_named(self, db, chat, answers):
        """The model that answered its last round: an agent, or a chat switched in the window, does
        not run on the one in settings."""
        _asked(chat, db)
        assert answers.sent[-1]["config"].model == "maker/sees"

        repo.conversations.add_usage(evidence.AGENT_DB_PATH, chat, model="maker/strong")
        _asked(chat, db)
        assert answers.sent[-1]["config"].model == "maker/strong"

        tuning.apply({"critic_model": "other/eye"})
        _asked(chat, db)
        assert answers.sent[-1]["config"].model == "other/eye"

    def test_it_does_not_think_as_hard_as_the_conversation_is_set_to(self, db, chat, answers, monkeypatch):
        """At `max` one look took one to two minutes and ten cents, and saw what `low` saw in nine
        seconds."""
        monkeypatch.setattr(critic, "default_config", lambda: _config(effort="max"))
        _asked(chat, db)
        assert answers.sent[-1]["config"].effort == "low"

    def test_a_named_critic_judges_for_a_model_that_cannot_see(self, db, chat, answers, monkeypatch):
        monkeypatch.setattr(critic, "model_capabilities", lambda: {"images": False})
        tuning.apply({"critic_model": "other/eye"})
        assert _asked(chat, db)["result"]["judged"] is True

    def test_the_setting_is_blank_and_sits_with_the_other_models(self):
        groups = {
            one["key"]: [knob["key"] for knob in one["settings"]] for one in tuning.snapshot()["groups"]
        }
        (home,) = [keys for keys in groups.values() if "critic_model" in keys]
        assert "strong_model" in home and tuning.value("critic_model") == ""


class TestWhatItCost:
    def test_it_is_counted_like_any_other_request(self, db, chat, answers, monkeypatch):
        """A request nothing counted is how the most expensive call of a long turn, the fold, went
        unseen for months."""
        billed: list[dict] = []
        monkeypatch.setattr(host_costs, "observe", billed.append)
        before = meter.usage_snapshot()
        _asked(chat, db)
        after = meter.usage_snapshot()

        assert after["calls"] == before["calls"] + 1
        assert after["costUsd"] == pytest.approx(before["costUsd"] + 0.0125)
        assert [one["provider"] for one in billed] == ["host"]
        row = repo.conversations.get(evidence.AGENT_DB_PATH, chat) or {}
        assert row["cost_usd"] == pytest.approx(0.0125) and row["tokens_total"] == 3_090
        lines = [one for one in conversations.read(chat) if one["type"] == "stats"]
        assert [(one["purpose"], one["stats"]["uncachedTokens"]) for one in lines] == [("critique", 2_000)]

    def test_the_window_counts_it_while_the_turn_is_running(self, db, chat, answers):
        """A reopened turn adds it up from the transcript. Left out of the running one, the same turn
        would cost more after a reload than it said while you watched."""
        turn = live_turns.begin(chat)
        try:
            _asked(chat, db)
            sent = [json.loads(line) for line in turn.lines]
        finally:
            live_turns.finish(turn)
        assert [(one["type"], one["purpose"], one["stats"]["costUsd"]) for one in sent] == [
            ("stats", "critique", 0.0125)
        ]

    def test_an_answer_that_could_not_be_used_was_still_paid_for(self, db, chat, answers):
        answers.text = "no idea"
        before = meter.usage_snapshot()["calls"]
        _asked(chat, db)
        assert meter.usage_snapshot()["calls"] == before + 1

    def test_past_the_spending_limit_it_stops_the_turn(self, db, chat, answers, monkeypatch):
        """The limit says so once and never again, so a caller that does not act on it has switched
        the only brake on a turn off."""
        monkeypatch.setattr(feed, "charge_session", lambda *args: True)
        switch = stopping.arm(chat)
        try:
            out = _asked(chat, db)["result"]
        finally:
            stopping.disarm(chat, switch)
        assert switch.is_set()
        assert out["judged"] is True, "the answer that was paid for is still handed over"

    def test_the_words_beside_the_call_are_still_replayed(self, db, chat):
        """Its cost is written while the call is still running, between the call and its answer. Read
        as a round of his, it took the sentence he said beside the call out of every later request."""
        conversations.record_event(chat, "message", {"role": "user", "content": "build it"})
        conversations.record_event(chat, "said", {"text": "Now a fresh look."})
        conversations.record_event(chat, "stats", {"stats": {"promptTokens": 9}})
        conversations.record_event(chat, "tool_call", {"id": "c1", "name": "design", "arguments": {}})
        critic.charge(chat, {"promptTokens": 5, "model": "other/eye"})
        conversations.record_event(chat, "tool_result", {"id": "c1", "name": "design", "result": {}})

        (calling,) = [one for one in conversations.full_messages(chat) if one.get("tool_calls")]
        assert calling["content"] == "Now a fresh look."

    def test_the_last_round_on_the_meter_is_still_his(self, db, chat):
        from kith.services.turn import report

        conversations.record_event(chat, "stats", {"stats": {"model": "maker/sees", "promptTokens": 9}})
        critic.charge(chat, {"promptTokens": 5, "model": "other/eye"})
        last = report._last_round(chat)
        assert last is not None and last["model"] == "maker/sees"


def test_what_goes_over_the_wire_has_no_tools_and_no_persona(db, chat, monkeypatch):
    """Through the real client: nothing between here and the provider adds either back."""
    posted: list[dict] = []

    class Answered:
        status_code = 200
        encoding = "utf-8"

        def iter_lines(self, decode_unicode=True):
            said = json.dumps({"choices": [{"delta": {"content": '{"worst": []}'}, "finish_reason": "stop"}]})
            return iter([f"data: {said}", "data: [DONE]"])

        def close(self):
            pass

    def post(url, payload, headers):
        posted.append(payload)
        return Answered()

    monkeypatch.setattr(openai_compat, "_post", post)
    assert _asked(chat, db)["result"]["judged"] is True

    (payload,) = posted
    assert "tools" not in payload and "You are Kith." not in json.dumps(payload)
    assert payload["messages"][1]["content"][-1]["type"] == "text"
