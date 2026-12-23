"""One module per entity. Each owns its tables and nothing else.

Imported here so a consumer needs a single import and then says which entity it is
touching — ``repo.memories.add_memory(...)`` rather than a flat namespace of 98 functions
where nothing tells you what a call will read or write.
"""

from kith.infra.db.repositories import (
    activity,
    agent_mail,
    checkpoints,
    conversations,
    evidence,
    host_costs,
    memories,
    messages,
    projects,
    reminders,
    schedules,
    touches,
)

__all__ = [
    "activity",
    "agent_mail",
    "checkpoints",
    "conversations",
    "evidence",
    "host_costs",
    "memories",
    "messages",
    "projects",
    "reminders",
    "schedules",
    "touches",
]
