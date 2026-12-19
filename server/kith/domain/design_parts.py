"""A plain page's parts and palette, as the server puts them in front of a canvas frame.

A plain `.html` artboard says `<k-use name="card">` and `var(--ds-ink)`; a browser has heard of
neither. So the frame route expands each `<k-use>` into the part it names and puts the design
system's custom properties in a `:root` block before serving the page.

**A port, kept in step by a fixture.** The standalone checker
(`skills/designing-a-screen/scripts/check_design.py`) has the original. It stays standalone
because it is copied into `data/skills` and run with whatever `python3` is on PATH, so it cannot
import `kith`. Two copies of one expansion are the bug this surface keeps producing (two
renderers drawing two screens from one file), so both are held to
`ui/src/lib/design/expand.fixture.json` byte for byte: `test_the_server_parts_match_the_fixture`
for this one, `test_a_screen_uses_parts_by_reference` for the checker's.

**The tokens come with the checker's page ground.** `with_tokens` is the checker's
`_with_tokens`, line for line: Kith's nine and the system's `--ds-*` as `:root` custom
properties, plus the `html` background and `body` margin and colour, at the same place in the
page. The canvas and the checker must draw the same page, or the screenshot Kith judges by is a
different screen from the one on the canvas. `test_the_server_parts_match_the_fixture` holds the
two to the same output.

Pure: strings and dicts in, strings out. The caller resolves the system (`services.design_system`)
and passes `System.as_dict()`, or any dict of that shape.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

#: The palette the retired editor defined on a design's root, and the ground it drew it on: the
#: checker's `_TOKENS`, byte for byte. Without it every `var(--kith-…)` in an older design
#: resolves to nothing.
TOKENS = """:root{
  --kith-bg:#1a1713; --kith-line:#25221e; --kith-text:#eae5dd; --kith-dim:#a19a92;
  --kith-accent:#f1b65a; --kith-accent-soft:#352918; --kith-second:#5dd786;
  --kith-second-soft:#1d2e1f; --kith-muted:#26221f;
}
html{background:var(--kith-bg)} body{margin:0;color:var(--kith-text)}"""


# ── :root tokens ─────────────────────────────────────────────────────────────────────────────


def _px(value) -> str:
    """A number is pixels; anything already carrying a unit is left alone."""
    if isinstance(value, (int, float)):
        return f"{round(value)}px"
    return str(value)


def _font_stack(value) -> str:
    """One font role as a CSS value: a bare family is quoted, a written stack passes through."""
    if isinstance(value, dict):
        family = str(value.get("family") or "").strip()
        stack = str(value.get("stack") or "").strip()
        if not family:
            return stack
        quoted = family if ('"' in family or "'" in family or "," in family) else f'"{family}"'
        return f"{quoted}, {stack}" if stack else quoted
    text = str(value or "").strip()
    if not text:
        return ""
    return text if ('"' in text or "'" in text or "," in text) else f'"{text}", system-ui, sans-serif'


def token_block(system: Mapping | None) -> str:
    """The `<style>` the checker puts in front of a design: Kith's nine and their ground, then,
    when the system has colours, its `--ds-*` (colours, radii, fonts, type) and its surface as
    the page's background.
    """
    tokens = TOKENS
    if system and system.get("colors"):
        declared = [f"--ds-{name}:{value};" for name, value in system["colors"].items()]
        for name, value in (system.get("radius") or {}).items():
            declared.append(f"--ds-radius-{name}:{_px(value)};")
        for role, value in (system.get("fonts") or {}).items():
            emitted = _font_stack(value)
            if emitted:
                declared.append(f"--ds-font-{role}:{emitted};")
        for role, spec in (system.get("text") or {}).items():
            if not isinstance(spec, dict):
                continue
            if spec.get("size") is not None:
                declared.append(f"--ds-text-{role}-size:{_px(spec['size'])};")
            if spec.get("weight"):
                declared.append(f"--ds-text-{role}-weight:{spec['weight']};")
            if spec.get("tracking"):
                declared.append(f"--ds-text-{role}-tracking:{spec['tracking']};")

        ground = system["colors"].get("surface") or system["colors"].get("bg")
        page = f"html{{background:{ground}}}" if ground else ""
        tokens = tokens + "\n:root{" + " ".join(declared) + "}\n" + page
    return f"<style>{tokens}</style>"


#: What the parser does not read as tags: comments, and the insides of script, style and template.
#: An unclosed one runs to the end, as it does for the parser.
_OPAQUE = re.compile(r"<!--[\s\S]*?(?:-->|$)|<(script|style|template)\b[\s\S]*?(?:</\1\s*>|$)", re.I)


def masked(source: str) -> str:
    """`source` with every comment, script, style and template blanked to spaces, same length.

    So a `<head>` found in it is the page's head, not one in a leading comment (the bridge would
    land inside the comment) or in a script's string (the script would be cut in two), and its
    index is the index in `source`.
    """
    return _OPAQUE.sub(lambda m: " " * len(m.group(0)), source)


def with_tokens(source: str, system: Mapping | None = None) -> str:
    """The page with `token_block` in front of it, where the checker puts it.

    Right after the page's first `<head>`, else `<html>`, else `<!doctype html>` (each as
    written, in any case, in that order, and never inside a comment, script, style or template),
    else at the very start.
    """
    style = token_block(system)
    visible = masked(source)
    for marker in ("<head>", "<html>", "<!doctype html>"):
        hit = re.search(re.escape(marker), visible, re.I)
        if hit:
            return source[: hit.end()] + style + source[hit.end() :]
    return style + source


# ── <k-use>: parts a page references ─────────────────────────────────────────────────────────
#
# A line-for-line port of the checker's `_expand`, itself a port of `expandText` in
# `ui/src/lib/design/compose.ts`. Change all three together, and the fixture with them.

_TAG = re.compile(r"""<!--[\s\S]*?-->|<(/?)([a-zA-Z][\w:-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>""", re.ASCII)
_SELF_CLOSED = re.compile(r"""<(k-use|k-slot)\b((?:"[^"]*"|'[^']*'|[^>"'])*?)\s*/>""", re.I | re.ASCII)
_HOLE = re.compile(r"\{\{\s*([A-Za-z_][\w.-]{0,60})\s*\}\}", re.ASCII)
_NOTE = re.compile(r"^\s*<!--\s*use:\s*([\s\S]*?)-->", re.I)
_ATTR = re.compile(r"""([^\s"'=<>/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""")
_PROP = re.compile(r"^[a-z_][\w.-]{0,60}$", re.ASCII)
_RESERVED = {"name", "style", "class", "data-k"}
_MAX_DEPTH = 8
_STYLE_AT = re.compile(r"""\s*\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_CLASS_AT = re.compile(r"""\s*\bclass\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)


def _open_and_close(html: str) -> str:
    return _SELF_CLOSED.sub(lambda m: f"<{m.group(1)}{m.group(2)}></{m.group(1)}>", html)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _decode(text: str) -> str:
    return (
        text.replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )


def split_note(text: str) -> tuple[str, str]:
    """A part's `<!-- use: … -->` note and its markup."""
    match = _NOTE.match(text)
    if not match:
        return "", text.strip()
    return match.group(1).strip(), text[match.end() :].strip()


def _fill(html: str, props: dict) -> str:
    lower = {str(k).lower(): str(v) for k, v in props.items()}
    return _HOLE.sub(lambda m: _escape(lower.get(m.group(1).lower(), "")), html)


def _attributes(text: str) -> list[tuple[str, str]]:
    out = []
    for m in _ATTR.finditer(text):
        raw = (
            m.group(2)
            if m.group(2) is not None
            else m.group(3)
            if m.group(3) is not None
            else m.group(4) or ""
        )
        out.append((m.group(1).lower(), _decode(raw)))
    return out


def _props(attrs: list[tuple[str, str]]) -> dict:
    return {
        name: value
        for name, value in attrs
        if name not in _RESERVED and not name.startswith("data-k") and _PROP.match(name)
    }


def _next_use(html: str, start: int):
    opened = None
    depth = 0
    for m in _TAG.finditer(html, start):
        if m.group(0).startswith("<!--") or m.group(2).lower() != "k-use":
            continue
        if m.group(1) != "/":
            if opened is None:
                opened = m
            depth += 1
            continue
        depth -= 1
        if opened is not None and depth == 0:
            return opened.start(), opened.end(), m.start(), m.end(), opened.group(3) or ""
    if opened is not None:
        return opened.start(), opened.end(), len(html), len(html), opened.group(3) or ""
    return None


def _merge_style(base: str, extra: str) -> str:
    order: list[str] = []
    values: dict[str, str] = {}
    for text in (base, extra):
        for one in text.split(";"):
            if ":" not in one:
                continue
            prop, _, value = one.partition(":")
            prop, value = prop.strip(), value.strip()
            if not prop or not value:
                continue
            key = prop if prop.startswith("--") else prop.lower()
            if key not in values:
                order.append(key)
            values[key] = value
    return "; ".join(f"{key}: {values[key]}" for key in order)


def _dress_root(markup: str, style: str, classes: str, name: str) -> str:
    at = 0
    while True:
        m = _TAG.search(markup, at)
        if not m:
            return markup
        at = m.end()
        if m.group(0).startswith("<!--") or m.group(1) == "/":
            continue
        if m.group(2).lower() == "style":
            close = markup.lower().find("</style>", at)
            if close < 0:
                return markup
            at = close + 8
            continue
        attrs = m.group(3) or ""
        self_closed = attrs.rstrip().endswith("/")
        if self_closed:
            attrs = re.sub(r"\s*/\s*$", "", attrs)
        style_at = _STYLE_AT.search(attrs)
        nxt = attrs
        if style.strip():
            merged = _merge_style((style_at.group(1) or style_at.group(2) or "") if style_at else "", style)
            nxt = (
                nxt.replace(style_at.group(0), f' style="{merged}"', 1)
                if style_at
                else f'{nxt} style="{merged}"'
            )
        if classes.strip():
            class_at = _CLASS_AT.search(attrs)
            joined = " ".join(
                [(class_at.group(1) or class_at.group(2) or "") if class_at else "", classes]
            ).strip()
            current = _CLASS_AT.search(nxt)
            nxt = (
                nxt.replace(current.group(0), f' class="{joined}"', 1)
                if current
                else f'{nxt} class="{joined}"'
            )
        if not re.search(r"\bdata-k-component\s*=", nxt, re.I):
            nxt = f'{nxt} data-k-component="{name}"'
        rebuilt = f"<{m.group(2)}{nxt}{' /' if self_closed else ''}>"
        return markup[: m.start()] + rebuilt + markup[m.end() :]


def _missing(name: str, inner: str) -> str:
    return (
        f'<div data-k-missing="{_escape(name)}" style="border: 1px dashed #b42318; padding: 8px; '
        f'color: #b42318; font: 12px system-ui, sans-serif">Missing component: {_escape(name)}{inner}</div>'
    )


def expand(html: str, parts: Mapping[str, str], stack: tuple[str, ...] = ()) -> str:
    """Every `<k-use>` replaced by the part it names. `parts` maps a name to its markup.

    A part's markup may still carry its `<!-- use: … -->` note; it is dropped. An unknown name, a
    part that uses itself, or nesting past eight deep draws a labelled placeholder that keeps
    what was put inside it.
    """
    source = _open_and_close(html)
    out = []
    at = 0
    while True:
        hit = _next_use(source, at)
        if not hit:
            break
        start, open_end, close_start, end, attr_text = hit
        out.append(source[at:start])
        at = end
        attrs = _attributes(attr_text)
        found = dict(attrs)
        name = next((v for k, v in attrs if k == "name"), "")
        inner = expand(source[open_end:close_start], parts, stack)
        part = parts.get(name)
        if part is None or name in stack or len(stack) >= _MAX_DEPTH:
            out.append(_missing(name or "(no name)", inner))
            continue
        markup = _fill(split_note(part)[1], _props(attrs))
        markup = re.sub(
            r"<k-slot\b[^>]*></k-slot>",
            lambda _m, filling=inner: filling,
            _open_and_close(markup),
            flags=re.I,
        )
        markup = _dress_root(markup, found.get("style", ""), found.get("class", ""), name)
        out.append(expand(markup, parts, (*stack, name)))
    out.append(source[at:])
    return "".join(out)
