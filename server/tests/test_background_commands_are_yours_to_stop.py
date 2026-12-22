"""A command he left running: you can read it, stop it, and still find it after a restart."""

from __future__ import annotations

import base64
import json
import time

import pytest

from kith.engine.run import processes as service
from kith.kernel import session_context

CHAT = "c-1"


@pytest.fixture(autouse=True)
def _none_left():
    service.processes._running.clear()
    yield
    service.processes.stop_all()


def _start(command: str, name: str = "dev"):
    with session_context.working_in(CHAT):
        service.processes.start(command, name)
    return service.processes.mine(CHAT)[0]


class TestStoppingOne:
    def test_he_is_told_who_stopped_it_and_not_woken(self):
        one = _start("echo up; sleep 60")
        service.processes.stopped_by_the_person(one)
        assert not one.running
        assert service.finished_since_last_look() == {}
        assert "stopped by your person" in service.processes.check("dev", CHAT)["note"]

    def test_the_name_can_be_used_again(self):
        service.processes.stopped_by_the_person(_start("sleep 60"))
        assert _start("sleep 60").running

    def test_a_finished_one_can_be_taken_off_the_list(self):
        one = _start("true")
        one.process.wait(timeout=5)
        service.processes.dismiss(one)
        assert service.processes.mine(CHAT) == []


class TestReadingOne:
    def test_the_panel_reading_does_not_move_his_place(self):
        one = _start("echo first; sleep 1; echo second; sleep 60")
        time.sleep(1.5)
        assert b"second" in one.since(0, 1_000)[1]
        assert "second" in service.processes.check("dev", CHAT)["output"]


class TestAfterARestart:
    def _restart(self):
        service.processes._running.clear()
        return service.processes.pick_up_what_is_still_running()

    def test_one_still_running_is_listed_and_can_be_stopped(self):
        group = _start("echo up; sleep 60").pgid
        assert self._restart() == ["dev"]
        one = service.processes.mine(CHAT)[0]
        assert one.running and one.command == "echo up; sleep 60"
        with session_context.working_in(CHAT):
            service.processes.stop("dev")
        assert service._group_is_empty(group)
        assert self._restart() == []

    def test_its_ending_is_reported_without_inventing_an_exit_code(self):
        _start("sleep 2")
        self._restart()
        one = service.processes.mine(CHAT)[0]
        deadline = time.monotonic() + 10
        while one.running and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not one.running and one.exit_code is None
        assert "exit code is not known" in str(service.finished_since_last_look()[CHAT])

    def test_a_process_id_that_was_handed_out_again_is_not_it(self):
        one = _start("sleep 60")
        record = service._record(one)
        held = json.loads(record.read_text())
        record.write_text(json.dumps({**held, "started": held["started"] - 3_600}))
        assert self._restart() == []
        assert not record.exists()
        service._terminate(one.process, one.pgid)

    def test_a_record_nobody_can_read_is_dropped(self):
        (service._folder() / "junk.json").write_text("{")
        assert self._restart() == []


def test_the_panel_reads_and_stops_one():
    from kith.api import auth
    from kith.app import create_app

    app = create_app()
    client = app.test_client()
    client.environ_base["HTTP_X_KITH_TOKEN"] = auth._cached or ""
    one = _start("echo hello; sleep 60")
    listed = client.get(f"/api/terminals?conversation={CHAT}").json["terminals"]
    assert [(row["id"], row["kind"], row["by"], row["alive"]) for row in listed] == [
        (one.id, "process", "kith", True)
    ]
    found = client.get(f"/api/terminals/{one.id}/output?from=0").json
    assert base64.b64decode(found["data"]) == b"hello\n"
    assert client.post(f"/api/terminals/{one.id}/input", json={"data": "x"}).status_code == 404
    client.delete(f"/api/terminals/{one.id}")
    assert client.get(f"/api/terminals?conversation={CHAT}").json["terminals"][0]["stopped"] is True
    client.delete(f"/api/terminals/{one.id}")
    assert client.get(f"/api/terminals?conversation={CHAT}").json["terminals"] == []
