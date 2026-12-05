"""Settings, and the window's first paint, waited on two slow answers.

`/api/setup` is the gate the window waits on before it draws anything ("Waking Kith up…"), and
Settings asked it again on every open. Behind it, `paths.status()` added up the size of every
file under his folder, a field no screen read. With a few projects' node_modules in ~/Kith that
took 1.6–4.5 s a call on 2026-12-06, and `/api/permissions` paid it as well. Separately, the
Settings host picker asked OpenRouter for the model's endpoint table on every open
(0.5–1.4 s), bypassing the ten-minute cache the router already kept for the same table.
"""

from __future__ import annotations

from pathlib import Path

from kith.domain.chat import Config
from kith.infra import workspace
from kith.services import routing


class TestWhereHeWorksIsAnsweredWithoutWalkingIt:
    def test_status_reads_no_file_inside_the_folder(self, tmp_path, monkeypatch):
        """The folder is named, not measured. A walk costs time in proportion to whatever
        he has built in there, on a request the window is waiting for."""
        (tmp_path / "project" / "node_modules").mkdir(parents=True)
        (tmp_path / "project" / "node_modules" / "big.js").write_text("x" * 1000)
        monkeypatch.setattr(workspace.paths, "root", lambda: tmp_path)

        touched: list[Path] = []
        real_rglob, real_iterdir = Path.rglob, Path.iterdir
        monkeypatch.setattr(
            Path, "rglob", lambda self, *a, **k: touched.append(self) or real_rglob(self, *a, **k)
        )
        monkeypatch.setattr(Path, "iterdir", lambda self: touched.append(self) or real_iterdir(self))

        status = workspace.paths.status()

        assert touched == []
        assert status["root"] == str(tmp_path)
        assert status["exists"] is True
        assert "bytes" not in status and "entries" not in status


class TestTheHostTableIsAskedForOnce:
    def test_opening_the_picker_twice_asks_openrouter_once(self, monkeypatch):
        """The picker and the router read one cached table, so a second open of Settings
        within ten minutes costs no network call."""
        routing.forget()
        asked: list[str] = []

        class Answer:
            status_code = 200

            @staticmethod
            def json() -> dict:
                return {
                    "data": {
                        "endpoints": [
                            {
                                "tag": "deepinfra",
                                "provider_name": "DeepInfra",
                                "pricing": {"prompt": "0.0000002", "completion": "0.0000008"},
                                "status": 0,
                            }
                        ]
                    }
                }

        monkeypatch.setattr(routing.requests, "get", lambda url, *a, **k: asked.append(url) or Answer())
        config = Config(
            model="deepseek/deepseek-v4.1-flash",
            num_ctx=8192,
            num_predict=8192,
            system="",
            think=False,
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-test",
        )
        try:
            first = routing.table(config, "price")
            second = routing.table(config, "price")
        finally:
            routing.forget()

        assert [one.slug for one in first] == [one.slug for one in second] == ["deepinfra"]
        assert len(asked) == 1
