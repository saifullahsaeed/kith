"""The vocabulary of Kith's world — the fixed sets a value may take.

Kept out of the database layer on purpose: these are facts about the domain, not about how it
happens to be stored, and both the API and the tool schemas need them without wanting a
database import.
"""

from __future__ import annotations

#: OpenRouter's full reasoning-effort scale, descending. Confirmed against their own SDK types
#: (``ReasoningEffort``/``ChatRequestReasoningEffort``, both generated from their OpenAPI spec)
#: rather than guessed — a value outside this set falls through to the plain enabled/disabled
#: switch, silently overriding whatever was actually asked for.
#:
#: Here rather than beside the transport that sends it, because two other places have to agree
#: with it: the settings offer it as a dropdown, and ``Config.effort`` documents
#: it. When it lived in ``llm/openai_compat.py`` the knob had its own hand-written copy, and the
#: copy was missing ``minimal`` — so a legal value was unreachable from the interface and
#: rejected outright from the environment.
REASONING_EFFORTS: tuple[str, ...] = ("max", "xhigh", "high", "medium", "low", "minimal", "none")

MEMORY_LEVELS = ("core", "recall")
REMINDER_STATUSES = ("pending", "done", "cancelled")
CURIOSITY_STATUSES = ("open", "exploring", "explored", "dropped")
SCHEDULE_STATUSES = ("active", "paused")
PROJECT_STATUSES = ("active", "done", "paused", "archived")
# There were milestones between a project and its tasks, and then (until 2026-12-06) a board of
# tasks under each project with a planning gate in front of it. Both are gone: a project is a
# workspace — a folder, its chats, its memory — and the work in hand is each conversation's own
# task list (`services/task_list.py`).
