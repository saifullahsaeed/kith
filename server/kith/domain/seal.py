"""What a sealed frame may do — the one statement of it.

A plugin's surface is an opaque document Kith did not write, mounted in an iframe with no
same-origin, carrying a policy that denies it everything it does not need. `default-src 'none'`
is the whole of it — connect, frame, worker, form and object all inherit that denial, so a sealed
document cannot fetch, cannot open a socket and cannot embed anything. The exceptions are what a
drawing needs and none of them leave the page: inline style, inline script, and data-URI images,
fonts and media.

`'unsafe-eval'` is deliberately absent. There is no network to load a library from, so nothing
legitimate needs it, and leaving it out means the one construct that turns arbitrary text into
running code stays unavailable.

**Why this is a module rather than a constant in the route that serves surfaces.** It began as a
constant in the route that served the ```html canvas (since retired), and by the time plugins
wanted it there were already two copies — that one and a `<meta>` the interface baked into the
document — and they had drifted: the route's carried ``form-action 'none'`` and
``base-uri 'none'`` and the interface's carried neither, with nothing anywhere failing.

Here in `domain/` because it is structure with no I/O in it, and because it must be importable
from `services/plugins/documents.py` (rank 4) as well as any route.

The interface still states the `sandbox` half, in `ui/src/lib/seal.ts`;
`tests/test_the_seal_is_stated_once.py` reads it and asserts it agrees.

A canvas frame carries a wider policy, `canvas_policy`, because it loads files by URL rather than
arriving inlined; `tests/test_a_canvas_frame_is_sealed.py` pins that one.
"""

from __future__ import annotations

#: What the frame is allowed to do, as the `sandbox` attribute.
#:
#: `allow-scripts` and nothing else. Crucially **not** `allow-same-origin`: with both, the frame
#: shares the app's origin and can reach the backend with the session it already trusts, which is
#: the entire thing being prevented. The omissions matter too — no `allow-popups`, so it cannot
#: open a window; no `allow-top-navigation`, so it cannot replace the app; no `allow-forms`, so
#: there is nothing to submit; no `allow-modals`, so `alert` does nothing rather than freezing
#: the thread it was called from.
FRAME_SANDBOX = "allow-scripts"

#: The directives, in order. A tuple rather than a joined string so a test can compare sets
#: without parsing, and so the order — which is the byte sequence a `<meta>` carries — is stated
#: once rather than implied by two `join` calls.
DIRECTIVES = (
    "default-src 'none'",
    "style-src 'unsafe-inline'",
    "script-src 'unsafe-inline'",
    "img-src data: blob:",
    "font-src data:",
    "media-src data: blob:",
    "form-action 'none'",
    "base-uri 'none'",
)

POLICY = "; ".join(DIRECTIVES)


#: Where a frame's stylesheets and fonts may come from besides its ticket (ruling F1'): the
#: common font CDNs. Not `https:`, which would be a way out: `img-src` and `connect-src` stay on
#: the ticket, so before F1 a frame had no outbound channel at all, and a stylesheet or font URL
#: on any host can carry what the frame read. These hosts' logs are not readable by a page's
#: author. A page that links a font from a host not here falls back to the system font; add hosts
#: as they come up, and keep `check_design.py`'s copy equal.
FONT_HOSTS = (
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
    "use.typekit.net",
    "p.typekit.net",
    "fonts.bunny.net",
    "rsms.me",
    "api.fontshare.com",
    "cdn.fontshare.com",
)


def canvas_policy(ticket_base: str) -> str:
    """What a canvas frame may do: the seal above, opened to its own ticket, and to the common
    font CDNs for stylesheets and fonts only.

    A canvas artboard is not a single inlined document like a plugin surface. It loads files
    beside it (stylesheets, images, fonts, our runtime as `./support.js`) and may `fetch` its own
    `.json`, all under the ticket URL that served it. So `ticket_base` is that absolute URL,
    `<origin>/api/canvas/frame/<ticket>/`, and it is the only place anything else may come from.

    **Stylesheets and fonts may come from the font CDNs in `FONT_HOSTS`** (rulings F1, F1'): a
    page that links its typeface from a CDN (jsDelivr, Google Fonts) must draw in it, or it is not
    the page that was designed. Named hosts, never `https:`: any host would be a channel out for
    whatever the frame can read, and these are hosts whose logs a page's author cannot read.
    Scripts, `fetch`, images, frames and forms stay on the ticket.

    **Never `'self'`.** The frame's documents come from the API's origin, so `'self'` would name
    every route on it. A path-scoped source names only this ticket. No `'unsafe-eval'` either:
    the runtime compiles a component by inserting an inline `<script>`, which `'unsafe-inline'`
    allows, so nothing legitimate needs eval.

    **`sandbox allow-scripts` travels with the document.** The iframe's `sandbox` attribute
    seals a frame only while it is in that iframe. Opened as a top-level page (a new tab, a
    browser driven to the URL) it would run on the API's origin and could `window.open('/')`,
    the page that carries the token, and script it as same-origin. The directive gives the
    document an opaque origin wherever it is opened. It matches `FRAME_SANDBOX`, so in the iframe
    it changes nothing.

    `ticket_base` lands in a header, so anything that could end a source list is refused.
    """
    if not ticket_base or any(ch in ticket_base for ch in " \t\r\n;,'\""):
        raise ValueError(f"not a ticket URL: {ticket_base!r}")
    b = ticket_base
    cdns = " ".join(f"https://{host}" for host in FONT_HOSTS)
    return "; ".join(
        (
            "default-src 'none'",
            f"script-src {b} 'unsafe-inline'",
            f"style-src {b} 'unsafe-inline' {cdns}",
            f"font-src {b} {cdns} data:",
            f"img-src {b} data: blob:",
            f"media-src {b} data: blob:",
            f"connect-src {b}",
            "frame-src 'none'",
            "form-action 'none'",
            "base-uri 'none'",
            f"sandbox {FRAME_SANDBOX}",
        )
    )


#: A ceiling on one sealed document.
#:
#: Set for the retired canvas, whose pages ran 4-6 KB, and small enough that a runaway reply cannot park a large object in memory.
#:
#: **Inherited by plugin surfaces and not yet measured for them.** A plugin document is built by
#: inlining its own assets, so it is a different distribution entirely: a surface with a font and
#: a few images could approach this legitimately where a drawing never would. Marked here rather
#: than quietly re-used, and it is one of three provisional numbers the plugin work owes a
#: measurement.
MAX_BYTES = 2_000_000
