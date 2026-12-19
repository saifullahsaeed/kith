"""Shared fixtures.

Every test gets a real SQLite database built by the real migrations, in a temp
directory. Not mocks: the things that actually broke this codebase were schema and
transaction behaviour, and a mocked database cannot fail the way those did.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
import warnings
from pathlib import Path

import pytest

import kith.settings
from kith.infra.db import config_store
from kith.infra.db.migrations import init


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """A fresh, fully-migrated agent database."""
    path = tmp_path / "agent.db"
    init(path)
    return path


@pytest.fixture
def config_db(tmp_path: Path) -> Path:
    """A fresh config database, seeded exactly as a first run would be."""
    path = tmp_path / "config.db"
    config_store.init(path)
    return path


@pytest.fixture(autouse=True)
def never_the_real_database(tmp_path_factory, monkeypatch):
    """No test can reach `server/data/agent.db`, whatever it forgets to patch.

    This is not hygiene. The suite was running real agent turns against the real board, and
    the real tick log has the receipts:

        09:36:37  start  27 tools  759,681 tokens in   "Completed the inspection step for task #110."
        09:25:06  start  12 tools  265,822 tokens in   "Created work/task-110.md and added a four-s…"

    `test_a_new_step_clears_a_stale_cancel` calls `runner._safe_tick(forced=True)` with no
    temp database and no stubbed model. It therefore picked the top of the *real* board and
    worked it: a million prompt tokens of somebody's money per suite run, files written into
    the workspace, and task #110 advanced by a test asserting something about a cancel flag.
    It also explains a 145-second test.

    Chasing the call sites is the wrong fix — `test_stopping_a_step.py` alone builds six
    runners and patches the path once, and the next one written will forget too. Thirteen
    modules do `from kith.settings import AGENT_DB_PATH`, which copies the value, so patching
    `kith.settings` alone does nothing; every holder gets its own patch. A test that wants its
    own database still monkeypatches over this, which is what every existing one already does.
    """
    safe = tmp_path_factory.mktemp("never-real") / "agent.db"
    init(safe)
    for name, module in list(sys.modules.items()):
        if name.startswith("kith.") and hasattr(module, "AGENT_DB_PATH"):
            monkeypatch.setattr(module, "AGENT_DB_PATH", safe, raising=False)

    # And the *config* database, for a reason that arrived with plugins and is the mirror image
    # of the trap above.
    #
    # `skills.roots()` asks which plugins are enabled, and it reads `settings.CONFIG_DB_PATH` as
    # a live attribute precisely so a patch is seen. Which means an unpatched suite reads the
    # **real** one: install a plugin in the app, and every test that touches the skills index
    # suddenly sees that plugin's skills. `TestReadingASkill` duly started failing on a skill
    # nobody in the suite had written, and it passed in isolation, which is the worst shape a
    # leak can have.
    #
    # A fresh, seeded config database, patched everywhere the value is held. Nothing a test does
    # can reach what is actually installed on this machine.
    settings_safe = tmp_path_factory.mktemp("never-real-config") / "config.db"
    config_store.init(settings_safe)
    for name, module in list(sys.modules.items()):
        if name.startswith("kith.") and hasattr(module, "CONFIG_DB_PATH"):
            monkeypatch.setattr(module, "CONFIG_DB_PATH", settings_safe, raising=False)
    yield safe


#: The real data folder, captured before any fixture redirects it. Tests that are *about*
#: where data lives need the true answer, and by the time they run the attribute is a
#: temp directory.
REAL_DATA_DIR = Path(kith.settings.DATA_DIR)


@pytest.fixture(scope="session")
def _safe_data_dir(tmp_path_factory) -> Path:
    """One temp data folder for the whole session, with the skills copied into it.

    Session-scoped for the copy: the installed skills are a few megabytes, and doing that
    per test would cost more than the rest of the suite. Sharing one folder across tests is
    not a regression — they already shared one, it was just the real one.

    Copied rather than symlinked, and that distinction is load-bearing. A symlink resolves to
    its target, so the permission layer saw the real `server/data/skills`, decided it was
    outside the workspace, and refused to describe writing a skill at all. The copy keeps
    every resolved path inside the temp tree, which is the property the redirect is for.
    """
    safe = tmp_path_factory.mktemp("never-real-data")
    real_skills = REAL_DATA_DIR / "skills"
    if real_skills.is_dir():
        shutil.copytree(real_skills, safe / "skills")
    return safe


@pytest.fixture(autouse=True)
def never_the_real_data_folder(_safe_data_dir, monkeypatch):
    """No test can write into `server/data`, which is the user's data, not the suite's.

    The sibling fixture above isolates the database and stops there, and that turned out to
    be half the problem: `workspace.internal()` does not derive from `AGENT_DB_PATH` at all.
    It reads `settings.DATA_DIR`, so a redirected database and a real transcript folder are
    entirely consistent states. Every test that opened a conversation therefore wrote a real
    `.jsonl` beside the real databases.

    It is not theoretical and it is not small. Emptying the folder and running `./check` once
    put 54 transcripts straight back into it, all stamped within the same second. On a
    machine that had been running the suite for weeks there were 4,491. They are invisible
    while they accumulate — nothing fails, the folder is just quietly not the user's any more.

    Redirected wholesale rather than per-subfolder. `DATA_DIR` is also where `api.token` and
    the config database live, and picking off `conversations/` would leave the next writer to
    be discovered the same way this one was — by noticing litter.
    """
    monkeypatch.setattr(kith.settings, "DATA_DIR", _safe_data_dir)
    # `kith.config` copies the value at import, as it does with the database path.
    for name, module in list(sys.modules.items()):
        if name.startswith("kith.") and hasattr(module, "DATA_DIR"):
            monkeypatch.setattr(module, "DATA_DIR", _safe_data_dir, raising=False)
    yield _safe_data_dir


@pytest.fixture(autouse=True)
def never_the_real_workspace(tmp_path_factory, monkeypatch):
    """No test can write into the folder he actually works in.

    The sibling fixtures above isolate the databases and the data folder, and stopped there.
    His *workspace* is neither: ``configured_root()`` reads ``settings.WORKSPACE_DIR``, falls
    back to a stored setting, and then to ``~/kith`` — none of which any redirect above
    touches. So every test that reached a write path wrote into the user's real files.

    Found the way these always are. A test for the interface's save route asserted the file
    had landed under its own ``tmp_path``, which it had not; it was in ``~/kith``, beside two
    years of his actual work, with nothing anywhere having failed. The assertion only caught
    it because it named a path — a test that merely wrote and read back would have passed
    while quietly littering, which is exactly how the 4,491 transcripts happened.

    Per-test rather than session-scoped: a workspace is small, and tests that create files
    with the same name in it should not be able to see each other's.
    """
    safe = tmp_path_factory.mktemp("never-real-workspace")
    monkeypatch.setenv("KITH_WORKSPACE", str(safe))
    monkeypatch.setattr(kith.settings, "WORKSPACE_DIR", str(safe))
    for name, module in list(sys.modules.items()):
        if name.startswith("kith.") and hasattr(module, "WORKSPACE_DIR"):
            monkeypatch.setattr(module, "WORKSPACE_DIR", str(safe), raising=False)
    yield safe


@pytest.fixture(scope="session")
def _safe_skills_dir(tmp_path_factory) -> Path:
    """One skills folder for the whole run, filled by copy rather than by the reconciler.

    `services.skills.root()` seeds through `infra.seed`, whose whole job is telling a file
    somebody deleted from a file that never existed — and it answers that from `seeded.json` in
    the data directory and `shipped.json` in the build. Pointed at a fresh folder mid-run, it
    correctly concludes that every *released* skill absent from it was deleted on purpose and
    leaves it out, which is how a redirect produced an install missing `animating-a-diagram` and
    `running-a-project` and nothing else.

    That state machine is right and this is not the place to argue with it, so the folder is
    filled directly from what the repository ships. A test that wants a different set still
    points `KITH_SKILLS_DIR` at its own folder.
    """
    import shutil

    safe = tmp_path_factory.mktemp("never-real-skills")
    for skill in kith.settings.BUNDLED_SKILLS_DIR.iterdir():
        if skill.is_dir() and not skill.name.startswith((".", "__")):
            shutil.copytree(skill, safe / skill.name, dirs_exist_ok=True)
    return safe


@pytest.fixture(autouse=True)
def never_the_real_skills(_safe_skills_dir, monkeypatch):
    """No test reads — or seeds into — the skills folder he actually has installed.

    The same hole as `never_the_real_workspace`, one directory over, and found the same way.
    `settings.skills_dir()` reads `KITH_SKILLS_DIR` and falls back to the real install, and
    exactly two fixtures in this suite set that variable, so every other test that touched a
    skill was reading his. Harmless while skills were only read; not harmless now that the
    design system resolves through them, because his real `sadeef-design-engine` brand answered
    questions no test had asked.

    The failure is the worst kind: a test asserting "there is no design system here" passed on
    a clean machine and failed on his, because on his there is one, twenty-one colours deep,
    inside a skill. And `services.skills.root()` *seeds* the bundled skills into whatever
    folder it resolves — so a test that merely called it was writing into his install.

    **One folder for the session, redirected per test.** `services.skills.root()` seeds the
    bundled skills behind a module-level `_seeded` flag, so it does the work exactly once per
    process. A fresh temp directory per test therefore gets seeded for the first test that asks
    and left empty for every test after it — which showed up as
    `test_the_real_install_keeps_every_shipped_description` reporting two shipped skills "cut to
    a name" when they were simply not on disk. The directory is session-scoped so the one seed
    stays true; the environment variable is still set per test, because a test that points it
    somewhere of its own must not leak that to the next one.
    """
    monkeypatch.setenv("KITH_SKILLS_DIR", str(_safe_skills_dir))

    # The folder is already filled, so the reconciler has nothing to do and must not be given
    # the chance: pointed at a folder it did not place, it reads released-but-absent as deleted.
    from kith.services import skills as _skills

    monkeypatch.setattr(_skills, "_seeded", True, raising=False)
    yield _safe_skills_dir


@pytest.fixture(autouse=True)
def never_the_real_config(tmp_path_factory, monkeypatch):
    """No test can read `server/data/config.db`, which holds the developer's API key.

    The third of these, and it was missing for the same reason the other two were: the value it
    guards is computed at import and copied by whoever imports it. `never_the_real_database`
    redirects `AGENT_DB_PATH` and `never_the_real_data_folder` redirects `DATA_DIR`, but
    `CONFIG_DB_PATH` is `DATA_DIR / "config.db"` resolved once at import of `kith.settings` —
    so patching `DATA_DIR` afterwards does nothing to it, and the suite has been reading the
    real file all along.

    Two things follow from that, and the second is why this is not merely hygiene:

    * **It can see the key.** `SELECT key FROM settings` on a developer's config database
      returns `api_key`, `base_url`, `model`, `model_capabilities`. Any test that reaches
      `default_config()` without patching the path itself — most of them — resolves against
      whatever that developer happens to have configured, so a suite that passes here can fail
      on a machine with a different model selected.
    * **It is why a clean checkout fails.** There is no `server/data/config.db` on a fresh
      clone, and `config_store.load_settings` on a database that was never `init`-ed raises
      `sqlite3.OperationalError: no such table: settings`. That is the "~200 tests fail on
      environment" that `./check`'s own header describes and that `./check lint` exists to work
      around.

    Initialised rather than merely redirected, because an empty path is the clean-checkout
    failure with extra steps.
    """
    path = tmp_path_factory.mktemp("never-real-config") / "config.db"
    config_store.init(path)
    for name, module in list(sys.modules.items()):
        if name.startswith("kith.") and hasattr(module, "CONFIG_DB_PATH"):
            monkeypatch.setattr(module, "CONFIG_DB_PATH", path, raising=False)
    yield path


@pytest.fixture(autouse=True)
def never_a_stale_permission_cache():
    """No test inherits another's idea of which folders are linked projects.

    `permissions._linked` caches `linked_directories(AGENT_DB_PATH)` for `_LINKED_TTL` — five
    seconds — so that a permission check on every write does not re-query the database. Nothing
    reset it between tests, and each test gets its own database, so a test that ran within five
    seconds of one that populated the cache was answered from the *previous* test's projects.

    The failure is a refusal, not an error: writing inside your own linked project is allowed by
    `_inside_linked_project`, and a stale cache says the folder is not one. Reproduced by running
    `test_work_lands_in_the_linked_folder.py` immediately before `test_checkpoints.py` — ten
    checkpoint tests refuse with "he wants to write to something outside his workspace".

    **It is timing-dependent, which is the worst part.** Five seconds is long enough to cover a
    neighbouring file and short enough to expire while someone is watching a slow run, so the
    same commit passes or fails depending on how fast the tests before it happened to be. Any
    "works on my machine" in this suite should be suspected of being this.
    """
    from kith.infra import permissions

    permissions.forget_linked_projects()
    yield
    permissions.forget_linked_projects()


@pytest.fixture(autouse=True)
def no_stray_background_threads(monkeypatch):
    """No test starts a background thread unless it asks for one. None of them ask.

    `scheduler.start()` runs a daemon thread that wakes every thirty seconds for the rest of
    the process. Nothing stops one, so a thread started in one test goes on firing through the
    next — reading `AGENT_DB_PATH` out of the module, which the following test monkeypatches at
    its own temp database. It would duly start firing someone else's fixtures.

    This guarded the autonomy loop first, and the loop is gone; the hazard is not. It belonged
    to *having a timer at all*, not to what the timer did, which is why this fixture outlived
    the thing that earned it.

    The first attempt stopped the threads in teardown, and that was wrong in a way worth
    recording, because it made things *worse* rather than merely slow:

    * Autouse fixtures are set up first, so they tear down LAST — after `monkeypatch` has
      already restored `AGENT_DB_PATH`. In that window a still-running timer is pointed at
      the real `server/data/agent.db`, and firing a reminder reaches `stream_agent`, which is
      a real network call.
    * Measured: nine of thirteen joins hit the full two-second timeout with the thread still
      alive — because it was busy doing exactly that. It cost 4 seconds of teardown on every
      test in the file, and turned a twenty-second suite into one that did not finish.

    Stopping a thread you should never have started is the wrong end of the problem. Nothing
    in the suite asserts the thread exists, so it simply does not start.
    """
    from kith import app
    from kith.services import scheduler

    monkeypatch.setattr(scheduler, "start", lambda resume: None)
    # The same hazard with an 8-second fuse. `create_app` arms a timer that runs
    # `agents.recover()`, which fires in whichever test is running eight seconds later in that
    # worker, against *its* database: seen on 2026-10-21 as an extra agent turn in
    # `test_an_agent_is_a_conversation`'s whole-loop test, a run in which nothing failed by itself.
    monkeypatch.setattr(app, "_resume_agents", lambda: None)
    # And the MCP connect, which `create_app` starts on a thread that reads the plugins folder
    # whenever it gets round to it — often after the test is over and `DATA_DIR` is the real
    # one again, so it made `server/data/plugins` on a fresh checkout. No test connects a server
    # through `create_app`; the ones about MCP call the manager directly.
    monkeypatch.setattr(app, "connect_mcp_async", lambda config_db: None)
    yield


@pytest.fixture(autouse=True)
def no_leftover_turn_queue():
    """Every test starts with an empty turn queue and no runner.

    `kernel/turns` is process state like `live_turns`: a request queued by one test, or a runner
    installed by it, would otherwise be started by whatever the next test submits.
    """
    from kith.kernel import turns

    turns.reset()
    yield
    turns.reset()


@pytest.fixture(autouse=True)
def no_turn_outlives_its_test(never_the_real_database, never_the_real_data_folder):
    """A turn a test started has finished before the test's redirects are taken down.

    A turn runs on its own thread, and a test that waits for the state it asserts on is not
    waiting for the thread: the turn still has to record that it ended, and an agent's ending
    mails its handler, which starts another. Whatever was still running when the test returned
    carried on after `monkeypatch` had put `DATA_DIR` and `AGENT_DB_PATH` back — and wrote a
    transcript, a database and the seeded skills into the real `server/data`. On a fresh
    checkout that made `test_skills_are_still_reachable_through_the_redirect` fail whenever
    another worker's leftover turn seeded the real skills folder after this worker had made its
    copy: seen on 2026-10-27 in the 0.8.0 release build, with `./check` green the same commit.

    Requesting the redirect fixtures is what makes this tear down while they are still in place.
    Only threads this test started are waited on, and the queue is emptied first so a turn that
    ends cannot hand its slot to the next one.
    """
    before = set(threading.enumerate())
    yield
    from kith.kernel import turns

    turns.reset()
    deadline = time.monotonic() + 10
    while True:
        left = [
            one
            for one in threading.enumerate()
            if one.name.startswith("kith-turn-") and one not in before and one.is_alive()
        ]
        if not left or time.monotonic() >= deadline:
            break
        left[0].join(timeout=max(0.0, deadline - time.monotonic()))
    if left:
        warnings.warn(f"{len(left)} turn thread(s) still running after the test: {left}", stacklevel=1)


@pytest.fixture(autouse=True)
def isolated_tuning(tmp_path_factory):
    """Every test resolves tunables against its own empty database.

    Without this, the loop-detection and agent-loop tests would read whichever values
    the developer running them happens to have saved — so a thoughtful change to, say,
    the stall threshold would break the suite on one machine and not another.
    """
    from kith.services import tuning

    path = tmp_path_factory.mktemp("tuning") / "settings.json"
    tuning.use_file(path)
    yield path
    tuning.use_file(None)


@pytest.fixture(autouse=True)
def never_the_real_persona(tmp_path_factory, monkeypatch):
    """No test can write into `server/persona`, which is who he is, not the suite's fixture.

    The fourth of these, found the way the other three were: by a test writing into it. One
    reload short of correct — `settings.PERSONA_DIR` is read at import from the environment,
    so a test that sets `KITH_PERSONA_DIR` and reloads only `kith.services.persona` gets a
    module still pointing at the shipped folder. It saved "Your name is Atlas." over
    `00-who.md` and nothing failed; the suite passed, and the only trace was one line in
    `git status` that looks exactly like an intentional edit.

    That is the whole danger with this folder in particular. A stray transcript is litter you
    eventually notice. A stray persona edit is a behaviour change to the product, it survives
    into a commit, and it ships.

    Seeded with a copy of the real fragments rather than left empty, because tests that assert
    on the prompt want a persona that looks like one, and an empty folder would make them pass
    for the wrong reason.
    """
    live = tmp_path_factory.mktemp("persona")
    shutil.copytree(kith.settings.BUNDLED_PERSONA_DIR, live, dirs_exist_ok=True)
    monkeypatch.setattr(kith.settings, "DEFAULT_PERSONA_DIR", live)
    monkeypatch.setattr(kith.settings, "BUNDLED_PERSONA_DIR", live)
    monkeypatch.setattr(kith.settings, "PERSONA_DIR", "")
    monkeypatch.delenv("KITH_PERSONA_DIR", raising=False)
    for name, module in list(sys.modules.items()):
        if name.startswith("kith.") and hasattr(module, "_DEFAULT_DIR"):
            monkeypatch.setattr(module, "_DEFAULT_DIR", live, raising=False)
    yield live


@pytest.fixture(autouse=True)
def no_host_ranking(monkeypatch):
    """No test reaches OpenRouter to rank the hosts serving a model.

    `services.routing.resolved` is called once per turn, and on a config that carries a key and
    an OpenRouter base url it fetches the model's endpoint table. Test configs carry both — the
    key is fake, the url is real — so without this every turn test makes a live HTTP request,
    waits up to six seconds for it to be refused, and its outcome starts depending on the
    developer's wifi. One timing-sensitive errand test failed in the full suite and passed on
    its own, which is exactly the shape that has.

    The module-level cache is cleared too. It is keyed on model and ordering, not on anything a
    fixture resets, so an order worked out by one test would otherwise still be there for the
    next one — the same hazard `isolated_tuning` above exists for.

    Tests that want the real thing monkeypatch `_fetch` themselves, which lands after this and
    wins.
    """
    from kith.services import routing

    routing.forget()
    monkeypatch.setattr(routing, "_fetch", lambda config, by: ())
    yield
    routing.forget()


@pytest.fixture(autouse=True)
def no_live_effort_catalogue(monkeypatch):
    """No test reads OpenRouter's model catalogue over the network.

    `openai_compat._supported_efforts` fetches each model's accepted effort levels once per
    process, on the first OpenRouter request — and test configs point at OpenRouter's real url.
    The same hazard as the routing table above: a live request in every turn test, and outcomes
    that depend on the network. Tests that want the lookup patch `_fetch_efforts` themselves.
    """
    from kith.llm import openai_compat

    monkeypatch.setattr(openai_compat, "_efforts", None)
    monkeypatch.setattr(openai_compat, "_fetch_efforts", lambda base_url: {})


@pytest.fixture(autouse=True)
def no_canvas_watch_thread(monkeypatch):
    """The canvas watcher's thread never starts in a test, and nothing it watched outlives one.

    `POST /api/canvas/ticket` starts watching, and tickets are issued by plenty of tests that are
    about something else. A daemon polling the previous test's temp folders is a flake waiting
    for a slow machine, so the thread is off unless a test turns it on, and every test ends with
    the watcher stopped and empty.
    """
    from kith.services import canvas_watch

    monkeypatch.setattr(canvas_watch, "AUTOSTART", False)
    canvas_watch.reset()
    yield
    canvas_watch.reset()
