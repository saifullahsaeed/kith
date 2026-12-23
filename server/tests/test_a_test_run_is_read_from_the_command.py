"""Which tests a command runs, how much of the project they cover, and whether they passed.

2026-12-22: a product went live after chosen test files had passed, not the areas that had changed.
A run of one file and a run of everything are both a line of shell and an exit code, and nothing
wrote down which of the two it had been.

So every run is recorded with its scope: ``whole`` when nothing was named, ``area`` for folders,
``narrow`` for chosen files or names. Nothing here runs a command.
"""

from __future__ import annotations

import pytest

from kith.domain import shell_reading, tests_run

PROJECT = "/work/shop"

CHECK_SCRIPT = """#!/usr/bin/env bash
set -uo pipefail
step() { local name="$1"; shift; "$@"; }
if [[ "$1" == "server" ]]; then cd server; step "pytest" python -m pytest tests/ -q; fi
"""
FILES = {
    f"{PROJECT}/check": CHECK_SCRIPT,
    f"{PROJECT}/scripts/check.sh": "#!/bin/sh\nset -e\nnpm test --silent\n",
    f"{PROJECT}/scripts/lint/check": "#!/bin/sh\nruff check .\n",
    f"{PROJECT}/scripts/before_release.sh": "#!/bin/bash\nset -e\ncd server\npytest -q\ncd ../ui\nnpm test\n",
}


def runs(command: str, folder: str = PROJECT) -> list[tests_run.Run]:
    calls = shell_reading.read(command, folder=folder, home="/home/me", files=FILES.get)
    return tests_run.read(calls, home="/home/me", files=FILES.get)


def summed(command: str) -> list[tuple[str, str, tuple[str, ...]]]:
    return [
        (one.runner, one.scope, tuple(area.removeprefix("/work/") for area in one.areas))
        for one in runs(command)
    ]


@pytest.mark.parametrize(
    ("command", "runner", "area"),
    [
        ("pytest", "pytest", "shop"),
        ("pytest -q -n 4 --tb=short", "pytest", "shop"),
        ("python -m pytest --maxfail 3 -x", "pytest", "shop"),
        (".venv/bin/python -m pytest -q", "pytest", "shop"),
        ("python -u -m pytest -q", "pytest", "shop"),
        ("python -W ignore -m pytest", "pytest", "shop"),
        ("uv run pytest -q", "pytest", "shop"),
        ("poetry run pytest", "pytest", "shop"),
        ("PYTHONPATH=. timeout 600 pytest -q 2>&1", "pytest", "shop"),
        ("pytest tests", "pytest", "shop"),
        ("pytest tests/ --ignore tests/slow", "pytest", "shop"),
        ("pytest -m 'not slow'", "pytest", "shop"),
        ("cd server && pytest -q", "pytest", "shop/server"),
        ("cd server && pytest tests/", "pytest", "shop/server"),
        ("pytest server/tests", "pytest", "shop/server"),
        ("./scripts/pytest-fast.sh", "pytest", "shop"),
        ("coverage run -m pytest", "pytest", "shop"),
        ("python -m unittest", "pytest", "shop"),
        ("python -m unittest discover -s tests", "pytest", "shop"),
        ("python manage.py test", "pytest", "shop"),
        ("tox", "pytest", "shop"),
        ("npx vitest run", "npm test", "shop"),
        ("cd ui && npx vitest run --reporter dot", "npm test", "shop/ui"),
        ("npx vitest run --root ui", "npm test", "shop/ui"),
        ("npx jest --ci", "npm test", "shop"),
        ("npm test", "npm test", "shop"),
        ("npm test --silent", "npm test", "shop"),
        ("npm --prefix ui test", "npm test", "shop/ui"),
        ("npm test --prefix ui", "npm test", "shop/ui"),
        ("pnpm -C ui test", "npm test", "shop/ui"),
        ("yarn --cwd ui test", "npm test", "shop/ui"),
        ("yarn vitest run", "npm test", "shop"),
        ("npm run test", "npm test", "shop"),
        ("npm run test:ci", "npm test", "shop"),
        ("bun test", "npm test", "shop"),
        ("cargo test", "cargo test", "shop"),
        ("cargo test --release -- --nocapture", "cargo test", "shop"),
        ("cargo nextest run", "cargo test", "shop"),
        ("go test ./...", "go test", "shop"),
        ("go test -race -count=1 ./...", "go test", "shop"),
        ("make test", "", "shop"),
        ("make -C server test", "", "shop/server"),
        ("make check", "", "shop"),
        ("just test", "", "shop"),
        ("./check", "", "shop"),
        ("bash check", "", "shop"),
        ("bash -eo pipefail check", "", "shop"),
        ("./check all", "", "shop"),
        ("bash scripts/check.sh", "", "shop"),
        ("./gradlew test", "", "shop"),
        ("docker compose exec -T api pytest -q", "pytest", "shop"),
        ("docker compose run --rm api pytest", "pytest", "shop"),
    ],
)
def test_nothing_named_is_the_whole_suite_of_the_folder_it_ran_in(command, runner, area):
    assert summed(command) == [(runner, "whole", (area,))]


@pytest.mark.parametrize(
    ("command", "areas"),
    [
        ("pytest tests/billing", ("shop/tests/billing",)),
        (
            "cd server && pytest tests/billing tests/users -q",
            ("shop/server/tests/billing", "shop/server/tests/users"),
        ),
        ("npx vitest run src/components", ("shop/src/components",)),
        ("npm test -- src/components/", ("shop/src/components",)),
        ("go test ./billing/...", ("shop/billing",)),
        ("go test ./billing", ("shop/billing",)),
        ("cargo test -p billing", ("shop/billing",)),
        ("./check server", ("shop/server",)),
        ("make test-ui", ("shop/ui",)),
        ("python manage.py test billing", ("shop/billing",)),
        ("npm run test:unit", ("shop",)),
        ("npm run test:billing", ("shop/billing",)),
    ],
)
def test_folders_named_are_an_area(command, areas):
    [(_, scope, found)] = summed(command)
    assert (scope, found) == ("area", areas)


@pytest.mark.parametrize(
    "command",
    [
        "pytest tests/test_billing.py",
        "pytest tests/test_billing.py::test_total -q",
        "pytest tests/test_[a-m]*.py",
        "pytest -k billing",
        "pytest tests -k 'not slow and billing'",
        "pytest --lf",
        "pytest -m smoke",
        'pytest "$FILES"',
        "npx vitest run src/lib/price.test.ts",
        "npx vitest run price",
        "npx vitest run -t 'adds tax'",
        "npx vitest run --changed",
        "npx jest price --ci",
        "npm test -- price",
        "go test ./... -run TestTotal",
        "cargo test totals",
        "make test ARGS='-k totals'",
        "python -m unittest tests.test_billing",
    ],
)
def test_chosen_files_and_names_are_narrow(command):
    assert [one.scope for one in runs(command)] == ["narrow"]


@pytest.mark.parametrize(
    "command",
    [
        "pip install pytest",
        "pytest --collect-only -q",
        "pytest --version",
        "pytest --help",
        "npx vitest --help",
        "npx vitest list",
        "npm test -- --listTests",
        "python3 - run_tests.py <<'PY'\nprint('reads it')\nPY",
        "bash -s -- check <<'SH'\necho \"$1\"\nSH",
        "grep -rn pytest .",
        "echo 'run pytest'",
        "cat pytest.ini",
        "which pytest vitest",
        "test -f package.json",
        "[ -d tests ]",
        "/bin/test -d tests",
        "npm run lint",
        "npm run build",
        "npm install --save-dev vitest",
        "make build",
        "make -n test",
        "python test.py",
        "python tests/test_billing.py",
        "bash /tmp/check.sh",
        "./scripts/lint/check",
        "ruff check .",
        "go vet ./...",
        "cargo check",
        "git commit -m 'make test pass'",
        "ssh app.example.com 'cd /srv/shop && pytest'",
        "ls tests",
    ],
)
def test_what_runs_no_tests_of_this_project_is_not_a_run(command):
    """A run counted by mistake is the dangerous direction: it says the code was tested."""
    assert summed(command) == []


@pytest.mark.parametrize(
    ("command", "file", "text", "counts"),
    [
        ("npm run check", "package.json", '{"scripts": {"check": "svelte-check"}}', False),
        ("npm run check", "package.json", '{"scripts": {"check": "tsc && vitest run"}}', True),
        ("npm run check", "none", "", False),
        ("make check", "Makefile", "check:\n\truff check .\n", False),
        ("make check", "Makefile", "test:\n\tpytest\ncheck: test\n\truff check .\n", True),
        ("make check", "none", "", True),
        ("just check", "justfile", "check:\n  mypy .\n", False),
    ],
)
def test_a_task_called_check_is_a_run_when_it_runs_tests(command, file, text, counts, monkeypatch):
    """In a web project it is usually the type checker. For `make` it is the tests by convention."""
    monkeypatch.setitem(FILES, f"{PROJECT}/{file}", text)
    assert bool(runs(command)) is counts


def test_two_suites_in_one_command_are_two_runs():
    assert summed("(cd server && pytest -q) && (cd ui && npm test)") == [
        ("pytest", "whole", ("shop/server",)),
        ("npm test", "whole", ("shop/ui",)),
    ]


def test_a_script_named_for_something_else_is_read_for_the_suites_it_runs():
    assert summed("./scripts/before_release.sh") == [
        ("pytest", "whole", ("shop/server",)),
        ("npm test", "whole", ("shop/ui",)),
    ]


def test_an_exit_code_that_belongs_to_tail_proves_nothing():
    """`pytest | tail -1` succeeds whatever pytest did. It is how a red suite was once committed."""
    assert [one.proves for one in runs("pytest -q | tail -3")] == [False]
    assert [one.proves for one in runs("pytest -q; echo done")] == [False]
    assert [one.proves for one in runs("pytest -q")] == [True]
    assert [one.proves for one in runs("pytest -q && npm test")] == [True, True]
    assert [one.proves for one in runs("set -o pipefail; pytest -q | tail -3")] == [True]


@pytest.mark.parametrize(
    ("output", "passed"),
    [
        ("====== 412 passed, 3 skipped in 12.31s ======", True),
        ("====== 2 failed, 410 passed in 12.31s ======", False),
        ("412 passed in 12.31s", True),
        ("ERROR tests/test_billing.py - ImportError\n1 error in 0.31s", False),
        ("........................................ [ 98%]\n......s.                          [100%]", True),
        ("........F                                 [100%]", False),
        ("FAILED tests/test_billing.py::test_total - assert 1 == 2", False),
        (" Test Files  130 passed (130)\n      Tests  1562 passed (1562)", True),
        (" Test Files  1 failed | 129 passed (130)\n      Tests  1 failed | 1561 passed (1562)", False),
        ("Tests:       1 failed, 2 passed, 3 total", False),
        ("Tests:       3 passed, 3 total", True),
        ("test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured", True),
        ("test result: FAILED. 2 passed; 1 failed; 0 ignored", False),
        ("ok  \tshop/billing\t0.012s\nok  \tshop/users\t0.010s", True),
        ("--- FAIL: TestTotal (0.00s)\nFAIL\tshop/billing\t0.012s", False),
        ("OK\n", None),
        ("Ran 41 tests in 0.2s\n\nOK", True),
        ("Ran 41 tests in 0.2s\n\nFAILED (failures=1)", False),
        ("all checks passed", True),
        ("1 check(s) failed: vitest", False),
        ("no tests ran in 0.01s", None),
        ("0 passed", None),
        ("", None),
        ("Compiling shop v0.1.0", None),
    ],
)
def test_what_a_run_said_about_itself(output, passed):
    """For a run whose exit code belongs to something else. None is "it does not say"."""
    assert tests_run.outcome(output) is passed


@pytest.mark.parametrize(
    ("area", "file", "covered"),
    [
        ("/p/server", "/p/server/app/billing/total.py", True),
        ("/p/server", "/p/ui/src/app.tsx", False),
        ("/p/server", "/p/server-old/app.py", False),
        # A folder of tests covers the code it is named after, and all of it when it is named for a
        # kind of test and not for a part of the project.
        ("/p/server/tests/billing", "/p/server/app/billing/total.py", True),
        ("/p/server/tests/billing", "/p/server/app/billing.py", True),
        ("/p/server/tests/billing", "/p/server/app/users/name.py", False),
        ("/p/server/tests/billing", "/p/ui/src/billing/total.tsx", False),
        ("/p/server/tests/unit", "/p/server/app/users/name.py", True),
        ("/p/server/tests/unit/billing", "/p/server/app/users/name.py", False),
        ("/p/server/tests/api", "/p/server/app/users/name.py", False),
        ("/p/server/tests/smoke", "/p/server/app/users/name.py", False),
        ("/p/ui/src/components", "/p/ui/src/components/chat/line.tsx", True),
        ("/p/billing", "/p/src/billing/total.py", True),
        ("/p/billing", "/p/src/users/name.py", False),
    ],
)
def test_what_an_area_covers(area, file, covered):
    assert tests_run.covers(area, file) is covered


@pytest.mark.parametrize(
    ("file", "noticed"),
    [
        ("server/app/billing/total.py", True),
        ("ui/src/pages/Bill.tsx", True),
        ("ui/src/theme.css", True),
        # Named with the word in them, and code all the same.
        ("server/app/latest_prices.py", True),
        ("server/app/testing.py", True),
        ("server/app/contest.py", True),
        ("server/tests/test_total.py", False),
        ("server/app/test_total.py", False),
        ("server/conftest.py", False),
        ("ui/src/pages/Bill.test.tsx", False),
        ("billing/total_test.go", False),
        ("README.md", False),
        ("docs/example.py", False),
        (".kith/notes.py", False),
        (".github/workflows/deploy.yml", False),
        ("infra/main.tf", False),
        ("deploy.sh", False),
        ("ui/public/logo.svg", False),
    ],
)
def test_which_changes_tests_are_there_to_notice(file, noticed):
    assert tests_run.would_notice(file) is noticed
