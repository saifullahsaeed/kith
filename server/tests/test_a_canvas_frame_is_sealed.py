"""A canvas frame is a sealed page served by URL, and the ticket in that URL is its only gate.

Every artboard is an `<iframe sandbox="allow-scripts">` running HTML the model wrote, possibly
carrying text fetched from the web. So the frame route is the boundary, and these pin it:

- what a frame may load is named by the policy, which names the ticket and never `'self'`;
- a path in a frame URL never leaves the canvas folder (or, for an ad-hoc view, its files);
- a ticket is stateless (it survives a restart) and unforgeable (a wrong MAC is a 404);
- a frame needs no token, and nothing else under `/api/` answers a cross-site request, token or
  not — because in dev the Vite proxy adds the token to every `/api` request, a frame's own
  `fetch("/api/conversations")` would otherwise be answered.
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

import pytest

import kith.settings as settings
from kith.api import auth
from kith.domain import seal
from kith.services import canvas_frames, canvas_layout, canvases

BRIDGE = "window.__kithBridge = 1;"
SUPPORT = "window.__dc = {runtime: true};"


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch) -> Path:
    """A stand-in for the built runtime bundle (`ui/dist-dc/`), which later tasks build."""
    folder = tmp_path / "dist-dc"
    folder.mkdir()
    (folder / "bridge.js").write_text(BRIDGE)
    (folder / "support.js").write_text(SUPPORT)
    # Both: the variable is what a fresh process reads, the attribute is what this one reads
    # (settings resolves once, at import). setenv also means create_app's setdefault cannot leak
    # this temp path into the rest of the run.
    monkeypatch.setenv("KITH_DC_RUNTIME", str(folder))
    monkeypatch.setattr(settings, "DC_RUNTIME", folder)
    return folder


@pytest.fixture
def client(runtime, monkeypatch):
    # The token cache outlives the data folder a previous test pointed it at; clearing it makes
    # this app write and use the token in this run's data folder.
    monkeypatch.setattr(auth, "_cached", None)
    from kith.app import create_app

    return create_app().test_client()


@pytest.fixture
def headers(client) -> dict:
    return {auth.HEADER: auth.token(settings.DATA_DIR)}


@pytest.fixture
def canvas():
    made = canvases.open_or_create("Sealed")
    (made.folder / "a.html").write_text(
        "<!doctype html><html><head><title>A</title></head><body><p>hello</p></body></html>"
    )
    return made


@pytest.fixture
def places(tmp_path, monkeypatch):
    """This test's own workspace and home folder: which folders open what is below a listed page
    is decided by them (ruling I3)."""
    from types import SimpleNamespace

    workspace, home = tmp_path / "ws", tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    monkeypatch.setenv("KITH_WORKSPACE", str(workspace))
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(workspace))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return SimpleNamespace(workspace=workspace, home=home)


def _ticket(client, headers, **body) -> dict:
    answer = client.post("/api/canvas/ticket", json=body, headers=headers)
    assert answer.status_code == 200, answer.get_json()
    return answer.get_json()


def _base_in_policy(policy: str) -> str:
    hit = re.search(r"script-src (\S+) 'unsafe-inline'", policy)
    assert hit, policy
    return hit.group(1)


# ------------------------------------------------------------------------------------ policy


#: The font CDNs, as ruling F1' names them.
CDNS = (
    "https://fonts.googleapis.com https://fonts.gstatic.com https://cdn.jsdelivr.net https://unpkg.com "
    "https://cdnjs.cloudflare.com https://use.typekit.net https://p.typekit.net https://fonts.bunny.net "
    "https://rsms.me https://api.fontshare.com https://cdn.fontshare.com"
)


def test_the_policy_is_the_stated_string():
    base = "http://127.0.0.1:8611/api/canvas/frame/sealed.abc/"
    assert seal.canvas_policy(base) == (
        "default-src 'none'; "
        f"script-src {base} 'unsafe-inline'; "
        f"style-src {base} 'unsafe-inline' {CDNS}; "
        f"font-src {base} {CDNS} data:; "
        f"img-src {base} data: blob:; "
        f"media-src {base} data: blob:; "
        f"connect-src {base}; "
        "frame-src 'none'; form-action 'none'; base-uri 'none'; "
        "sandbox allow-scripts"
    )


def _sources(policy: str) -> dict[str, list[str]]:
    return {d.split()[0]: d.split()[1:] for d in (one.strip() for one in policy.split(";")) if d}


def test_stylesheets_and_fonts_come_from_the_font_cdns_and_nothing_else_does():
    """A page that links its typeface from a CDN draws in it (F1), but only from the font CDNs
    (F1'): `https:` alone would be a channel out for whatever the frame read, since img-src and
    connect-src are on the ticket. Scripts, fetches, images, frames and forms stay on the ticket."""
    base = "http://127.0.0.1:8611/api/canvas/frame/sealed.abc/"
    policy = seal.canvas_policy(base)
    sources = _sources(policy)

    hosts = [f"https://{host}" for host in seal.FONT_HOSTS]
    assert hosts == CDNS.split()
    assert sources["style-src"] == [base, "'unsafe-inline'", *hosts]
    assert sources["font-src"] == [base, *hosts, "data:"]
    # Never the whole web, under any spelling.
    for source in (one for values in sources.values() for one in values):
        assert source not in ("https:", "http:", "*", "https://*", "http://*"), source
        assert "*" not in source, source
    for directive in ("script-src", "connect-src", "img-src", "media-src"):
        assert sources[directive][0] == base, directive
        web = [one for one in sources[directive] if one.startswith("http") and one != base]
        assert not web, (directive, web)
    assert sources["default-src"] == ["'none'"]
    assert sources["frame-src"] == ["'none'"]
    assert sources["form-action"] == ["'none'"]
    assert "'unsafe-eval'" not in sources["script-src"]


def test_a_frame_opened_on_its_own_is_still_sealed(client, headers, canvas):
    """The iframe's `sandbox` attribute only holds inside the iframe. Opened as a top-level page,
    the document must still get an opaque origin, or it runs on the API's and can script the
    token-carrying page it opens. So the policy carries the sandbox too, the same one the frame
    is mounted with."""
    ticket = _ticket(client, headers, slug=canvas.slug)

    policy = client.get(ticket["base"] + "a.html").headers["Content-Security-Policy"]

    directives = [one.strip() for one in policy.split(";")]
    assert directives[-1] == f"sandbox {seal.FRAME_SANDBOX}" == "sandbox allow-scripts"
    assert "allow-same-origin" not in policy
    assert "allow-popups" not in policy and "allow-top-navigation" not in policy


def test_a_frame_is_served_with_the_canvas_policy(client, headers, canvas):
    ticket = _ticket(client, headers, slug=canvas.slug)
    assert ticket["base"] == f"/api/canvas/frame/{ticket['ticket']}/"

    answer = client.get(ticket["base"] + "a.html")

    assert answer.status_code == 200
    policy = answer.headers["Content-Security-Policy"]
    # The test client addresses the server as http://localhost/.
    assert policy == seal.canvas_policy("http://localhost" + ticket["base"])
    assert "'self'" not in policy, "self would cover the whole API origin"
    assert "unsafe-eval" not in policy
    assert answer.headers["Access-Control-Allow-Origin"] == "*"
    assert answer.headers["Cache-Control"] == "no-store"
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert answer.mimetype == "text/html"

    body = answer.get_data(as_text=True)
    head = re.search(r"<head[^>]*>", body)
    assert head, body
    assert body[head.end() :].startswith(f"<script>{BRIDGE}</script>"), body
    assert "<p>hello</p>" in body


def test_the_plugin_policy_is_unchanged():
    assert seal.POLICY == (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "img-src data: blob:; font-src data:; media-src data: blob:; form-action 'none'; "
        "base-uri 'none'"
    )


def test_the_policy_names_the_forwarded_host(client, headers, canvas):
    ticket = _ticket(client, headers, slug=canvas.slug)

    through_vite = client.get(ticket["base"] + "a.html", headers={"X-Forwarded-Host": "127.0.0.1:8610"})
    assert through_vite.status_code == 200
    assert _base_in_policy(through_vite.headers["Content-Security-Policy"]).startswith(
        "http://127.0.0.1:8610/"
    )

    # A name this server does not answer to is not believed.
    forged = client.get(ticket["base"] + "a.html", headers={"X-Forwarded-Host": "evil.example"})
    assert _base_in_policy(forged.headers["Content-Security-Policy"]).startswith("http://localhost/")


# ------------------------------------------------------------------------------------ paths


def test_frame_paths_cannot_leave_the_canvas(client, headers, canvas, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET")
    (canvas.folder / "link.css").symlink_to(outside)
    ticket = _ticket(client, headers, slug=canvas.slug)

    for rel in ("../x", "%2e%2e/x", "/etc/passwd", "link.css", "../../outside.txt"):
        answer = client.get(ticket["base"] + rel)
        assert answer.status_code == 404, (rel, answer.status_code)
        assert b"SECRET" not in answer.data
        assert b"root:" not in answer.data

    # And at the function, so a routing 404 or a redirect cannot pass for a refusal.
    for rel in ("../x", "/etc/passwd", "link.css", "sub/../../x", "../../outside.txt", str(outside)):
        assert canvas_frames.resolve(ticket["ticket"], rel) is None, rel
    assert canvas_frames.resolve(ticket["ticket"], "a.html") == (canvas.folder / "a.html").resolve()


# ------------------------------------------------------------------------------------ tickets


def test_a_forged_or_unknown_ticket_is_404(client, headers, canvas):
    other = canvases.open_or_create("Other")
    (other.folder / "a.html").write_text("<p>other</p>")
    good = _ticket(client, headers, slug=canvas.slug)["ticket"]
    theirs = _ticket(client, headers, slug=other.slug)["ticket"]

    name, mac = good.split(".")
    flipped = name + "." + ("A" if mac[0] != "A" else "B") + mac[1:]
    assert client.get(f"/api/canvas/frame/{flipped}/a.html").status_code == 404
    # Another slug's MAC does not open this slug.
    borrowed = canvas.slug + "." + theirs.split(".")[1]
    assert client.get(f"/api/canvas/frame/{borrowed}/a.html").status_code == 404
    # Nonsense, and a ticket that is not ASCII, are refusals rather than errors.
    assert client.get("/api/canvas/frame/nonsense/a.html").status_code == 404
    assert client.get(f"/api/canvas/frame/{name}.{'é' * 32}/a.html").status_code == 404

    # An ad-hoc id whose record is gone.
    files = Path(canvas.folder.parent.parent) / "loose"
    files.mkdir()
    (files / "x.html").write_text("<p>x</p>")
    adhoc = _ticket(client, headers, files=[str(files / "x.html")])["ticket"]
    assert client.get(f"/api/canvas/frame/{adhoc}/x.html").status_code == 200
    record = canvases.ROOT() / ".adhoc" / (adhoc.split(".")[0].removeprefix("adhoc-") + ".json")
    assert record.is_absolute() and record.is_relative_to(canvases.ROOT()) and record.is_file()
    record.unlink()
    assert client.get(f"/api/canvas/frame/{adhoc}/x.html").status_code == 404


def test_a_ticket_survives_a_restart(client, canvas):
    first = canvas_frames.ticket_for(canvas.slug)
    try:
        importlib.reload(canvas_frames)
        assert canvas_frames.ticket_for(canvas.slug) == first
        assert canvas_frames.resolve(first, "a.html") == (canvas.folder / "a.html").resolve()
        assert client.get(f"/api/canvas/frame/{first}/a.html").status_code == 200
    finally:
        importlib.reload(canvas_frames)


def test_an_adhoc_ticket_serves_its_pages_folders_and_nothing_else(client, headers, places, canvas):
    """A listed page's folder, and below it, is what its page reaches for: a `<dc-import>`ed
    sibling, a stylesheet, `fonts/` (ruling F3), here in the workspace (I3). Not dot-names, not
    links out, not `.json`/`.js` (a page listed from a project's root sits above `package.json`
    and the source), and nothing above the folder."""
    tmp_path = places.workspace
    screens = tmp_path / "proj" / "screens"
    (screens / "sub").mkdir(parents=True)
    (screens / "fonts").mkdir()
    (screens / ".git").mkdir()
    (screens / "a.html").write_text('<html><head><link rel="stylesheet" href="style.css"></head></html>')
    (screens / "style.css").write_text("body { color: red }")
    (screens / "b.html").write_text("<p>not listed</p>")
    (screens / "fonts" / "u.woff2").write_bytes(b"wOF2")
    (screens / ".env").write_text("KEY=secret")
    (screens / ".git" / "x.css").write_text("p {}")
    (screens / "sub" / "deep.css").write_text("p {}")
    (screens / "sub" / ".secret.css").write_text("p {}")
    (screens / "notes.txt").write_text("SECRET")
    # A page listed from a project's root sits beside these; frame script must not read them.
    (screens / "package.json").write_text('{"name": "secret"}')
    (screens / "app.js").write_text("window.secret = 1;")
    (screens / "escape.css").symlink_to(tmp_path / "proj" / "outside.css")
    (screens / "linked").symlink_to(tmp_path / "proj", target_is_directory=True)
    (tmp_path / "proj" / "outside.css").write_text("SECRET")

    answer = _ticket(client, headers, files=[str(screens / "a.html")])
    ticket, base = answer["ticket"], answer["base"]
    assert ticket.startswith("adhoc-")

    page = client.get(base + "a.html")
    assert page.status_code == 200
    assert page.get_data(as_text=True).count(BRIDGE) == 1
    style = client.get(base + "style.css")
    assert style.status_code == 200 and style.mimetype == "text/css"
    sibling = client.get(base + "b.html")
    assert sibling.status_code == 200 and sibling.get_data(as_text=True).count(BRIDGE) == 1
    assert client.get(base + "sub/deep.css").status_code == 200
    assert client.get(base + "fonts/u.woff2").status_code == 200
    for refused in (
        ".env",
        ".git/x.css",
        "sub/.secret.css",
        "notes.txt",
        "escape.css",
        "linked/outside.css",
        "../outside.css",
        "%2e%2e/outside.css",
        "package.json",
        "app.js",
    ):
        assert client.get(base + refused).status_code == 404, refused
        assert canvas_frames.resolve(ticket, refused) is None, refused


def test_a_page_outside_where_work_lives_opens_only_what_is_beside_it(client, headers, places, canvas):
    """A page in `~/Downloads` is beside its siblings, and opens nothing below its folder (I3):
    listed from there, a subtree is whatever happens to be on the disk."""
    loose = places.home / "Downloads" / "look"
    (loose / "fonts").mkdir(parents=True)
    (loose / "a.html").write_text('<x-dc><dc-import name="b"></dc-import></x-dc>')
    (loose / "b.dc.html").write_text("<x-dc><p>b</p></x-dc>")
    (loose / "style.css").write_text("p {}")
    (loose / "fonts" / "u.woff2").write_bytes(b"wOF2")

    base = _ticket(client, headers, files=[str(loose / "a.html")])["base"]
    assert client.get(base + "style.css").status_code == 200
    assert client.get(base + "b.dc.html").status_code == 200
    assert client.get(base + "fonts/u.woff2").status_code == 404


def test_a_page_in_the_workspace_or_a_project_opens_its_subtree(client, headers, places, tmp_path):
    from kith.api.routes import workspace as workspace_routes
    from kith.infra.db import repositories as repo

    inside = places.workspace / "site"
    project = tmp_path / "elsewhere" / "app"
    for folder in (inside, project):
        (folder / "fonts").mkdir(parents=True)
        (folder / "a.html").write_text("<p>a</p>")
        (folder / "fonts" / "u.woff2").write_bytes(b"wOF2")
    # Not yet a project: beside only.
    outside = _ticket(client, headers, files=[str(project / "a.html")])["base"]
    assert client.get(outside + "fonts/u.woff2").status_code == 404
    repo.projects.add_project(workspace_routes.AGENT_DB_PATH, "App", "", str(project.parent))

    for folder in (inside, project):
        base = _ticket(client, headers, files=[str(folder / "a.html")])["base"]
        assert client.get(base + "fonts/u.woff2").status_code == 200, folder


def test_a_page_in_a_folder_that_holds_everything_opens_only_what_is_beside_it(
    client, headers, places, monkeypatch
):
    """Not the workspace's own root (it holds every project), and not a temp root, even one in
    the workspace (I3)."""
    import tempfile

    temp = places.workspace / "tmp"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    for folder in (places.workspace, temp):
        (folder / "deep").mkdir(parents=True, exist_ok=True)
        (folder / "page.html").write_text("<p>a</p>")
        (folder / "beside.css").write_text("p {}")
        (folder / "deep" / "x.css").write_text("p {}")
        base = _ticket(client, headers, files=[str(folder / "page.html")])["base"]
        assert client.get(base + "beside.css").status_code == 200, folder
        assert client.get(base + "deep/x.css").status_code == 404, folder


def test_a_data_folder_below_a_listed_page_stays_closed(client, headers, places, monkeypatch):
    """A page listed above a data folder opens its subtree, but never the data folder in it: one
    with an `api.token`, whoever's it is, or a checkout's `server/data` (I1), in any case."""
    site = places.workspace / "site"
    (site / "data" / "browser").mkdir(parents=True)
    (site / "data" / "api.token").write_text("secret")
    (site / "data" / "browser" / "x.png").write_bytes(b"PNG")
    checkout = site / "server"
    (checkout / "data" / "browser").mkdir(parents=True)
    (checkout / "data" / "browser" / "y.png").write_bytes(b"PNG")
    monkeypatch.setattr(settings, "SERVER_ROOT", checkout)
    (site / "img").mkdir()
    (site / "img" / "z.png").write_bytes(b"PNG")
    (site / "a.html").write_text("<p>a</p>")

    base = _ticket(client, headers, files=[str(site / "a.html")])["base"]
    assert client.get(base + "img/z.png").status_code == 200
    for refused in (
        "data/browser/x.png",
        "DATA/browser/x.png",
        "server/data/browser/y.png",
        "data/api.token",
    ):
        assert client.get(base + refused).status_code == 404, refused


def test_any_listed_folder_that_grants_a_path_serves_it(client, headers, tmp_path):
    """Two listed pages share a parent above a dotted folder one of them is in: the dotted one's
    stylesheet is beside its own page, though the shared parent would not open it (I2)."""
    w = tmp_path / "w"
    screens = w / "app" / ".kith" / "screens"
    screens.mkdir(parents=True)
    (w / "about.html").write_text('<x-dc><dc-import name="legal"></dc-import></x-dc>')
    (w / "legal.dc.html").write_text("<x-dc><p>terms</p></x-dc>")
    (screens / "a.html").write_text('<link rel="stylesheet" href="style.css">')
    (screens / "style.css").write_text("p {}")

    base = _ticket(client, headers, files=[str(w / "about.html"), str(screens / "a.html")])["base"]
    assert client.get(base + "app/.kith/screens/style.css").status_code == 200
    assert client.get(base + "legal.dc.html").status_code == 200


def test_odd_names_are_refused_over_http(client, headers, places, canvas):
    """A name in other case (a Mac's volume finds `x.html` for it), a trailing `/`, and a NUL."""
    site = places.workspace / "odd"
    (site / "fonts").mkdir(parents=True)
    (site / "a.html").write_text("<p>a</p>")
    (site / "x.html").write_text("<p>x</p>")
    (site / "fonts" / "u.woff2").write_bytes(b"wOF2")
    base = _ticket(client, headers, files=[str(site / "a.html")])["base"]
    assert client.get(base + "x.html").status_code == 200
    assert client.get(base + "fonts/u.woff2").status_code == 200
    for odd in (
        "x.HTML",
        "X.html",
        "FONTS/u.woff2",
        "x.html/",
        "fonts/",
        "a.html/",
        "x.html%00",
        "x.html%00.css",
        "a.html%00",
    ):
        answer = client.get(base + odd)
        assert answer.status_code in (400, 404), odd
        assert answer.headers.get("Access-Control-Allow-Origin") != "*", odd
    sealed = _ticket(client, headers, slug=canvas.slug)["base"]
    for odd in ("a.html/", "a.html%00", "a.html%00.css"):
        assert client.get(sealed + odd).status_code in (400, 404), odd


def test_a_sibling_component_is_served_as_a_canvas_serves_it(client, headers, tmp_path, canvas):
    """A `<dc-import>` fetches its sibling cross-origin from a sealed frame: it needs the same
    ACAO and nosniff a canvas ticket sends, or the import fails with "1 error" (F3)."""
    work = tmp_path / "work" / "screens"
    work.mkdir(parents=True)
    (work / "signin.dc.html").write_text('<x-dc><dc-import src="legal.dc.html"></dc-import></x-dc>')
    (work / "legal.dc.html").write_text("<x-dc><p>Terms</p></x-dc>")
    (tmp_path / "work" / "secret.dc.html").write_text("<x-dc><p>above</p></x-dc>")

    answer = _ticket(client, headers, files=[str(work / "signin.dc.html")])
    ticket, base = answer["ticket"], answer["base"]
    sibling = client.get(base + "legal.dc.html")
    assert sibling.status_code == 200
    assert sibling.headers["Access-Control-Allow-Origin"] == "*"
    assert sibling.headers["X-Content-Type-Options"] == "nosniff"
    assert sibling.headers["Content-Security-Policy"] == seal.canvas_policy("http://localhost" + base)
    for escape in (
        "../secret.dc.html",
        "%2e%2e/secret.dc.html",
        "..%2fsecret.dc.html",
        "./../secret.dc.html",
    ):
        refused = client.get(base + escape)
        assert refused.status_code == 404, escape
        # Not readable by a frame: a sealed frame's origin is "null", and only `*` lets it read.
        assert refused.headers.get("Access-Control-Allow-Origin") != "*", escape
        assert canvas_frames.resolve(ticket, escape) is None, escape


def test_an_adhoc_page_that_declares_no_size_is_a_fill_page(client, headers, tmp_path, canvas):
    """A standalone page nobody sized is a page frame 1440 wide that grows to its content, and
    the window may widen it once to its content (F2). A page that declares a size keeps it."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "plain.html").write_text("<p>a long page</p>")
    (work / "phone.html").write_text('<body data-k-frame="390x844"><p>phone</p></body>')
    (work / "card.dc.html").write_text(
        """<x-dc data-props='{"$preview": "600x400"}'></x-dc><script type="text/dc-component"></script>"""
    )
    index = _ticket(
        client,
        headers,
        files=[str(work / "plain.html"), str(work / "phone.html"), str(work / "card.dc.html")],
    )["index"]
    plain, phone, card = (index["boards"][name] for name in ("plain.html", "phone.html", "card.dc.html"))

    # One row, in name order.
    gap = canvas_layout.GAP
    assert (card["x"], card["w"], card["h"]) == (0, 600, 400)
    assert (phone["x"], phone["w"], phone["h"]) == (600 + gap, 390, 844)
    assert (plain["x"], plain["w"], plain["h"]) == (600 + 390 + 2 * gap, canvas_frames.ADHOC_PAGE_WIDTH, 900)
    assert plain["expand"] == "fill" and plain["widens"] is True
    for declared in (phone, card):
        assert "expand" not in declared and "widens" not in declared


def test_an_adhoc_view_lists_only_pages(client, headers, tmp_path, monkeypatch):
    """The paths come from the model. A listed `api.token` was once served to anything that asked."""
    from kith.infra import api_token

    data = tmp_path / "data"
    monkeypatch.setattr(settings, "DATA_DIR", data)
    api_token.read_or_create(data)
    (data / "inside.html").write_text("<p>in the data folder</p>")
    work = tmp_path / "work"
    (work / ".hidden").mkdir(parents=True)
    (work / "a.html").write_text("<p>a</p>")
    (work / ".env").write_text("KEY=secret")
    (work / "secret.txt").write_text("SECRET")
    (work / ".hidden" / "b.html").write_text("<p>hidden</p>")
    (work / "alias.html").symlink_to(work / "secret.txt")

    for bad in (
        data / "api.token",
        work / ".env",
        work / "secret.txt",
        data / "inside.html",
        work / ".hidden" / "b.html",
        work / "alias.html",
    ):
        answer = client.post(
            "/api/canvas/ticket", json={"files": [str(work / "a.html"), str(bad)]}, headers=headers
        )
        assert answer.status_code == 400, (bad, answer.get_json())
        assert answer.get_json()["error"], bad
    assert not (canvases.ROOT() / canvas_frames.ADHOC_DIR).exists() or not any(
        (canvases.ROOT() / canvas_frames.ADHOC_DIR).iterdir()
    ), "nothing refused was recorded"

    # A page in `.kith/screens`, and a page in capitals, are pages.
    (work / ".kith" / "screens").mkdir(parents=True)
    (work / ".kith" / "screens" / "a.html").write_text("<p>kept</p>")
    (work / "B.HTM").write_text("<title>Bee &amp; co</title><p>b</p>")
    fine = _ticket(client, headers, files=[str(work / ".kith" / "screens" / "a.html"), str(work / "B.HTM")])
    assert client.get(fine["base"] + ".kith/screens/a.html").status_code == 200
    assert client.get(fine["base"] + "B.HTM").status_code == 200
    assert fine["index"]["order"] == [".kith/screens/a.html", "B.HTM"]
    board = fine["index"]["boards"]["B.HTM"]
    width = canvas_frames.ADHOC_PAGE_WIDTH
    assert (board["x"], board["w"], board["title"]) == (width + canvas_layout.GAP, width, "Bee & co")


def test_a_deleted_page_leaves_the_rest_of_the_view_open(client, headers, tmp_path):
    """One screen deleted since the turn that showed it: the others still open, and it is listed
    as missing so the pane draws its placeholder. Only a view with nothing left is refused."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.html").write_text("<title>Kept</title><p>a</p>")
    (work / "b.html").write_text("<p>b</p>")
    (work / "b.html").unlink()

    given = _ticket(client, headers, files=[str(work / "a.html"), str(work / "b.html")])
    assert given["ticket"].startswith("adhoc-")
    assert given["index"]["order"] == ["a.html", "b.html"]
    assert given["index"]["boards"]["b.html"]["missing"] is True
    assert "missing" not in given["index"]["boards"]["a.html"]
    assert client.get(given["base"] + "a.html").status_code == 200
    assert client.get(given["base"] + "b.html").status_code == 404

    # The other refusals still hold beside a missing file.
    (work / ".hidden").mkdir()
    (work / ".hidden" / "c.html").write_text("<p>hidden</p>")
    (work / "notes.txt").write_text("notes")
    for bad in (work / ".hidden" / "c.html", work / "notes.txt", work / ".hidden" / "gone.html"):
        answer = client.post(
            "/api/canvas/ticket",
            json={"files": [str(work / "a.html"), str(work / "b.html"), str(bad)]},
            headers=headers,
        )
        assert answer.status_code == 400, (bad, answer.get_json())

    # Nothing left: refused, and it says which.
    answer = client.post("/api/canvas/ticket", json={"files": [str(work / "b.html")]}, headers=headers)
    assert answer.status_code == 400
    assert "b.html is not a file that exists" in answer.get_json()["error"]


def test_agents_worktrees_are_open_and_the_rest_of_the_data_folder_is_not(
    client, headers, tmp_path, monkeypatch
):
    """Agents design too, in their worktrees under `DATA_DIR/agents/<id>/`; everything else in
    the data folder (the token, the databases, config) stays closed. Kith's own dev checkouts
    live under `.worktrees/`, which opens like `.kith`; any other hidden folder does not."""
    from kith.infra import api_token
    from kith.infra.workspace import worktrees

    data = tmp_path / "data"
    monkeypatch.setattr(settings, "DATA_DIR", data)
    api_token.read_or_create(data)
    agent = data / worktrees.WORKTREE_DIR / "a1b2" / "screens"
    agent.mkdir(parents=True)
    (agent / "a.html").write_text("<p>an agent's screen</p>")
    (agent / "look.css").write_text("p {}")
    (data / "x.html").write_text("<p>loose in the data folder</p>")
    (data / worktrees.WORKTREE_DIR / "loose.html").write_text("<p>not in an agent's worktree</p>")
    repo = tmp_path / "repo" / ".worktrees" / "b" / ".kith" / "screens"
    repo.mkdir(parents=True)
    (repo / "a.html").write_text("<p>a dev checkout's screen</p>")
    ssh = tmp_path / "home" / ".ssh"
    ssh.mkdir(parents=True)
    (ssh / "a.html").write_text("<p>hidden</p>")

    for good, rel in ((agent / "a.html", "a.html"), (repo / "a.html", "a.html")):
        ticket = _ticket(client, headers, files=[str(good)])
        assert client.get(ticket["base"] + rel).status_code == 200, good
    beside = _ticket(client, headers, files=[str(agent / "a.html")])
    assert client.get(beside["base"] + "look.css").status_code == 200

    for bad in (
        data / "api.token",
        data / "x.html",
        data / worktrees.WORKTREE_DIR / "loose.html",
        ssh / "a.html",
    ):
        answer = client.post("/api/canvas/ticket", json={"files": [str(bad)]}, headers=headers)
        assert answer.status_code == 400, (bad, answer.get_json())


def test_the_data_folder_is_refused_in_any_case(client, headers, tmp_path, monkeypatch):
    """On a case-insensitive volume `DATA/x.html` is `data/x.html`; the refusal is by identity."""
    data = tmp_path / "kithdata"
    data.mkdir()
    (data / "inside.html").write_text("<p>in the data folder</p>")
    other = tmp_path / "KITHDATA"
    if not other.exists():
        pytest.skip("this volume is case-sensitive: KITHDATA is another folder")
    monkeypatch.setattr(settings, "DATA_DIR", data)

    answer = client.post("/api/canvas/ticket", json={"files": [str(other / "inside.html")]}, headers=headers)

    assert answer.status_code == 400, answer.get_json()
    assert "data folder" in answer.get_json()["error"]

    agent = data / "agents" / "a1" / "screens"
    agent.mkdir(parents=True)
    (agent / "a.html").write_text("<p>an agent's screen</p>")
    (data / "agents" / "x.html").write_text("<p>loose</p>")
    opened = client.post(
        "/api/canvas/ticket",
        json={"files": [str(other / "AGENTS" / "a1" / "screens" / "a.html")]},
        headers=headers,
    )
    loose = client.post(
        "/api/canvas/ticket", json={"files": [str(other / "AGENTS" / "x.html")]}, headers=headers
    )
    assert opened.status_code == 200, opened.get_json()
    assert loose.status_code == 400, loose.get_json()


def test_an_adhoc_index_lays_pages_out_as_a_canvas_does(tmp_path):
    """The ad-hoc row is laid out here, not by `canvas_layout.add`; for the `.html` pages `add`
    takes, the two agree board for board when the pages declare their size. (One that declares
    none is a fill page here, and a plain 1200 artboard on a canvas: see the test above.)"""
    work = tmp_path / "work"
    (work / "nested").mkdir(parents=True)
    (work / "a.html").write_text(
        '<title> Home &amp; away </title><body data-k-frame="1200x900"><p>a</p></body>'
    )
    (work / "b.dc.html").write_text(
        """<x-dc data-props='{"$preview": "1440x2000"}'></x-dc><script type="text/dc-component"></script>"""
    )
    (work / "nested" / "c.html").write_text('<body data-k-frame="390x844"><p>no title</p></body>')
    files = [work / "a.html", work / "b.dc.html", work / "nested" / "c.html"]
    where = canvas_frames.scope(canvas_frames.adhoc(files))
    assert where is not None and where.parent is not None

    ours = canvas_frames.adhoc_index(where, "View")
    base = {**ours, "boards": {}, "order": []}
    theirs, _ = canvas_layout.add(
        base, [{"file": f.relative_to(where.parent).as_posix()} for f in where.files], where.parent
    )

    assert ours["order"] == theirs["order"]
    assert ours["boards"] == theirs["boards"]


def test_an_old_record_cannot_serve_other_files(client, tmp_path):
    """A record written before the listing rules, naming a file that is not a page, opens
    nothing: not the file, and not the assets beside it."""
    secret = (tmp_path / "secret.txt").resolve()
    secret.write_text("SECRET")
    (tmp_path / "beside.css").write_text("p {}")
    ident = canvas_frames._adhoc_id([secret])
    folder = canvases.ROOT() / canvas_frames.ADHOC_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{ident}.json").write_text(
        json.dumps({"files": [str(secret)], "project": None, "created": ""})
    )
    ticket = f"adhoc-{ident}.{canvas_frames._mac('adhoc:' + ident)}"

    assert canvas_frames.scope(ticket) is not None, "the record itself still reads"
    assert canvas_frames.resolve(ticket, "secret.txt") is None
    assert canvas_frames.resolve(ticket, "beside.css") is None
    answer = client.get(f"/api/canvas/frame/{ticket}/secret.txt")
    assert answer.status_code == 404 and b"SECRET" not in answer.data


def test_a_canvas_folder_serves_its_own_scripts_and_data(client, headers, canvas):
    """Kith's own folder keeps every asset kind, scripts and data included."""
    (canvas.folder / "data.json").write_text('{"rows": 3}')
    (canvas.folder / "app.js").write_text("window.app = 1;")
    ticket = _ticket(client, headers, slug=canvas.slug)

    data = client.get(ticket["base"] + "data.json")
    script = client.get(ticket["base"] + "app.js")

    assert data.status_code == 200 and data.mimetype == "application/json"
    assert script.status_code == 200 and script.mimetype == "text/javascript"


def test_adhoc_files_inside_a_dot_folder_are_served(client, headers, tmp_path):
    """Designs live in `<project>/.kith/screens/`, so two listed files can share a parent above it."""
    proj = tmp_path / "proj"
    screens = proj / ".kith" / "screens"
    screens.mkdir(parents=True)
    (proj / "web").mkdir()
    (screens / "a.html").write_text('<link rel="stylesheet" href="next.css"><p>a</p>')
    (screens / "next.css").write_text("p { color: teal }")
    (screens / ".env").write_text("KEY=secret")
    (proj / "web" / "b.html").write_text("<p>b</p>")

    answer = _ticket(client, headers, files=[str(screens / "a.html"), str(proj / "web" / "b.html")])
    base = answer["base"]

    assert set(answer["index"]["boards"]) == {".kith/screens/a.html", "web/b.html"}
    assert client.get(base + ".kith/screens/a.html").status_code == 200
    assert client.get(base + "web/b.html").status_code == 200
    assert client.get(base + ".kith/screens/next.css").status_code == 200
    assert client.get(base + ".kith/screens/.env").status_code == 404
    assert client.get(base + ".kith/../web/b.html").status_code == 404


def test_a_relative_path_opens_in_its_project_and_never_above_it(client, headers, tmp_path):
    """Old turns carry paths relative to their project (`screens/a.html`), which an ad-hoc view
    refused as "not an absolute path". They resolve as the old board resolved them: in the
    project's folder, else the workspace root. A `..` that climbs out is refused, and a path that
    resolves still passes every refusal an absolute one meets."""
    from kith.api.routes import workspace as workspace_routes
    from kith.infra.db import repositories as repo
    from kith.infra.workspace import paths

    folder = tmp_path / "app"
    (folder / "screens").mkdir(parents=True)
    (folder / "screens" / "a.html").write_text("<title>A</title><p>a</p>")
    (folder / ".secret").mkdir()
    (folder / ".secret" / "b.html").write_text("<p>hidden</p>")
    (tmp_path / "outside.html").write_text("<p>outside</p>")
    # The database the route reads (conftest points each module's copy at a safe one).
    project = repo.projects.add_project(workspace_routes.AGENT_DB_PATH, "App", "", str(folder))

    opened = _ticket(client, headers, files=["screens/a.html"], project=project["id"])
    assert opened["index"]["order"] == ["a.html"]
    assert opened["index"]["boards"]["a.html"]["title"] == "A"
    assert client.get(opened["base"] + "a.html").status_code == 200

    for bad in ("../outside.html", "screens/../../outside.html", ".secret/b.html", "screens/nope.html"):
        answer = client.post(
            "/api/canvas/ticket", json={"files": [bad], "project": project["id"]}, headers=headers
        )
        assert answer.status_code == 400, (bad, answer.get_json())
        assert answer.get_json()["error"], bad

    # No project: the workspace root.
    (paths.root() / "w.html").write_text("<p>w</p>")
    loose = _ticket(client, headers, files=["w.html"])
    assert client.get(loose["base"] + "w.html").status_code == 200


# ------------------------------------------------------------------------------------ auth


def test_the_frame_route_needs_no_token_but_the_others_do(client, headers, canvas):
    ticket = _ticket(client, headers, slug=canvas.slug)

    assert client.get(ticket["base"] + "a.html").status_code == 200
    assert client.get("/api/canvases").status_code == 401
    assert client.get(f"/api/canvas/{canvas.slug}").status_code == 401
    assert client.post("/api/canvas/ticket", json={"slug": canvas.slug}).status_code == 401
    assert client.patch(f"/api/canvas/{canvas.slug}", json={"ops": []}).status_code == 401
    assert client.post(f"/api/canvas/{canvas.slug}/report", json={"file": "a.html"}).status_code == 401
    # Only the GET is exempt: a write under the frame prefix is not a navigation.
    assert client.post(ticket["base"] + "a.html").status_code == 401
    assert client.get("/api/canvases", headers=headers).status_code == 200


def test_the_window_reads_an_artboards_props_through_its_ticket(client, headers, canvas):
    """Tweaks reads `data-props` from the artboard as its frame is served: a plain same-origin
    fetch, no token, with the attribute as the file wrote it (`&#39;` and all)."""
    props = '{"accent": {"editor": "color", "default": "#EBB65C"}, "q": {"default": "it&#39;s"}}'
    (canvas.folder / "Card.dc.html").write_text(
        f"<x-dc><p>{{{{q}}}}</p></x-dc>\n<script type=\"text/x-dc\" data-dc-script data-props='{props}'>class Component extends DCLogic {{}}</script>"
    )
    ticket = _ticket(client, headers, slug=canvas.slug)

    answer = client.get(ticket["base"] + "Card.dc.html")

    assert answer.status_code == 200
    assert f"data-props='{props}'" in answer.get_data(as_text=True)


def test_a_cross_site_request_is_refused_even_with_the_token(client, headers, canvas):
    ticket = _ticket(client, headers, slug=canvas.slug)

    for hostile in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "null"}):
        assert client.get("/api/canvases", headers={**headers, **hostile}).status_code == 403
        assert client.get("/api/conversations", headers={**headers, **hostile}).status_code == 403
        framed = client.get(ticket["base"] + "a.html", headers={**headers, **hostile})
        assert framed.status_code == 200
        assert framed.headers["Access-Control-Allow-Origin"] == "*"


# ------------------------------------------------------------------------------------ runtime


def test_support_js_is_served_at_any_depth(client, headers, canvas, runtime):
    ticket = _ticket(client, headers, slug=canvas.slug)

    for rel in ("support.js", "deep/er/support.js"):
        answer = client.get(ticket["base"] + rel)
        assert answer.status_code == 200, rel
        assert answer.get_data(as_text=True) == SUPPORT
        assert answer.mimetype == "text/javascript"
        assert answer.headers["X-Content-Type-Options"] == "nosniff"
    # The runtime is not a way around the ticket.
    assert client.get("/api/canvas/frame/nonsense/support.js").status_code == 404

    (runtime / "support.js").unlink()
    missing = client.get(ticket["base"] + "support.js")
    assert missing.status_code == 503
    assert "build" in missing.get_json()["error"]


def test_a_frame_still_draws_when_the_bridge_is_not_built(client, headers, canvas, runtime):
    (runtime / "bridge.js").unlink()
    ticket = _ticket(client, headers, slug=canvas.slug)

    answer = client.get(ticket["base"] + "a.html")

    assert answer.status_code == 200
    body = answer.get_data(as_text=True)
    assert "<p>hello</p>" in body
    assert re.search(r"<head[^>]*><!--[^>]*bridge", body), body


# ------------------------------------------------------------------------------------ documents


def test_a_plain_html_frame_gets_tokens_and_parts(client, headers, tmp_path):
    from kith.infra.db import repositories as repo

    folder = tmp_path / "pace"
    design = folder / ".kith" / "design"
    (design / "components").mkdir(parents=True)
    (design / "system.json").write_text(json.dumps({"name": "Pace", "colors": {"ink": "#123456"}}))
    (design / "components" / "card.html").write_text(
        '<!-- use: A card. -->\n<div class="card">{{title}}</div>'
    )
    made = repo.projects.add_project(settings.AGENT_DB_PATH, "Pace", directory=str(folder))
    project = made["id"] if isinstance(made, dict) else made

    board = canvases.open_or_create("Pace screens", project=project)
    (board.folder / "home.html").write_text(
        '<html><head><title>Home</title></head><body><k-use name="card" title="Hello"></k-use></body></html>'
    )
    (board.folder / "home.dc.html").write_text(
        '<x-dc><k-use name="card" title="Raw"></k-use><script src="./support.js"></script></x-dc>'
    )
    ticket = _ticket(client, headers, slug=board.slug)

    plain = client.get(ticket["base"] + "home.html").get_data(as_text=True)
    assert "--ds-ink:#123456;" in plain
    assert "--kith-accent:" in plain
    assert '<div class="card" data-k-component="card">Hello</div>' in plain
    assert "<k-use" not in plain
    head = re.search(r"<head[^>]*>", plain)
    assert plain[head.end() :].startswith(f"<script>{BRIDGE}</script>"), "the bridge stays first"
    # Then the checker's tokens, page ground included, so the canvas draws what the checker shoots.
    assert plain[head.end() :].startswith(f"<script>{BRIDGE}</script><style>:root{{")
    assert "html{background:var(--kith-bg)} body{margin:0;color:var(--kith-text)}" in plain

    # A component artboard is the runtime's to draw: bridge only.
    component = client.get(ticket["base"] + "home.dc.html").get_data(as_text=True)
    assert BRIDGE in component
    assert '<k-use name="card" title="Raw">' in component
    assert "--ds-ink" not in component
    assert "html{background" not in component


def test_a_component_that_forgot_the_runtime_gets_it(client, headers, canvas):
    """A `.dc.html` with no `<script src="./support.js">` would show its raw template: the canvas
    adds the tag, after the bridge. One that has it (anywhere, at any depth) gets no second."""
    folder = canvas.folder
    (folder / "bare.dc.html").write_text(
        "<!doctype html><html><head><title>B</title></head><body><x-dc><h1>{{ t }}</h1></x-dc></body></html>"
    )
    (folder / "commented.dc.html").write_text(
        '<head><!-- <script src="./support.js"></script> --></head><x-dc><h1>c</h1></x-dc>'
    )
    (folder / "tagged.dc.html").write_text(
        '<head><script src="./support.js"></script></head><x-dc><h1>t</h1></x-dc>'
    )
    (folder / "deep.dc.html").write_text("<x-dc><h1>d</h1><script src='../support.js' defer></script></x-dc>")
    ticket = _ticket(client, headers, slug=canvas.slug)

    bare = client.get(ticket["base"] + "bare.dc.html")
    base = _base_in_policy(bare.headers["Content-Security-Policy"])
    body = bare.get_data(as_text=True)
    added = f'<script src="{base}support.js"></script>'
    assert f"<head><script>{BRIDGE}</script>{added}<title>B</title>" in body, body
    # A commented-out tag loads nothing, so it is not the runtime.
    assert added in client.get(ticket["base"] + "commented.dc.html").get_data(as_text=True)

    for name in ("tagged.dc.html", "deep.dc.html"):
        served = client.get(ticket["base"] + name).get_data(as_text=True)
        assert added not in served, name
        assert served.count("support.js") == 1, name
    # A plain page is not the runtime's to draw.
    assert "support.js" not in client.get(ticket["base"] + "a.html").get_data(as_text=True)


@pytest.mark.parametrize(
    "page, kept",
    [
        (
            "<!-- an old <head> here --><!doctype html><html><head><title>T</title></head><body></body></html>",
            "<!-- an old <head> here -->",
        ),
        (
            '<!doctype html><script>var h = "<head>";</script><html><head><title>T</title></head></html>',
            '<script>var h = "<head>";</script>',
        ),
        (
            "<style>/* <head> */</style><html><head><title>T</title></head></html>",
            "<style>/* <head> */</style>",
        ),
    ],
    ids=["comment", "script-string", "style"],
)
def test_the_bridge_goes_in_the_pages_own_head(runtime, tmp_path, page, kept):
    """A `<head>` in a leading comment or a script's string is not the page's head: the bridge in
    the comment would never run, and one in the string would cut the script in two."""
    path = tmp_path / "page.html"
    path.write_text(page)

    text = canvas_frames.document(path, None).decode()

    assert kept in text, "the page's own text is untouched"
    assert f"<html><head><script>{BRIDGE}</script><style>:root{{" in text
    assert text.count(BRIDGE) == 1


def test_a_document_with_no_head_gets_one_after_its_doctype(runtime, tmp_path):
    page = tmp_path / "bare.html"
    page.write_text("<!DOCTYPE html><p>bare</p>")

    text = canvas_frames.document(page, None).decode()

    assert text.startswith("<!DOCTYPE html><head><script>" + BRIDGE)
    assert text.endswith("<p>bare</p>")
    raw = tmp_path / "x.css"
    raw.write_bytes(b"p{}")
    assert canvas_frames.document(raw, None) == b"p{}"


# ------------------------------------------------------------------------------------ the index


def test_patch_with_a_stale_version_retries_or_answers_409(client, headers, monkeypatch):
    board = canvases.open_or_create("Drag")
    (board.folder / "A.html").write_text("<p>a</p>")
    (board.folder / "B.html").write_text("<p>b</p>")
    canvases.update(board.slug, lambda i: canvas_layout.add(i, [{"file": "A.html"}], board.folder)[0])
    seen = client.get(f"/api/canvas/{board.slug}", headers=headers).get_json()

    # Kith adds an artboard while he drags one: his view is now stale.
    canvases.update(board.slug, lambda i: canvas_layout.add(i, [{"file": "B.html"}], board.folder)[0])
    moved = client.patch(
        f"/api/canvas/{board.slug}",
        json={
            "version": seen["version"],
            "ops": [{"op": "arrange", "artboards": [{"file": "A.html", "x": 5000}]}],
        },
        headers=headers,
    )

    assert moved.status_code == 200, moved.get_json()
    on_disk = canvases.load(board.slug)
    assert on_disk.index["boards"]["A.html"]["x"] == 5000
    assert "B.html" in on_disk.index["boards"], "both changes survive"
    assert moved.get_json()["version"] == on_disk.version

    # A mistake is a sentence, and an unknown op is refused before anything is written.
    wrong = client.patch(
        f"/api/canvas/{board.slug}",
        json={"ops": [{"op": "arrange", "artboards": [{"file": "Z.html", "x": 1}]}]},
        headers=headers,
    )
    assert wrong.status_code == 400 and "Z.html" in wrong.get_json()["error"]
    assert (
        client.patch(
            f"/api/canvas/{board.slug}", json={"ops": [{"op": "explode"}]}, headers=headers
        ).status_code
        == 400
    )
    assert client.patch("/api/canvas/no-such", json={"ops": []}, headers=headers).status_code == 404

    # A conflict that a re-read cannot get past answers with what is there now.
    def always_stale(canvas, index):
        raise canvases.CanvasConflict(canvas.slug)

    monkeypatch.setattr(canvases, "save", always_stale)
    refused = client.patch(
        f"/api/canvas/{board.slug}",
        json={
            "version": seen["version"],
            "ops": [{"op": "arrange", "artboards": [{"file": "A.html", "x": 1}]}],
        },
        headers=headers,
    )
    assert refused.status_code == 409
    assert refused.get_json()["version"] == on_disk.version
    assert refused.get_json()["index"]["boards"]["A.html"]["x"] == 5000


def test_a_page_frame_that_grows_pushes_the_rows_below_it_down(client, headers):
    """R8: the window saves a page frame's rested height with `arrange`, and the rows under it make
    room, the way `add` does, so a page grown to its content never runs into the next row."""
    board = canvases.open_or_create("Grows")
    for name in ("A.html", "B.html", "C.html"):
        (board.folder / name).write_text(f"<p>{name}</p>")

    def lay(index):
        index = canvas_layout.notes(index, [{"id": "t1", "kind": "title1", "text": "1 · Getting in"}])
        index, _ = canvas_layout.add(
            index, [{"file": "A.html", "fill": True}, {"file": "C.html"}], board.folder
        )
        index = canvas_layout.notes(index, [{"id": "t2", "kind": "title1", "text": "2 · Inside"}])
        index, _ = canvas_layout.add(index, [{"file": "B.html"}], board.folder)
        return index

    canvases.update(board.slug, lay)
    before = canvases.load(board.slug).index
    a, b, c = (before["boards"][name] for name in ("A.html", "B.html", "C.html"))
    assert a["y"] == c["y"] and a["h"] == c["h"] and b["y"] > a["y"] + a["h"]

    def height(h: int):
        answer = client.patch(
            f"/api/canvas/{board.slug}",
            json={"ops": [{"op": "arrange", "artboards": [{"file": "A.html", "h": h}]}]},
            headers=headers,
        )
        assert answer.status_code == 200, answer.get_json()
        return canvases.load(board.slug).index

    grown = height(a["h"] + 600)
    assert grown["boards"]["A.html"] == {**a, "h": a["h"] + 600}
    assert grown["boards"]["C.html"] == c, "its own row stays where it was"
    assert grown["notes"]["t1"] == before["notes"]["t1"]
    assert grown["boards"]["B.html"]["y"] == b["y"] + 600, "the next row keeps its gap"
    assert grown["notes"]["t2"]["y"] == before["notes"]["t2"]["y"] + 600, "and its title goes with it"

    # The same height again moves nothing; a shorter one leaves the rows where they are.
    assert height(a["h"] + 600)["boards"]["B.html"]["y"] == b["y"] + 600
    assert height(a["h"])["boards"]["B.html"]["y"] == b["y"] + 600

    # Room is the gap to the next row, not the row's old bottom: grown back to a height the rows
    # below already make room for, nothing moves. Kith writing a page shorter, then taller, or a
    # slow carousel, would otherwise walk every row below down for good, 500px a cycle.
    for _ in range(3):
        assert height(a["h"] + 600)["boards"]["B.html"]["y"] == b["y"] + 600
        assert height(a["h"] + 100)["boards"]["B.html"]["y"] == b["y"] + 600
    again = height(a["h"] + 600)
    assert again["boards"]["B.html"]["y"] == b["y"] + 600
    assert again["notes"]["t2"]["y"] == before["notes"]["t2"]["y"] + 600

    # Past that room, the rows move by only as much as it now reaches past it.
    assert height(a["h"] + 750)["boards"]["B.html"]["y"] == b["y"] + 750

    # Its own reach is what counts: another frame in its row reaching further (Kith's arrange
    # never makes room, R38) does not stand in for the gap under this one.
    canvases.update(board.slug, lambda i: canvas_layout.arrange(i, [{"file": "C.html", "h": a["h"] + 1100}]))
    assert height(a["h"] + 900)["boards"]["B.html"]["y"] == b["y"] + 900


def test_every_note_the_window_writes_is_his(client, headers):
    """`canvas read` tells Kith which stickies he wrote by `by`, so the server stamps it."""
    board = canvases.open_or_create("Whose")
    canvases.update(
        board.slug,
        lambda i: canvas_layout.notes(i, [{"id": "k1", "text": "mine", "x": 0, "y": 0, "by": "kith"}]),
    )

    made = client.patch(
        f"/api/canvas/{board.slug}",
        json={
            "ops": [{"op": "notes", "notes": [{"id": "n1", "text": "look", "x": 10, "y": 10, "by": "kith"}]}]
        },
        headers=headers,
    )
    moved = client.patch(
        f"/api/canvas/{board.slug}",
        json={"ops": [{"op": "notes", "notes": [{"id": "k1", "x": 400}]}]},
        headers=headers,
    )

    assert made.status_code == 200 and moved.status_code == 200
    notes = canvases.load(board.slug).index["notes"]
    assert notes["n1"]["by"] == "you", "the body cannot say otherwise"
    assert notes["k1"]["by"] == "you" and notes["k1"]["x"] == 400, "a note he changes becomes his"


def test_the_window_can_drop_a_note_and_set_props(client, headers):
    board = canvases.open_or_create("Notes")
    (board.folder / "A.html").write_text("<p>a</p>")
    canvases.update(board.slug, lambda i: canvas_layout.add(i, [{"file": "A.html"}], board.folder)[0])

    answer = client.patch(
        f"/api/canvas/{board.slug}",
        json={
            "ops": [
                {"op": "notes", "notes": [{"id": "n1", "text": "look", "x": 10, "y": 10}]},
                {"op": "tweak", "artboards": [{"file": "A.html", "props": {"tone": "warm"}}]},
            ]
        },
        headers=headers,
    )
    assert answer.status_code == 200
    assert answer.get_json()["index"]["notes"]["n1"]["text"] == "look"
    assert answer.get_json()["index"]["boards"]["A.html"]["props"] == {"tone": "warm"}

    gone = client.patch(
        f"/api/canvas/{board.slug}", json={"ops": [{"op": "remove_note", "id": "n1"}]}, headers=headers
    )
    assert gone.status_code == 200
    assert gone.get_json()["index"]["notes"] == {}


def test_file_versions_change_when_a_file_is_written(client, headers, canvas):
    (canvas.folder / "ds").mkdir()
    (canvas.folder / "ds" / "x.css").write_text("p{}")
    (canvas.folder / ".hidden").write_text("no")

    before = client.get(f"/api/canvas/{canvas.slug}", headers=headers).get_json()
    assert before["index"]["title"] == "Sealed"
    assert before["version"] == canvases.load(canvas.slug).version
    assert {"a.html", "ds/x.css", "canvas.json"} <= set(before["files"])
    assert ".hidden" not in before["files"]
    assert re.fullmatch(r"\d+:\d+", before["files"]["a.html"])

    (canvas.folder / "a.html").write_text("<p>a longer page than it was</p>")
    after = client.get(f"/api/canvas/{canvas.slug}", headers=headers).get_json()

    assert after["files"]["a.html"] != before["files"]["a.html"]
    assert after["files"]["ds/x.css"] == before["files"]["ds/x.css"]
    assert client.get("/api/canvas/no-such", headers=headers).status_code == 404


def test_a_frame_report_is_held_per_file(client, headers, canvas):
    version = client.get(f"/api/canvas/{canvas.slug}", headers=headers).get_json()["files"]["a.html"]

    sent = client.post(
        f"/api/canvas/{canvas.slug}/report",
        json={
            "file": "a.html",
            "file_version": version,
            "errors": [{"kind": "script", "message": "x is not defined"}],
            "overflow": True,
            "height": 1400,
        },
        headers=headers,
    )

    assert sent.status_code == 200
    held = client.get(f"/api/canvas/{canvas.slug}", headers=headers).get_json()["reports"]["a.html"]
    assert held["file_version"] == version
    assert held["errors"] == [{"kind": "script", "message": "x is not defined"}]
    assert held["overflow"] is True and held["height"] == 1400
    assert canvas_frames.reports[canvas.slug]["a.html"]["errors"][0]["kind"] == "script"
    bad = client.post(f"/api/canvas/{canvas.slug}/report", json={"file": "../x"}, headers=headers)
    assert bad.status_code == 400


def test_the_canvas_list_is_every_canvas(client, headers, canvas):
    listed = client.get("/api/canvases", headers=headers).get_json()
    assert [row["slug"] for row in listed] == [canvas.slug]
