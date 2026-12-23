"""Steps on the task list that need nothing from the person.

One of the checks `services/finishing` asks.
"""

from __future__ import annotations

from kith.domain.finishing import Hold


def hold(conversation_id: str) -> Hold | None:
    """The hold on this conversation, or None when there is nothing to say."""
    return None
