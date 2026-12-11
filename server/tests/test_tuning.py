"""Every knob, and the rules about changing one.

The point of these is that the registry stays honest as it grows: a knob whose help
text doesn't say what goes wrong, or whose default sits outside its own bounds, is
worse than no knob — someone will set it and get a surprise.
"""

from __future__ import annotations

import re

import pytest

from kith.domain.tuning import GROUPS, TUNABLES, for_key
from kith.services import tuning


class TestRegistry:
    """Properties every entry has to hold, checked across all of them at once."""

    def test_keys_and_env_names_are_unique(self):
        keys = [knob.key for knob in TUNABLES]
        envs = [knob.env for knob in TUNABLES]
        assert len(keys) == len(set(keys))
        assert len(envs) == len(set(envs))

    @pytest.mark.parametrize("knob", TUNABLES, ids=lambda k: k.key)
    def test_every_default_is_within_its_own_bounds(self, knob):
        # A default outside its bounds means the first save silently changes the value
        # someone was already running with.
        assert knob.coerce(knob.default) == knob.default

    @pytest.mark.parametrize("knob", TUNABLES, ids=lambda k: k.key)
    def test_every_knob_belongs_to_a_real_group(self, knob):
        assert knob.group in {group.key for group in GROUPS}

    @pytest.mark.parametrize("knob", TUNABLES, ids=lambda k: k.key)
    def test_help_is_an_explanation_not_a_label(self, knob):
        """Long enough to have said something, which is all a test can honestly check.

        Two earlier versions of this tried to verify that the text names a consequence
        — first by looking for words like "too", then by counting sentences. Both
        failed on help that explained itself perfectly well in a single sentence with
        a clause, so both were grading form. Whether the prose is any good is a review
        question, not an assertion.
        """
        assert len(knob.help) > 60, f"{knob.key}: help has to explain, not label"

    @pytest.mark.parametrize("knob", TUNABLES, ids=lambda k: k.key)
    def test_numbers_are_bounded_at_both_ends(self, knob):
        if knob.kind in ("int", "float"):
            assert knob.minimum is not None and knob.maximum is not None
            assert knob.minimum < knob.maximum

    def test_every_group_has_at_least_one_knob(self):
        used = {knob.group for knob in TUNABLES}
        assert {group.key for group in GROUPS} == used


class TestCoercion:
    def test_out_of_range_clamps_rather_than_refusing(self):
        rounds = for_key("background_turns")
        assert rounds.coerce(0) == rounds.minimum
        assert rounds.coerce(10_000) == rounds.maximum

    def test_a_float_knob_keeps_its_fraction(self):
        assert for_key("max_prompt_price").coerce("0.45") == 0.45

    def test_an_int_knob_takes_a_numeric_string(self):
        assert for_key("background_turns").coerce("12") == 12
        assert for_key("background_turns").coerce(12.7) == 12

    def test_nonsense_is_refused_with_the_label(self):
        with pytest.raises(ValueError, match="Agent turns at once"):
            for_key("background_turns").coerce("soon")

    def test_text_is_trimmed(self):
        assert for_key("timezone").coerce("  Asia/Riyadh ") == "Asia/Riyadh"

    def test_an_unknown_key_names_itself(self):
        with pytest.raises(ValueError, match="mystery"):
            for_key("mystery")


class TestResolution:
    def test_an_untouched_knob_reads_its_default(self):
        assert tuning.value("background_turns") == for_key("background_turns").default

    def test_a_saved_value_wins_over_the_default(self):
        tuning.apply({"background_turns": 12})
        assert tuning.value("background_turns") == 12

    def test_the_environment_wins_over_a_saved_value(self, monkeypatch):
        tuning.apply({"background_turns": 12})
        monkeypatch.setenv("KITH_BACKGROUND_TURNS", "7")
        tuning.reload()
        # An operator who exported this expects it to hold, and expects the UI to say
        # so rather than appearing to accept an edit that never applies.
        assert tuning.value("background_turns") == 7
        assert tuning.overridden_by_env(for_key("background_turns"))

    def test_a_typo_in_the_environment_falls_back_rather_than_crashing(self, monkeypatch):
        monkeypatch.setenv("KITH_BACKGROUND_TURNS", "quite a few")
        tuning.reload()
        assert tuning.value("background_turns") == for_key("background_turns").default

    def test_a_saved_value_is_clamped_on_the_way_out_too(self, tmp_path):
        # Written before a bound was tightened, or by hand. It must not escape the
        # range the code is written to expect — and "by hand" is now the ordinary case,
        # because the file is a thing people are invited to edit.
        import json

        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"background_turns": 99_999}))
        tuning.use_file(path)
        assert tuning.value("background_turns") == for_key("background_turns").maximum


class TestWriting:
    def test_saving_takes_effect_without_a_restart(self):
        # Was idle_interval, which no longer exists: it was the 600-second backoff for
        # roaming over an empty board, and roaming is gone. min_gap is the same kind of knob
        # — a live-read number the loop consults every second — so it tests the same thing.
        before = tuning.value("history_keep_recent")
        tuning.apply({"history_keep_recent": 7})
        # The whole reason these are read live rather than snapshotted at import.
        assert tuning.value("history_keep_recent") == 7 != before

    def test_a_batch_saves_together(self):
        tuning.apply({"background_turns": 60, "history_keep_recent": 8})
        assert (tuning.value("background_turns"), tuning.value("history_keep_recent")) == (60, 8)

    def test_an_unknown_key_is_refused_and_nothing_is_written(self):
        with pytest.raises(ValueError, match="mystery"):
            tuning.apply({"background_turns": 33, "mystery": 1})
        assert tuning.value("background_turns") == for_key("background_turns").default

    def test_reset_returns_to_the_declared_default(self):
        tuning.apply({"background_turns": 12})
        tuning.reset(["background_turns"])
        assert tuning.value("background_turns") == for_key("background_turns").default

    def test_reset_removes_the_key_rather_than_storing_the_default(self, isolated_tuning):
        """So "default" keeps meaning whatever the code says today.

        A stored copy would freeze this version's number and quietly diverge the next
        time a default is reconsidered. It is also what keeps the file readable: what is
        in it is what somebody chose, not a dump of all thirty-one knobs.
        """
        import json

        tuning.apply({"background_turns": 12})
        tuning.reset(["background_turns"])
        assert "background_turns" not in json.loads(isolated_tuning.read_text())

    def test_reset_with_no_argument_clears_everything(self):
        tuning.apply({"background_turns": 12, "history_keep_recent": 9.0})
        tuning.reset()
        assert tuning.value("background_turns") == for_key("background_turns").default
        assert tuning.value("history_keep_recent") == for_key("history_keep_recent").default


class TestSnapshot:
    def test_it_carries_the_declarations_so_the_ui_needs_no_copy(self):
        groups = tuning.snapshot()["groups"]
        assert [g["key"] for g in groups] == [g.key for g in GROUPS]
        knob = next(s for g in groups for s in g["settings"] if s["key"] == "background_turns")
        for field in ("label", "help", "default", "min", "max", "unit", "value", "isDefault"):
            assert field in knob

    def test_it_marks_what_has_been_changed(self):
        tuning.apply({"background_turns": 12})
        knob = next(
            s for g in tuning.snapshot()["groups"] for s in g["settings"] if s["key"] == "background_turns"
        )
        assert knob["value"] == 12
        assert knob["isDefault"] is False

    def test_paths_are_reported_but_not_offered_as_settings(self):
        snapshot = tuning.snapshot()
        assert snapshot["paths"], "someone has to be able to find their data"
        editable = {s["key"] for g in snapshot["groups"] for s in g["settings"]}
        # The databases are already open by the time anyone could change this, so an
        # editable field would be a lie.
        assert "data_dir" not in editable


class TestBooleans:
    def test_a_switch_reads_a_real_boolean(self):
        knob = for_key("require_provider_parameters")
        assert knob.coerce(True) is True
        assert knob.coerce(False) is False

    @pytest.mark.parametrize("raw", ["1", "true", "TRUE", "yes", "on"])
    def test_the_environment_can_only_send_strings(self, raw):
        assert for_key("require_provider_parameters").coerce(raw) is True

    @pytest.mark.parametrize("raw", ["0", "false", "no", "off", ""])
    def test_and_the_off_spellings(self, raw):
        assert for_key("require_provider_parameters").coerce(raw) is False

    def test_it_defaults_to_on(self):
        # The behaviour it prevents is the one that was actually observed.
        assert tuning.value("require_provider_parameters") is True


class TestAKnobWithAFixedSetOfAnswers:
    """A free-text box for a setting with three legal values is a spelling test.

    And the failure was silent: OpenRouter ignores an unknown `sort`, so `prefer_provider_by`
    saved as "pirce", displayed back exactly as typed, and did nothing at all — a setting that
    looks applied and is not. Refusing is right here, unlike the numeric knobs, which clamp: a
    number out of range has a nearest legal value that is obviously what was meant, and a
    misspelt word does not.
    """

    def test_a_legal_value_passes(self):
        assert for_key("prefer_provider_by").coerce("throughput") == "throughput"

    def test_an_illegal_value_is_refused_rather_than_ignored(self):
        with pytest.raises(ValueError) as raised:
            for_key("prefer_provider_by").coerce("pirce")
        # The message has to list what *is* allowed; "invalid" sends someone to the source.
        assert "price" in str(raised.value)
        assert "pirce" in str(raised.value)

    def test_blank_is_legal_where_blank_means_something(self):
        # "Leave it to OpenRouter's own balancing" is a real answer, and omitting it from the
        # list would make it unreachable from the interface.
        assert for_key("prefer_provider_by").coerce("") == ""

    def test_blank_is_refused_where_it_means_nothing(self):
        with pytest.raises(ValueError):
            for_key("search_engine").coerce("")

    def test_surrounding_space_is_forgiven(self):
        assert for_key("search_engine").coerce("  native  ") == "native"

    @pytest.mark.parametrize("knob", [k for k in TUNABLES if k.choices], ids=lambda k: k.key)
    def test_choices_only_ever_sit_on_a_text_knob(self, knob):
        # A number with an enum is a number with the wrong `kind`, and the interface would
        # render a select full of digits.
        assert knob.kind == "text"

    @pytest.mark.parametrize("knob", [k for k in TUNABLES if k.choices], ids=lambda k: k.key)
    def test_the_default_is_one_of_them(self, knob):
        # Otherwise the first save refuses the value the person was already running with.
        assert knob.default in knob.choices

    def test_they_reach_the_interface(self):
        # The whole point — the client renders a select from this, and falls back to a free-text
        # box when it is absent, which is what an older server sends.
        assert for_key("prefer_provider_by").public()["choices"] == [
            "price",
            "throughput",
            "latency",
            "",
        ]

    def test_a_free_text_knob_says_so_with_an_empty_list(self):
        # Not `None`: the client reads `.length`, and a missing key took the settings page down
        # once already.
        assert for_key("ollama_host").public()["choices"] == []


#: Tunables where a shared, cross-mode "turn" is accurate rather than a labelling drift — see
#: `TestOneWordPerConcept`. Module-level because a class body's decorators run before the class
#: object exists, so `TestOneWordPerConcept._SHARED_TURN_OK` is not yet reachable from inside its
#: own `@pytest.mark.parametrize` calls. Checked by key so adding a new shared tunable requires a
#: deliberate choice here, not a silent pass.
_SHARED_TURN_OK = {"live_tool_chars", "mcp_call_timeout"}


class TestOneWordPerConcept:
    """One concept, one name — checked so a future entry cannot drift.

    The settings page used to say "turn" and "chat message" for the same thing depending which
    tunable you were reading (`background_turns` said "Tool rounds per **turn**", right next to
    `history_keep_recent` saying "Recent messages kept verbatim" — the label and its own help
    text disagreeing inside one entry). It also used "tick" and "step" for the unattended unit,
    and that whole second unit is now gone.

    So the rule inverted. There used to be two units needing two words kept apart, with "turn"
    reserved as the umbrella for the few knobs that genuinely spanned both. There is one unit
    now, and "turn" is its name — what has to be caught is a knob still describing a mode that
    does not exist.
    """

    #: `tick`/`step` as a noun for a unit of unattended work. Nothing runs unattended, so a
    #: knob still using either word is describing a mode that was removed. Excludes the
    #: checkbox sense ("ticked off") and the ordinary sense of a step in a procedure.
    _GONE = re.compile(r"\bticks?\b(?!\s+off)|\bunattended\b|\broam", re.I)

    @pytest.mark.parametrize("knob", TUNABLES, ids=lambda k: k.key)
    def test_no_label_describes_a_mode_that_is_gone(self, knob):
        assert not self._GONE.search(knob.label), (
            f"{knob.key}: label {knob.label!r} describes unattended work, which no longer exists"
        )

    @pytest.mark.parametrize("knob", TUNABLES, ids=lambda k: k.key)
    def test_no_help_text_describes_a_mode_that_is_gone(self, knob):
        assert not self._GONE.search(knob.help), (
            f"{knob.key}: help text describes unattended work, which no longer exists:\n{knob.help}"
        )

    def test_the_group_blurbs_agree_too(self):
        for group in GROUPS:
            text = f"{group.label} {group.blurb}"
            assert not self._GONE.search(text), f"{group.key}: {text!r} describes work that is gone"


class TestTheSettingsPageDoesNotWaitForFolderSizes:
    """`GET /api/tuning` walked the whole workspace to size it, on every load: 2–4.6 s on a real
    machine. Sizes are measured in the background now and shown from the next open."""

    def test_the_first_snapshot_does_not_walk_the_folders(self, monkeypatch):
        import threading as _threading

        from kith.services import tuning

        walked = _threading.Event()
        release = _threading.Event()

        def slow(path):
            walked.set()
            release.wait(timeout=5)
            return 123

        monkeypatch.setattr(tuning, "_SIZES", {})
        monkeypatch.setattr(tuning, "_MEASURING", set())
        monkeypatch.setattr(tuning, "_folder_size", slow)
        try:
            listed = tuning.snapshot()["paths"]
            assert all("bytes" not in one for one in listed if one["label"] == "His folder")
        finally:
            release.set()

    def test_a_size_once_measured_is_shown(self, monkeypatch, tmp_path):
        from kith.services import tuning

        monkeypatch.setattr(tuning, "_SIZES", {})
        monkeypatch.setattr(tuning, "_MEASURING", set())
        (tmp_path / "a.txt").write_text("hello")
        tuning._measure(tmp_path)
        assert tuning._size_of(tmp_path) == {"bytes": 5}
