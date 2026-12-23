"""`kith questions` said "nothing is waiting on you" while a turn sat waiting for a yes.

It listed his questions and knew nothing of permissions, so from a terminal a turn parked on one
was a turn that had hung. That matters most for the one that lists what he is about to delete.

It shows them and does not answer them. Kith has a shell, and this command is on its path: a
`kith allow` would let him, or an agent of his, say yes to himself.
"""

from __future__ import annotations

import argparse
import json

from kith.cli.commands import questions

WIPE = {
    "id": "p1",
    "kind": "command",
    "what": "aws ec2 terminate-instances --instance-ids i-1 i-2",
    "why": "this deletes things for good",
    "items": ["Terminate 2 servers: i-1, i-2"],
    "note": "There may be more than is listed.",
}
PUSH = {
    "id": "p2",
    "kind": "command",
    "what": "git push",
    "why": "that command involves pushing to a remote",
    "items": [],
    "note": "",
}


class _Client:
    """The two routes it reads."""

    def __init__(self, *pending: dict) -> None:
        self.pending = list(pending)

    def get(self, path: str, **_params):
        return {"pending": self.pending} if path == "/permissions" else {"conversations": []}


def _run(client: _Client, *, as_json: bool = False) -> int:
    return questions._list(client, argparse.Namespace(json=as_json))  # type: ignore[arg-type]


def test_a_deletion_is_listed_in_words_with_its_command(capsys):
    assert _run(_Client(WIPE)) == 0
    said = capsys.readouterr().out
    assert "Terminate 2 servers: i-1, i-2" in said
    assert "There may be more than is listed." in said
    assert WIPE["what"] in said
    assert "nothing is waiting" not in said


def test_any_other_permission_is_there_too(capsys):
    _run(_Client(PUSH))
    said = capsys.readouterr().out
    assert "git push" in said
    assert PUSH["why"] in said


def test_a_program_reading_it_gets_the_request(capsys):
    _run(_Client(WIPE), as_json=True)
    (entry,) = json.loads(capsys.readouterr().out)
    assert entry["permission"]["items"] == WIPE["items"]


def test_with_nothing_waiting_it_still_says_so(capsys):
    _run(_Client())
    assert "nothing is waiting on you" in capsys.readouterr().out
