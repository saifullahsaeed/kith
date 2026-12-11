"""The outside scorer's client gate: no key, no call.

The scorer gave a second opinion when Kith closed a board task he had graded himself
(`_verify_done` on `update_task`). That close went with the board on 2026-12-06, and so did the
tests of its wiring. What is left is the client itself, which must never reach the network
without an OpenRouter key.
"""

from __future__ import annotations

from kith.services import scoring


class TestTheClientGate:
    def _cfg(self, **kw):
        from dataclasses import replace

        from kith.config import default_config

        return replace(default_config(), **kw)

    def test_no_opinion_without_an_openrouter_key(self):
        assert scoring.available(self._cfg(base_url="", api_key="")) is False
        assert scoring.available(self._cfg(base_url="https://openrouter.ai/api/v1", api_key="")) is False
        assert scoring.available(self._cfg(base_url="http://localhost:11434", api_key="k")) is False
        assert scoring.available(self._cfg(base_url="https://openrouter.ai/api/v1", api_key="k")) is True

    def test_noul_returns_none_when_unavailable_without_calling_out(self, monkeypatch):
        def explode(*a, **k):
            raise AssertionError("must not touch the network when no key is set")

        monkeypatch.setattr(scoring.requests, "post", explode)
        assert scoring.noul("x", "y?", config=self._cfg(base_url="", api_key="")) is None
