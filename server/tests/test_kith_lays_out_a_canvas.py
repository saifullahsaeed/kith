"""Kith lays a canvas out by naming what goes on it; the placement is the server's job.

The canvas index is plain data, so every layout operation is a pure function on it. These pin the
rules a model relies on without measuring anything: frames in a row are 80px apart, the next row
starts 500px below the tallest frame above, a title sits 223px over its row, nothing overlaps, and
a mistake comes back as a sentence he can act on.
"""

from __future__ import annotations

import pytest

from kith.services import canvas_layout as layout


def fresh(**over) -> dict:
    index = {
        "v": 3,
        "title": "Portal",
        "launch": {"view": "canvas"},
        "pages": [],
        "boards": {},
        "order": [],
        "notes": {},
        "project": None,
    }
    index.update(over)
    return index


def desktop(name: str, **extra) -> dict:
    return {"file": name, "title": name, "size": "desktop", **extra}


def rect(board: dict) -> tuple[int, int, int, int]:
    return board["x"], board["y"], board["x"] + board["w"], board["y"] + board["h"]


def overlaps(a: dict, b: dict) -> bool:
    ax0, ay0, ax1, ay1 = rect(a)
    bx0, by0, bx1, by1 = rect(b)
    return ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1


def assert_nothing_overlaps(index: dict) -> None:
    """No two frames intersect, and no sticky sits on a frame (titles sit above their rows)."""
    boards = list(index["boards"].items())
    for i, (name, one) in enumerate(boards):
        for other_name, other in boards[i + 1 :]:
            assert not overlaps(one, other), (name, other_name)
    for note_id, note in index["notes"].items():
        w, h = layout.STICKY_SIZE if note.get("kind") != "title1" else layout.TITLE_SIZE
        box = {"x": note["x"], "y": note["y"], "w": note.get("w", w), "h": h}
        for name, board in boards:
            assert not overlaps(box, board), (note_id, name)


def test_three_artboards_fill_a_row(tmp_path):
    index, _ = layout.add(
        fresh(), [desktop("a.dc.html"), desktop("b.dc.html"), desktop("c.dc.html")], tmp_path
    )

    boards = index["boards"]
    assert [boards[f]["x"] for f in ("a.dc.html", "b.dc.html", "c.dc.html")] == [0, 1520, 3040]
    assert len({b["y"] for b in boards.values()}) == 1
    assert index["order"] == ["a.dc.html", "b.dc.html", "c.dc.html"]
    assert boards["a.dc.html"]["w"] == 1440 and boards["a.dc.html"]["h"] == 900


def test_one_artboard_per_call_still_makes_one_row(tmp_path):
    index = fresh()
    for name in ("a.dc.html", "b.dc.html", "c.dc.html"):
        index, _ = layout.add(index, [desktop(name)], tmp_path)

    boards = index["boards"]
    assert [boards[f]["x"] for f in ("a.dc.html", "b.dc.html", "c.dc.html")] == [0, 1520, 3040]
    assert len({b["y"] for b in boards.values()}) == 1


def test_a_title_on_an_empty_page_sits_at_zero_with_its_row_below_it(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "Flow"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)

    assert (index["notes"]["t1"]["x"], index["notes"]["t1"]["y"]) == (0, 0)
    assert (index["boards"]["a.dc.html"]["x"], index["boards"]["a.dc.html"]["y"]) == (0, 223)


def test_a_title_starts_a_second_row_with_room_for_itself(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html", size="mobile"), desktop("b.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "t2", "kind": "title1", "text": "Second flow"}])
    index, _ = layout.add(index, [desktop("c.dc.html")], tmp_path)
    index, _ = layout.add(index, [desktop("d.dc.html")], tmp_path)

    first = index["boards"]["a.dc.html"], index["boards"]["b.dc.html"]
    c, d = index["boards"]["c.dc.html"], index["boards"]["d.dc.html"]
    tallest_bottom = max(b["y"] + b["h"] for b in first)
    assert c["y"] == tallest_bottom + 500
    assert index["notes"]["t2"]["y"] == c["y"] - 223
    assert index["notes"]["t2"]["x"] == c["x"] == 0
    assert d["y"] == c["y"] and d["x"] == c["x"] + c["w"] + 80


def test_a_frame_can_join_the_row_a_title_heads_while_a_later_row_exists(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "t2", "kind": "title1", "text": "Two"}])
    index, _ = layout.add(index, [desktop("c.dc.html")], tmp_path)

    index, _ = layout.add(index, [desktop("b.dc.html", row="t1")], tmp_path)

    assert index["boards"]["b.dc.html"]["x"] == 1520
    assert index["boards"]["b.dc.html"]["y"] == index["boards"]["a.dc.html"]["y"]


def test_a_tall_frame_joined_to_an_earlier_row_pushes_the_rows_below_it(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "t2", "kind": "title1", "text": "Two"}])
    index, _ = layout.add(index, [desktop("c.dc.html")], tmp_path)
    index = layout.notes(index, [{"text": "about c", "near": "c.dc.html"}])
    before = {k: dict(v) for k, v in index["boards"].items()}
    before_notes = {k: dict(v) for k, v in index["notes"].items()}

    index, _ = layout.add(
        index,
        [{"file": "tall.dc.html", "title": "tall", "size": {"w": 500, "h": 1500}, "row": "t1"}],
        tmp_path,
    )

    tall, a, c = (index["boards"][f] for f in ("tall.dc.html", "a.dc.html", "c.dc.html"))
    assert a["y"] == before["a.dc.html"]["y"] == 223 and tall["y"] == 223
    assert tall["x"] == 1520  # right of a, not out past the row below
    assert c["y"] == tall["y"] + 1500 + 500
    assert index["notes"]["t2"]["y"] == c["y"] - 223
    assert index["notes"]["t2"]["y"] == before_notes["t2"]["y"] + 600
    assert index["notes"]["t1"]["y"] == 0  # the row's own title stays put
    assert index["notes"]["n3"]["y"] == c["y"] + c["h"] + 40  # c's sticky travels with c
    assert_nothing_overlaps(index)


def test_a_frame_nudged_by_hand_does_not_make_the_next_one_land_on_top(tmp_path):
    index = fresh()
    for name in ("a.dc.html", "b.dc.html", "c.dc.html"):
        index, _ = layout.add(index, [desktop(name)], tmp_path)
    index = layout.arrange(index, [{"file": "b.dc.html", "y": 10}])

    index, _ = layout.add(index, [desktop("e.dc.html")], tmp_path)

    e = index["boards"]["e.dc.html"]
    assert e["x"] == 3040 + 1440 + 80 and e["y"] == 0
    assert_nothing_overlaps(index)


def test_a_frame_nudged_into_the_gap_still_blocks_the_next_one(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html"), desktop("b.dc.html")], tmp_path)
    index = layout.arrange(index, [{"file": "a.dc.html", "y": 300}])  # now the lower-right-most

    index, _ = layout.add(index, [{"file": "m.dc.html", "title": "m", "size": "mobile"}], tmp_path)

    assert index["boards"]["m.dc.html"]["x"] == 1520 + 1440 + 80
    assert_nothing_overlaps(index)


def test_a_sticky_at_a_rows_end_is_stepped_past(tmp_path):
    """`near` a row's title puts the sticky at the end of the row: right of its last frame,
    where the next frame would go, so the next frame goes past it."""
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "s", "text": "check it", "near": "t1"}])

    a = index["boards"]["a.dc.html"]
    sticky = index["notes"]["s"]
    assert (sticky["x"], sticky["y"]) == (a["x"] + a["w"] + 80, a["y"])

    index, _ = layout.add(index, [desktop("b.dc.html")], tmp_path)

    b = index["boards"]["b.dc.html"]
    assert b["x"] == sticky["x"] + layout.STICKY_SIZE[0] + 80
    assert b["y"] == 223
    assert_nothing_overlaps(index)


def test_a_wide_sticky_is_stepped_past_by_its_own_width(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "s", "text": "long", "near": "t1", "w": 500}])

    index, _ = layout.add(index, [desktop("b.dc.html")], tmp_path)

    assert index["boards"]["b.dc.html"]["x"] == index["notes"]["s"]["x"] + 500 + 80


def test_a_sticky_near_an_empty_row_goes_under_its_title(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index = layout.notes(index, [{"id": "s", "text": "why", "near": "t1"}])

    title, sticky = index["notes"]["t1"], index["notes"]["s"]
    assert (sticky["x"], sticky["y"]) == (title["x"], title["y"] + 223)


def test_a_sticky_near_a_middle_frame_covers_no_frame(tmp_path):
    """80px right of a frame is where the next frame in the row already is."""
    index, _ = layout.add(
        fresh(), [desktop("a.dc.html"), desktop("b.dc.html"), desktop("c.dc.html")], tmp_path
    )
    index = layout.notes(index, [{"id": "s", "text": "too dense", "near": "b.dc.html"}])

    b, sticky = index["boards"]["b.dc.html"], index["notes"]["s"]
    assert (sticky["x"], sticky["y"]) == (b["x"], b["y"] + b["h"] + 40)
    assert_nothing_overlaps(index)


def test_stickies_about_one_frame_sit_side_by_side(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html"), desktop("b.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "s1", "text": "one", "near": "a.dc.html"}])
    index = layout.notes(
        index,
        [
            {"id": "s2", "text": "two", "near": "a.dc.html"},
            {"id": "s3", "text": "three", "near": "a.dc.html"},
        ],
    )

    a = index["boards"]["a.dc.html"]
    step = layout.STICKY_SIZE[0] + 24
    xs = [index["notes"][n]["x"] for n in ("s1", "s2", "s3")]
    assert xs == [a["x"], a["x"] + step, a["x"] + 2 * step]
    assert {index["notes"][n]["y"] for n in ("s1", "s2", "s3")} == {a["y"] + a["h"] + 40}
    stickies = [
        {"x": n["x"], "y": n["y"], "w": layout.STICKY_SIZE[0], "h": layout.STICKY_SIZE[1]}
        for n in index["notes"].values()
    ]
    for i, one in enumerate(stickies):
        for other in stickies[i + 1 :]:
            assert not overlaps(one, other)
    assert_nothing_overlaps(index)


def test_moving_a_sticky_to_another_frame_does_not_step_past_itself(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html"), desktop("b.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "s", "text": "x", "near": "a.dc.html"}])
    index = layout.notes(index, [{"id": "s", "near": "a.dc.html"}])

    a = index["boards"]["a.dc.html"]
    assert index["notes"]["s"]["x"] == a["x"]


def test_a_sticky_under_a_frame_stays_under_it_when_a_taller_frame_joins_the_row(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "t2", "kind": "title1", "text": "Two"}])
    index = layout.notes(index, [{"id": "s", "text": "about a", "near": "a.dc.html"}])

    index, _ = layout.add(
        index,
        [{"file": "tall.dc.html", "title": "tall", "size": {"w": 500, "h": 1500}, "row": "t1"}],
        tmp_path,
    )

    a = index["boards"]["a.dc.html"]
    assert index["notes"]["s"]["y"] == a["y"] + a["h"] + 40
    assert index["notes"]["t2"]["y"] > index["notes"]["s"]["y"]  # the row below still moved
    assert_nothing_overlaps(index)


def test_a_tall_frame_joins_its_row_even_when_the_row_below_has_two_frames(tmp_path):
    index = layout.notes(fresh(), [{"id": "t1", "kind": "title1", "text": "One"}])
    index, _ = layout.add(index, [desktop("a.dc.html")], tmp_path)
    index = layout.notes(index, [{"id": "t2", "kind": "title1", "text": "Two"}])
    index, _ = layout.add(index, [desktop("c.dc.html"), desktop("d.dc.html")], tmp_path)
    index = layout.notes(index, [{"text": "about d", "near": "d.dc.html"}])

    index, _ = layout.add(
        index,
        [{"file": "tall.dc.html", "title": "tall", "size": {"w": 500, "h": 1500}, "row": "t1"}],
        tmp_path,
    )

    tall, c, d = (index["boards"][f] for f in ("tall.dc.html", "c.dc.html", "d.dc.html"))
    assert (tall["x"], tall["y"]) == (1520, 223)
    assert c["y"] == d["y"] == 223 + 1500 + 500
    assert (c["x"], d["x"]) == (0, 1520)
    assert_nothing_overlaps(index)


def test_a_title_takes_no_near(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)

    with pytest.raises(layout.LayoutError, match="new row"):
        layout.notes(index, [{"kind": "title1", "text": "x", "near": "a.dc.html"}])


def test_push_rows_below_moves_only_what_is_lower_on_that_page(tmp_path):
    index = layout.pages(fresh(), "add", {"id": "p1", "name": "One"})
    index = layout.pages(index, "add", {"id": "p2", "name": "Two"})
    index, _ = layout.add(index, [desktop("a.dc.html"), desktop("b.dc.html", page="p2")], tmp_path)
    index = layout.notes(index, [{"id": "t", "kind": "title1", "text": "Next"}])
    index, _ = layout.add(index, [desktop("c.dc.html")], tmp_path)
    before = index

    pushed = layout.push_rows_below(index, "p1", 0, 300)

    assert pushed["boards"]["c.dc.html"]["y"] == before["boards"]["c.dc.html"]["y"] + 300
    assert pushed["notes"]["t"]["y"] == before["notes"]["t"]["y"] + 300
    assert pushed["boards"]["a.dc.html"]["y"] == 0  # at the line, not under it
    assert pushed["boards"]["b.dc.html"] == before["boards"]["b.dc.html"]  # another page
    assert before["boards"]["c.dc.html"]["y"] != pushed["boards"]["c.dc.html"]["y"]


def test_frames_never_overlap_after_mixed_sizes(tmp_path):
    index, _ = layout.add(
        fresh(),
        [
            {"file": "m.dc.html", "title": "m", "size": "mobile"},
            {"file": "d.dc.html", "title": "d", "size": "desktop"},
            {"file": "e.dc.html", "title": "e", "size": "email"},
        ],
        tmp_path,
    )
    index = layout.notes(index, [{"kind": "title1", "text": "More"}])
    index, _ = layout.add(index, [{"file": "t.dc.html", "title": "t", "size": "tablet"}], tmp_path)
    index, _ = layout.add(
        index, [{"file": "x.dc.html", "title": "x", "size": {"w": 500, "h": 300}}], tmp_path
    )
    index, _ = layout.add(
        index, [{"file": "y.dc.html", "title": "y", "size": "tablet", "row": "n1"}], tmp_path
    )

    assert_nothing_overlaps(index)


def test_add_reports_files_not_written_yet(tmp_path):
    (tmp_path / "here.dc.html").write_text("<x-dc></x-dc>")

    index, drawing = layout.add(fresh(), [desktop("here.dc.html"), desktop("later.dc.html")], tmp_path)

    assert drawing == ["later.dc.html"]
    assert set(index["boards"]) == {"here.dc.html", "later.dc.html"}


def test_add_carries_fill_and_interactive_through(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html", fill=True, interactive=True)], tmp_path)

    assert index["boards"]["a.dc.html"]["expand"] == "fill"
    assert index["boards"]["a.dc.html"]["is_interactive"] is True


def test_adding_a_file_twice_says_to_arrange_it(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)

    with pytest.raises(layout.LayoutError, match="arrange"):
        layout.add(index, [desktop("a.dc.html")], tmp_path)


def test_a_failed_add_leaves_the_index_alone(tmp_path):
    original = fresh()

    with pytest.raises(layout.LayoutError):
        layout.add(original, [desktop("a.dc.html"), desktop("b.dc.html", page="nope")], tmp_path)

    assert original["boards"] == {} and original["order"] == []


def test_a_path_that_leaves_the_folder_is_refused(tmp_path):
    for name in ("../out.dc.html", "/etc/x.html", "ds/../../x.html"):
        with pytest.raises(layout.LayoutError, match="inside the canvas folder"):
            layout.add(fresh(), [desktop(name)], tmp_path)


def test_size_comes_from_preview_then_frame_attribute_then_default():
    with_preview = (
        "<x-dc data-props='{&quot;$preview&quot;: {&quot;w&quot;: 600, &quot;h&quot;: 700}}'>"
        '</x-dc><body data-k-frame="mobile">'
    )
    with_frame = '<html><body data-k-frame="tablet"><p>x</p></body></html>'

    assert layout.size_of(None, with_preview) == (600, 700)
    assert layout.size_of(None, with_frame) == (834, 1194)
    assert layout.size_of(None, "<x-dc></x-dc>", file="a.dc.html") == (1440, 900)
    assert layout.size_of(None, "<p>plain</p>", file="a.html") == (1200, 900)
    assert layout.size_of(None, None) == (1440, 900)
    # What the entry says beats everything the file says.
    assert layout.size_of("email", with_preview) == (720, 900)
    assert layout.size_of({"w": 321, "h": 654}, with_preview) == (321, 654)


def test_a_preview_can_name_a_preset():
    text = '<x-dc data-props=\'{"$preview": "mobile"}\'></x-dc>'

    assert layout.size_of(None, text) == (390, 844)


def test_a_size_that_is_not_a_size_is_refused():
    for bad in ("huge", "10x99999", "30x30", {"w": 0, "h": 10}, {"w": "a", "h": 1}, {"w": 1}):
        with pytest.raises(layout.LayoutError, match="size") as refused:
            layout.size_of(bad, None)
        # The string form is the one the tool's schema takes, so that is the one named.
        assert '"600x800"' in str(refused.value) and '{"w"' not in str(refused.value)


def test_a_file_declaring_an_impossible_size_gets_the_default():
    text = '<x-dc data-props=\'{"$preview": "10x99999"}\'></x-dc>'
    assert layout.size_of(None, text) == layout.DEFAULT_COMPONENT
    framed = '<body data-k-frame="99999x10"></body>'
    assert layout.size_of(None, framed) == layout.DEFAULT_COMPONENT


def test_a_page_with_artboards_cannot_be_removed(tmp_path):
    index = layout.pages(fresh(), "add", {"id": "p1", "name": "Flows"})
    index = layout.pages(index, "add", {"id": "p2", "name": "Scratch"})
    index, _ = layout.add(index, [desktop("a.dc.html", page="p2")], tmp_path)

    with pytest.raises(layout.LayoutError, match=r"a\.dc\.html"):
        layout.pages(index, "remove", {"id": "p2"})

    index = layout.remove(index, ["a.dc.html"])
    index = layout.pages(index, "remove", {"id": "p2"})
    assert [p["id"] for p in index["pages"]] == ["p1"]


def test_a_page_with_notes_cannot_be_removed():
    index = layout.pages(fresh(), "add", {"id": "p1", "name": "Flows"})
    index = layout.notes(index, [{"id": "n1", "text": "hi", "x": 0, "y": 0, "page": "p1"}])

    with pytest.raises(layout.LayoutError, match="n1"):
        layout.pages(index, "remove", {"id": "p1"})


def test_pages_are_renamed_and_unknown_ones_refused():
    index = layout.pages(fresh(), "add", {"name": "Flows"})
    page_id = index["pages"][0]["id"]

    index = layout.pages(index, "rename", {"id": page_id, "name": "Journeys"})

    assert index["pages"][0]["name"] == "Journeys"
    with pytest.raises(layout.LayoutError, match="no page"):
        layout.pages(index, "rename", {"id": "zzz", "name": "x"})
    with pytest.raises(layout.LayoutError, match="op"):
        layout.pages(index, "shuffle", {"id": page_id})


def test_artboards_go_on_the_named_page_and_default_to_the_first(tmp_path):
    index = layout.pages(fresh(), "add", {"id": "p1", "name": "One"})
    index = layout.pages(index, "add", {"id": "p2", "name": "Two"})

    index, _ = layout.add(index, [desktop("a.dc.html"), desktop("b.dc.html", page="p2")], tmp_path)

    assert index["boards"]["a.dc.html"]["page"] == "p1"
    assert index["boards"]["b.dc.html"]["page"] == "p2"
    # A page's rows are its own: b is not pushed down by what is on p1.
    assert index["boards"]["b.dc.html"]["y"] == index["boards"]["a.dc.html"]["y"]


def test_a_canvas_without_pages_keeps_boards_pageless(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)

    assert "page" not in index["boards"]["a.dc.html"]
    with pytest.raises(layout.LayoutError, match="no page"):
        layout.add(index, [desktop("b.dc.html", page="p1")], tmp_path)


def test_a_sticky_near_an_artboard_lands_under_it(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)

    index = layout.notes(index, [{"text": "check the empty state", "near": "a.dc.html"}])

    ((note_id, note),) = index["notes"].items()
    assert note_id == "n1"
    board = index["boards"]["a.dc.html"]
    assert note["x"] == board["x"]
    assert note["y"] == board["y"] + board["h"] + 40
    assert "kind" not in note


def test_minted_note_ids_do_not_collide():
    index = layout.notes(fresh(), [{"text": "a", "x": 0, "y": 0}, {"text": "b", "x": 5, "y": 5}])
    index = layout.notes(index, [{"text": "c", "x": 9, "y": 9}])

    assert sorted(index["notes"]) == ["n1", "n2", "n3"]


def test_a_note_with_an_id_is_updated_not_duplicated():
    index = layout.notes(fresh(), [{"id": "n1", "text": "old", "x": 0, "y": 0}])

    index = layout.notes(index, [{"id": "n1", "text": "new"}])

    assert index["notes"] == {"n1": {"text": "new", "x": 0, "y": 0}}


def test_an_unknown_fill_is_refused():
    with pytest.raises(layout.LayoutError, match=r"gray.*pink"):
        layout.notes(fresh(), [{"text": "x", "x": 0, "y": 0, "fill": "magenta"}])

    index = layout.notes(fresh(), [{"text": "x", "x": 0, "y": 0, "fill": "teal"}])
    assert index["notes"]["n1"]["fill"] == "teal"


def test_an_unknown_note_kind_and_an_unplaced_note_are_refused(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)
    with pytest.raises(layout.LayoutError, match="title1"):
        layout.notes(fresh(), [{"text": "x", "x": 0, "y": 0, "kind": "heading"}])
    with pytest.raises(layout.LayoutError, match="near"):
        layout.notes(fresh(), [{"text": "nowhere"}])
    with pytest.raises(layout.LayoutError, match=r"a\.dc\.html"):
        layout.notes(index, [{"text": "x", "near": "missing.dc.html"}])


def test_tweak_merges_props(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)
    index = layout.tweak(index, [{"file": "a.dc.html", "props": {"accent": "teal", "n": 1}}])

    index = layout.tweak(index, [{"file": "a.dc.html", "props": {"n": 2}}])

    assert index["boards"]["a.dc.html"]["props"] == {"accent": "teal", "n": 2}
    with pytest.raises(layout.LayoutError, match=r"b\.dc\.html"):
        layout.tweak(index, [{"file": "b.dc.html", "props": {}}])


def test_arrange_moves_and_retitles(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html")], tmp_path)

    index = layout.arrange(
        index, [{"file": "a.dc.html", "x": 10, "y": 20, "w": 800, "title": "Home", "fill": True}]
    )

    board = index["boards"]["a.dc.html"]
    assert (board["x"], board["y"], board["w"], board["h"]) == (10, 20, 800, 900)
    assert board["title"] == "Home" and board["expand"] == "fill"
    with pytest.raises(layout.LayoutError, match="add"):
        layout.arrange(index, [{"file": "ghost.dc.html", "x": 1}])


def test_remove_keeps_order_in_step(tmp_path):
    index, _ = layout.add(fresh(), [desktop("a.dc.html"), desktop("b.dc.html")], tmp_path)

    index = layout.remove(index, ["a.dc.html"])

    assert list(index["boards"]) == ["b.dc.html"] and index["order"] == ["b.dc.html"]
    with pytest.raises(layout.LayoutError, match=r"a\.dc\.html"):
        layout.remove(index, ["a.dc.html"])


def test_unlisted_files_are_adopted_with_their_title(tmp_path):
    (tmp_path / "home.dc.html").write_text("<helmet><title>Home screen</title></helmet><x-dc/>")
    (tmp_path / "plain.html").write_text("<html><body>hi</body></html>")
    (tmp_path / "listed.dc.html").write_text("<x-dc/>")
    (tmp_path / "notes.txt").write_text("not a screen")
    (tmp_path / "ds").mkdir()
    (tmp_path / "ds" / "tokens.html").write_text("<p>tokens</p>")
    index, _ = layout.add(fresh(), [desktop("listed.dc.html")], tmp_path)

    index, adopted = layout.adopt_unlisted(index, tmp_path)

    assert adopted == ["home.dc.html", "plain.html"]
    assert index["boards"]["home.dc.html"]["title"] == "Home screen"
    assert index["boards"]["plain.html"]["title"] == "plain"
    assert index["boards"]["plain.html"]["w"] == 1200
    assert index["order"] == ["listed.dc.html", "home.dc.html", "plain.html"]
    assert layout.adopt_unlisted(index, tmp_path)[1] == []


def test_summary_marks_missing_files(tmp_path):
    (tmp_path / "a.dc.html").write_text("<x-dc/>")
    index = layout.pages(fresh(title="Portal"), "add", {"id": "p1", "name": "Flows"})
    index, _ = layout.add(
        index, [desktop("a.dc.html", fill=True, interactive=True), desktop("b.dc.html")], tmp_path
    )
    index = layout.notes(index, [{"id": "n1", "text": "hi", "near": "a.dc.html"}])

    summary = layout.summary(index, tmp_path)

    assert summary["title"] == "Portal"
    assert summary["pages"] == [{"id": "p1", "name": "Flows"}]
    first, second = summary["artboards"]
    assert first == {
        "file": "a.dc.html",
        "title": "a.dc.html",
        "x": 0,
        "y": 0,
        "w": 1440,
        "h": 900,
        "page": "p1",
        "interactive": True,
        "fill": True,
        "missing": False,
    }
    assert second["file"] == "b.dc.html" and second["missing"] is True
    assert summary["notes"][0]["id"] == "n1" and summary["notes"][0]["text"] == "hi"


# ------------------------------------------------- the Round 2 pile-up (Sadeef Mobile, Dec 20)


def mobile(name: str, **extra) -> dict:
    return {"file": name, "title": name, "size": "mobile", **extra}


def titles(*texts: str, **extra) -> list[dict]:
    return [{"text": text, "kind": "title1", "by": "kith", **extra} for text in texts]


def test_the_first_page_on_a_canvas_with_work_keeps_that_work_on_its_own_page(tmp_path):
    index, _ = layout.add(fresh(), [mobile("a.dc.html")], tmp_path)

    index = layout.pages(index, "add", {"name": "Round 2"})

    assert index["pages"] == [{"id": "p1", "name": "Page 1"}, {"id": "p2", "name": "Round 2"}]
    assert layout._page_of(index, index["boards"]["a.dc.html"]) == "p1"
    # An empty canvas still gets just the page asked for.
    assert layout.pages(fresh(), "add", {"name": "Flows"})["pages"] == [{"id": "p1", "name": "Flows"}]


def test_rows_titled_on_one_page_and_filled_on_another_come_to_the_frames(tmp_path):
    """Kith titled round 2's rows on page 1, then added its frames to page 2 by row. The frames
    took their y from titles on another page and nothing made room: a staircase he then pinned
    into nine phones covering each other."""
    index = layout.pages(fresh(), "add", {"name": "Round 1"})
    index = layout.notes(index, titles("Old"))
    index, _ = layout.add(index, [mobile("old.dc.html", row="n1")], tmp_path)
    index = layout.pages(index, "add", {"name": "Round 2"})
    index = layout.notes(index, titles("Home", "Decide", "Capture", page="p1"))

    index, _ = layout.add(
        index,
        [
            mobile("home.dc.html", page="p2", row="n2"),
            mobile("inbox.dc.html", page="p2", row="n3"),
            mobile("bill.dc.html", page="p2", row="n3"),
            mobile("scan.dc.html", page="p2", row="n4"),
        ],
        tmp_path,
    )

    notes, boards = index["notes"], index["boards"]
    assert [notes[n]["page"] for n in ("n2", "n3", "n4")] == ["p2", "p2", "p2"]
    assert notes["n2"]["y"] == 0  # the first row of an empty page
    for title, frames in (
        ("n2", ["home.dc.html"]),
        ("n3", ["inbox.dc.html", "bill.dc.html"]),
        ("n4", ["scan.dc.html"]),
    ):
        assert {boards[f]["y"] for f in frames} == {notes[title]["y"] + layout.TITLE_BAND}
    assert boards["inbox.dc.html"]["x"] == 0 and boards["bill.dc.html"]["x"] == 470
    # Rows keep the layout's gap: 500px from one row's frames to the next's.
    assert boards["inbox.dc.html"]["y"] == boards["home.dc.html"]["y"] + 844 + layout.ROW_GAP
    assert layout.overlapping(index) == []


def test_a_row_with_frames_is_not_pulled_to_another_page(tmp_path):
    index = layout.pages(fresh(), "add", {"name": "One"})
    index = layout.pages(index, "add", {"name": "Two"})
    index = layout.notes(index, titles("Home", page="p1"))
    index, _ = layout.add(index, [mobile("a.dc.html", row="n1")], tmp_path)

    with pytest.raises(layout.LayoutError, match="leave page out"):
        layout.add(index, [mobile("b.dc.html", page="p2", row="n1")], tmp_path)


def test_a_title_sent_to_another_page_takes_its_row_along(tmp_path):
    index = layout.pages(fresh(), "add", {"name": "One"})
    index = layout.pages(index, "add", {"name": "Two"})
    index = layout.notes(index, titles("Keep", "Move", page="p1"))
    index, _ = layout.add(
        index,
        [mobile("keep.dc.html", row="n1"), mobile("a.dc.html", row="n2"), mobile("b.dc.html", row="n2")],
        tmp_path,
    )
    index = layout.notes(index, [{"text": "why", "near": "n2", "by": "kith"}])

    index = layout.notes(index, [{"id": "n2", "page": "p2"}])

    notes, boards = index["notes"], index["boards"]
    assert (notes["n2"]["page"], notes["n2"]["y"]) == ("p2", 0)
    assert [(boards[f]["page"], boards[f]["y"]) for f in ("a.dc.html", "b.dc.html")] == [
        ("p2", 223),
        ("p2", 223),
    ]
    assert notes["n3"]["page"] == "p2"
    assert layout._page_of(index, boards["keep.dc.html"]) == "p1"
    assert layout.overlapping(index) == []


def test_kiths_arrange_may_not_land_a_frame_on_another(tmp_path):
    index = layout.notes(fresh(), titles("One", "Two"))
    index, _ = layout.add(index, [mobile("a.dc.html", row="n1"), mobile("b.dc.html", row="n2")], tmp_path)
    a = index["boards"]["a.dc.html"]

    # What he did: pin each row 500px under the last, the phones 844px tall.
    with pytest.raises(layout.LayoutError, match=r"b\.dc\.html would cover a\.dc\.html .*nothing was moved"):
        layout.arrange(index, [{"file": "b.dc.html", "x": 0, "y": a["y"] + 500}], refuse_landing=True)
    # Nor on one of his stickies.
    index = layout.notes(index, [{"text": "why", "near": "n1", "by": "kith"}])
    sticky = index["notes"]["n3"]
    with pytest.raises(layout.LayoutError, match="would cover n3"):
        layout.arrange(
            index, [{"file": "b.dc.html", "x": sticky["x"], "y": sticky["y"]}], refuse_landing=True
        )
    # The window's drags are the person's: still free.
    layout.arrange(index, [{"file": "b.dc.html", "x": 0, "y": a["y"] + 500}])
    # A spot clear of everything is fine.
    moved = layout.arrange(index, [{"file": "b.dc.html", "x": 5000}], refuse_landing=True)
    assert moved["boards"]["b.dc.html"]["x"] == 5000


def test_a_canvas_already_piled_up_does_not_block_an_unrelated_move(tmp_path):
    index, _ = layout.add(fresh(), [mobile("a.dc.html"), mobile("b.dc.html"), mobile("c.dc.html")], tmp_path)
    piled = layout.arrange(index, [{"file": "b.dc.html", "x": 100}])
    assert layout.overlapping(piled) == [("a.dc.html", "b.dc.html")]

    moved = layout.arrange(piled, [{"file": "c.dc.html", "x": 3000}], refuse_landing=True)

    assert moved["boards"]["c.dc.html"]["x"] == 3000


def test_arrange_by_row_puts_a_frame_at_that_rows_end(tmp_path):
    index = layout.notes(fresh(), titles("One", "Two"))
    index, _ = layout.add(
        index,
        [mobile("a.dc.html", row="n1"), mobile("b.dc.html", row="n2"), mobile("c.dc.html", row="n2")],
        tmp_path,
    )

    index = layout.arrange(index, [{"file": "c.dc.html", "row": "n1"}], refuse_landing=True)

    boards = index["boards"]
    assert (boards["c.dc.html"]["x"], boards["c.dc.html"]["y"]) == (470, boards["a.dc.html"]["y"])
    assert layout.overlapping(index) == []
    with pytest.raises(layout.LayoutError, match="not both"):
        layout.arrange(index, [{"file": "c.dc.html", "row": "n1", "x": 0}])


def test_the_summary_says_what_covers_what(tmp_path):
    index, _ = layout.add(fresh(), [mobile("a.dc.html"), mobile("b.dc.html")], tmp_path)
    assert "overlaps" not in layout.summary(index, tmp_path)

    piled = layout.arrange(index, [{"file": "b.dc.html", "x": 0}])

    assert layout.summary(piled, tmp_path)["overlaps"] == ["a.dc.html covers b.dc.html"]
    # His own stickies are his business, wherever they sit.
    his = layout.notes(index, [{"text": "mine", "x": 0, "y": 300, "by": "you"}])
    assert "overlaps" not in layout.summary(his, tmp_path)


def test_a_frame_kith_resizes_in_place_makes_room_instead_of_being_refused(tmp_path):
    index = layout.notes(fresh(), titles("One", "Two"))
    index, _ = layout.add(
        index,
        [mobile("a.dc.html", row="n1"), mobile("b.dc.html", row="n1"), mobile("c.dc.html", row="n2")],
        tmp_path,
    )
    index = layout.notes(index, [{"text": "about a", "near": "a.dc.html", "by": "kith"}])
    index = layout.notes(index, [{"text": "about b", "near": "b.dc.html", "by": "kith"}])
    b_before, c_before = dict(index["boards"]["b.dc.html"]), dict(index["boards"]["c.dc.html"])

    wider = layout.arrange(
        index, [{"file": "a.dc.html", "w": 1440, "h": 900}], make_room=True, refuse_landing=True
    )

    assert wider["boards"]["b.dc.html"]["x"] == b_before["x"] + 1440 - 390
    assert wider["notes"]["n4"]["x"] == index["notes"]["n4"]["x"] + 1440 - 390  # b's sticky went with b
    assert wider["notes"]["n3"]["y"] == index["notes"]["n3"]["y"] + 900 - 844  # a's sticky stayed under a
    assert wider["boards"]["c.dc.html"]["x"] == c_before["x"]  # the next row is not in a's row
    assert layout.overlapping(wider) == []

    taller = layout.arrange(index, [{"file": "a.dc.html", "h": 1400}], make_room=True, refuse_landing=True)

    assert taller["notes"]["n3"]["y"] == index["notes"]["n3"]["y"] + 1400 - 844
    assert taller["boards"]["c.dc.html"]["y"] > c_before["y"]
    assert layout.overlapping(taller) == []


def test_a_long_sticky_is_as_tall_as_the_window_draws_it_and_the_next_row_clears_it(tmp_path):
    """The window draws a sticky 240 wide and as tall as its text: Kith's run to 300 characters
    and over 400px. Counted as 200, one under a frame ran into the next row's title."""
    long = "One decision with everything needed to make it: amount, vendor, budget line. " * 4
    assert layout.sticky_height({"text": "short"}) == 200
    assert 400 < layout.sticky_height({"text": long}) < 600

    index = layout.notes(fresh(), titles("One", "Two"))
    index, _ = layout.add(index, [mobile("a.dc.html", row="n1"), mobile("b.dc.html", row="n2")], tmp_path)
    index = layout.notes(index, [{"text": long, "near": "a.dc.html", "by": "kith"}])

    sticky = index["notes"]["n3"]
    assert sticky["y"] + layout.sticky_height(sticky) + layout.STICKY_DROP <= index["notes"]["n2"]["y"]
    assert layout.overlapping(index) == []
    # And a row opened after it starts below it.
    index = layout.notes(index, [{"text": long, "near": "b.dc.html", "by": "kith"}])
    index = layout.notes(index, titles("Three"))
    last = index["notes"]["n4"]
    assert index["notes"]["n5"]["y"] >= last["y"] + layout.sticky_height(last)
