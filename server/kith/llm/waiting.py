"""One model call, and the wait for the pinned host when it is full.

A pin is where the conversation's cache is and what its price is. `google-ai-studio/flex` and
`openai/flex` are the same models at half the rate on spare capacity, so they are often full, for
seconds or for minutes. Moving one round to another host bills the whole conversation again with
nothing cached, at the full rate, and does it again on the way back. So a full host is waited for
and never left. (Until 2026-12-23 the wait was three attempts, or seven for a big prompt, and then
any host would do. The person asked for this instead.)

It is said while it happens, Stop ends it, and it does not go on for ever: past `HOLD_SECONDS` the
call fails with the reason.

The refusal usually says how long to wait, and that is how long it waits. The limit that is hit most
is one OpenRouter shares between all of its customers at a provider, counted by the minute: whoever
asks just after the minute turns gets in, and whoever asks every few seconds mostly does not. A key
of the person's own at that provider, added at OpenRouter, has a limit of its own.

A host that *refuses* is another matter. "No endpoints found" is not a queue, so that failure goes
back to the caller, which may let another host have the round.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import replace

from kith.domain.chat import Routing
from kith.kernel import session_context, stopping

#: How long a full host is waited for. Long, because the turn is usually one nobody is watching and
#: what it waits for does come back; and an end, because a limit on the account says 429 as well.
HOLD_SECONDS = 30 * 60
#: How long the call that folds a conversation waits. Short: when it fails, nothing is folded and
#: the round goes ahead, and the round does its waiting where the person can see it.
FOLD_HOLD_SECONDS = 60
#: The pauses between tries when the refusal does not say how long to wait, the last one repeated.
_PAUSES = (1.0, 2.0, 4.0, 8.0, 15.0)

#: The kind of a failure that has been waited for already, so nobody tries it again.
STILL_FULL = "host_full"

#: A failure worth sending the same request into again. Matched on the message because that is
#: what the transport gives us: a provider failure arrives as `{"type": "error", "message": str}`,
#: and re-plumbing a code through both providers to serve one decision is a larger change than the
#: decision is worth.
#:
#: Transport failures and 5xx/429 are the whole retryable set. A 400 or a 401 is the server
#: saying the request is wrong or unpaid, and it will say it again — only slower. Context
#: overflow has its own path (`kind == "context_overflow"`), which compacts and is not this.
_RETRYABLE = re.compile(
    r"could not reach|connection aborted|connection reset|timed out|timeout"
    r"|\b(429|500|502|503|504)\b",
    re.I,
)

#: The machine has no route to the provider at all — DNS did not resolve, the connection was
#: refused, the interface is down. Distinguished from the rest because every recovery is itself a
#: model call, so with the network down it cannot do anything but fail again.
#:
#: These fail *instantly*, which is the thing to know about them. `getaddrinfo` with no network
#: returns EAI_NONAME in 0.02s — measured — rather than waiting out a timeout, so nearly all the
#: time a retry sequence takes is our own backoff.
_NETWORK_DOWN = re.compile(
    r"nameresolutionerror|failed to resolve|name or service not known"
    r"|nodename nor servname|temporary failure in name resolution"
    r"|connection refused|network is unreachable|no route to host",
    re.I,
)


def worth_retrying(event: dict) -> bool:
    if event.get("kind") in ("context_overflow", STILL_FULL):
        return False
    return bool(_RETRYABLE.search(str(event.get("message") or "")))


def unreachable(event: dict) -> bool:
    return bool(_NETWORK_DOWN.search(str(event.get("message") or "")))


def for_the_pin(
    send: Callable[[Routing | None], Iterator[dict]],
    routing: Routing | None,
    hold: float = HOLD_SECONDS,
) -> Iterator[dict]:
    """The events of one call, made only to the pinned host and made again while that is full.

    With nothing pinned it is ``send(routing)``. A wait is said as a `retrying` event with ``host``.
    A call that had started to answer is not made again: the answer would come out twice.
    """
    if routing is None or not routing.pinned:
        yield from send(routing)
        return
    locked = replace(routing, strict=True)
    began = time.monotonic()
    tries = 0
    while True:
        full: dict | None = None
        spoke = False
        for event in send(locked):
            if event["type"] == "error" and not spoke and worth_retrying(event) and not unreachable(event):
                full = event
                break
            spoke = spoke or event["type"] in ("delta", "writing")
            yield event
        if full is None:
            return
        tries += 1
        waited = time.monotonic() - began
        if waited >= hold:
            yield {**full, "kind": STILL_FULL, "message": _still_full(full, routing.pinned, waited)}
            return
        notice = {
            "type": "retrying",
            "attempt": tries,
            "message": str(full.get("message") or ""),
            "host": routing.pinned,
        }
        yield notice
        told = float(full.get("retry_after") or 0)
        # A little past the time it gave, which is a whole number of seconds rounded who knows how.
        pause = min(told, 60.0) + 0.5 if told else _PAUSES[min(tries, len(_PAUSES)) - 1]
        if _stopped_during(pause):
            yield notice  # so whoever drives the turn has the floor, and ends it
            yield {**full, "kind": STILL_FULL}
            return


def _stopped_during(seconds: float) -> bool:
    """Pause, and say whether the person stopped the turn meanwhile. Stop ends the pause at once."""
    switch = stopping.current(session_context.current())
    if switch is None:
        time.sleep(seconds)
        return False
    return switch.wait(seconds)


def _still_full(failure: dict, pinned: str, waited: float) -> str:
    return (
        f"{pinned} has been full for {max(1, round(waited / 60))} min, so this stopped rather than move "
        "to another host, which would bill the whole conversation again without its cache. Nothing "
        "earlier was lost: say 'carry on' to go on waiting, or pick another host in Settings. "
        f"It said: {failure.get('message') or ''}"
    )
