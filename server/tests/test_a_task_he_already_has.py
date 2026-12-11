"""A setting nothing reads says so, rather than sitting in the file looking live.

This file was about the duplicate-task check — `domain/stall`, which compared a new board task's
goal with the ones already filed by word overlap. It went with the board on 2026-12-06, and with
it the `prose_match` knob that tuned it. What is left is the half that was never about tasks: a
key in the settings file that no knob declares is dropped and reported, which is also what
happens to a `prose_match` left in a file written before the board went.
"""

from __future__ import annotations


class TestASettingThatDoesNothingSaysSo:
    """The reason two dead keys survived in a real settings file for months.

    `min_gap` and `task_tick_cap` were left behind when the tick loop was removed. Nothing read
    them, and the Advanced screen could not show them either — it is drawn from the declared
    knobs, so a key that is not one is invisible there. The only way to find them was to read the
    file and then grep the tree for each key by hand.
    """

    def test_a_key_nothing_reads_is_dropped_and_reported(self, tmp_path, capsys):
        import json

        from kith.services import tuning

        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"background_turns": 12, "task_tick_cap": 50, "min_gap": 5.0}))
        tuning.use_file(settings)
        try:
            assert tuning.value("background_turns") == 12
            said = capsys.readouterr().out
            assert "task_tick_cap" in said and "min_gap" in said
            assert "nothing reads" in said
        finally:
            tuning.use_file(None)

    def test_a_declared_key_is_left_alone(self, tmp_path, capsys):
        import json

        from kith.services import tuning

        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"background_turns": 12}))
        tuning.use_file(settings)
        try:
            assert tuning.value("background_turns") == 12
            assert "nothing reads" not in capsys.readouterr().out
        finally:
            tuning.use_file(None)

    def test_the_duplicate_task_check_s_knob_is_one_of_them_now(self, tmp_path, capsys):
        """`prose_match` tuned the duplicate-task check, which went with the board. A file saved
        while it was on the Advanced screen still has it."""
        import json

        from kith.domain.tuning import BY_KEY
        from kith.services import tuning

        assert "prose_match" not in BY_KEY
        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"background_turns": 12, "prose_match": 0.6}))
        tuning.use_file(settings)
        try:
            assert tuning.value("background_turns") == 12
            said = capsys.readouterr().out
            assert "prose_match" in said and "nothing reads" in said
        finally:
            tuning.use_file(None)
