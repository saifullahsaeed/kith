"""One reason work is not finished yet, as a value the checks hand to whoever asks.

See `services/finishing.py` for who asks and when.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Hold:
    """Something that stands between the work and saying it is done.

    A fact and the call that settles it, never a rule: "3 screens changed since anyone opened
    them: …" can be checked by the model reading it, and "remember to look at your screens"
    cannot. See the note on directives in `agent_loop._directive` for what the second kind cost.
    """

    #: Which check raised it: `screens`, `critic`, `corrections`, `tested`, `open_steps`.
    key: str
    #: What is missing and the call that settles it, in one or two sentences.
    said: str
    #: What it is about, as something that changes only when the facts do — the unseen files, the
    #: open step ids. The same hold about the same thing is said once in a conversation.
    about: str = ""
    #: Whether the last tick of a task list waits for it, as well as the end of the turn.
    blocks: bool = False
    #: How an agent's handler is told of it, under the agent's report. "" when it is not theirs.
    report: str = ""
