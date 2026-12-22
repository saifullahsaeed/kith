#!/usr/bin/env python3
"""Put the programs Kith ships into ``server/bin``: today, ripgrep.

    python scripts/fetch_tools.py          fetch what is missing or out of date
    python scripts/fetch_tools.py --quiet  the same, silent when there is nothing to do

Run by `make venv`, by `./run` when it is missing, and by `npm run freeze`, so a checkout and a
packaged app both have it without anybody installing anything. `infra/executables.py` looks in that
folder last, so a copy the person installed themselves is the one that is used.

The official release rather than a package from PyPI: the `ripgrep` wheel there is somebody else's
build, a version behind, and covers one kind of Mac. Each archive's SHA-256 is pinned below and a
download that does not match is refused, so what ends up on disk is what was reviewed.

**To move to a newer ripgrep:** change `VERSION`, and copy the four digests from the release's
`.sha256` files.
"""

from __future__ import annotations

import hashlib
import io
import os
import platform
import ssl
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"

VERSION = "16.0.0"
SHA256 = {
    "aarch64-apple-darwin": "5a145656d5067144001bfce6648767fd3254599aa736f1ffdb7fb907760b8ca1",
    "x86_64-apple-darwin": "aa9183b0e0bfac03c5818895ad18b75001c402d230063898abfe5a58cd413caa",
    "x86_64-unknown-linux-musl": "54268ab4643c00a290a29b0086066d64b3f56236dd805ec64629a86f9bd29fd0",
    "aarch64-unknown-linux-musl": "374f1886be881e8e8683d7107278f7af1b6017fda75eb97de71f5783f42b0110",
}
URL = "https://github.com/BurntSushi/ripgrep/releases/download/{version}/ripgrep-{version}-{target}.tar.gz"


def target() -> str:
    """This machine, in the words ripgrep's releases use."""
    chip = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    return f"{chip}-apple-darwin" if sys.platform == "darwin" else f"{chip}-unknown-linux-musl"


def download(url: str) -> bytes:
    context = ssl.create_default_context()
    try:
        # python.org's Python has no certificates of its own until a script beside it is run.
        import certifi

        context.load_verify_locations(certifi.where())
    except ImportError:
        pass
    with urllib.request.urlopen(url, timeout=60, context=context) as reply:
        return reply.read()


def _installed(rg: Path) -> str:
    """What `rg --version` says it is, or "" when it is not there or will not run."""
    if not rg.exists():
        return ""
    try:
        said = subprocess.run([str(rg), "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    words = said.split()
    return words[1] if len(words) > 1 else ""


def fetch(into: Path = BIN) -> bool:
    """Fetch ripgrep into `into` unless this version is already there. True when it was fetched."""
    rg = into / "rg"
    if _installed(rg) == VERSION:
        return False
    machine = target()
    if machine not in SHA256:
        raise SystemExit(f"no ripgrep is pinned for {machine} — see {Path(__file__).name}")
    data = download(URL.format(version=VERSION, target=machine))
    if hashlib.sha256(data).hexdigest() != SHA256[machine]:
        raise SystemExit(f"the ripgrep download for {machine} does not match its pinned checksum")
    into.mkdir(parents=True, exist_ok=True)
    # The two files wanted, read out by name. Nothing is extracted to a path the archive chose.
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive.getmembers():
            name = {"rg": "rg", "LICENSE-MIT": "ripgrep-LICENSE"}.get(member.name.rsplit("/", 1)[-1])
            content = archive.extractfile(member) if name and member.isfile() else None
            if not name or content is None:
                continue
            # Beside it and then into place: a running server may be holding the old one open.
            fresh = into / f".{name}.new"
            fresh.write_bytes(content.read())
            fresh.chmod(0o755 if name == "rg" else 0o644)
            os.replace(fresh, into / name)
    if not rg.exists():
        raise SystemExit("the ripgrep release had no `rg` in it")
    return True


if __name__ == "__main__":
    fetched = fetch()
    if fetched or "--quiet" not in sys.argv[1:]:
        print(f"ripgrep {VERSION}: {'fetched' if fetched else 'already here'} ({BIN / 'rg'})")
