# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""The pytest plugin.

    from vistest import expect_screenshot

    def test_home(page):
        page.goto("https://example.com")
        expect_screenshot(page, "home.png")

Registered through the `pytest11` entry point, which means this module is
imported in **every** pytest run of every project that has vistest installed —
including the ones that never take a screenshot. That is why nothing heavy is
imported at the top of this file. It used to import the config loader and the
runner here, and the runner pulls the capture layer, the artifact renderer and
the service client; a suite that only wanted its own tests to run paid for all
of it. Everything below imports what it needs inside the function that needs
it.

The server's fixtures (`visual`, `visual_soft`) and flags (`--vistest-api`,
`--vistest-perceptual`, `--vistest-fail-on`) are the server's
(`vistest_server.pytest_server`), and this plugin registers them only when the
`vistest-server` package is installed.

**Under `pytest -n` (xdist)** the work is split across processes and nothing is
shared between them. Each worker writes its own artifacts and its own one-file
report rows; the report itself is assembled at the end, in the controller,
from whatever is on disk. `pytest_sessionfinish` runs in the workers too, so
every hook here that must happen once checks for `workerinput` first — without
that the report is built once per worker, each time from a partial run.
"""

from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path

import pytest

#  CLI flag -> ini key. Both exist because they answer different questions:
#  where the baselines live is a property of the project and belongs in its
#  `pyproject.toml`; whether this particular run updates them is a property of
#  the run and belongs on the command line.
_INI = {
    "vistest_baselines": "Directory holding the committed baselines "
                         "(default: tests/__vistest__, or __vistest__ when there is "
                         "no tests/ folder)",
    "vistest_platform": "Platform directory for baselines: system, browser, "
                        "scale and window size, e.g. "
                        "linux-chromium-1x-1440x900 (without the system every "
                        "machine shares one set). Empty — taken from the page "
                        "under test.",
    "vistest_report": "Where to write the HTML report "
                      "(default: .vistest/report/index.html)",
}


#  Mirrors `library.context.UPDATE_MODES`; not imported from there, because
#  this module is loaded in every pytest run and imports nothing heavy at the
#  top. `tests/test_library_update.py` holds the two lists together.
_UPDATE_MODES = ("missing", "changed", "all")


def _update_mode(value: str) -> str:
    """argparse `type=` for `--vistest-update`: a mode, or a message that helps.

    A bare `--vistest-update` takes an optional value, so a path written right
    after it — `pytest --vistest-update tests/` — arrives here as the value.
    That cannot be told apart from a typo after the fact, and guessing would
    decide what gets written into the repository; so it is refused, with the
    two spellings that do what was meant.
    """
    if value in _UPDATE_MODES:
        return value
    import argparse

    raise argparse.ArgumentTypeError(
        f"{value!r} is not a mode ({', '.join(_UPDATE_MODES)}). A bare "
        "--vistest-update takes the next argument as its mode: write "
        "--vistest-update=changed, or put test paths before the flag")


def pytest_addoption(parser, pluginmanager):
    group = parser.getgroup("vistest", "Visual testing")
    group.addoption("--vistest-update", nargs="?", const="changed", default=None,
                    type=_update_mode, metavar="MODE",
                    help="Accept the current screenshots as the baselines: "
                         "'missing' writes only baselines that do not exist, "
                         "'changed' (the default, also a bare flag) those and "
                         "the ones whose check failed, 'all' every baseline "
                         "that differs by a byte")
    group.addoption("--vistest-baselines", default=None, metavar="PATH",
                    help="Directory with the committed baselines "
                         "(default: tests/__vistest__, or __vistest__ when there is "
                         "no tests/ folder)")
    group.addoption("--vistest-update-snapshot", metavar="PNG",
                    help="Limit --vistest-update to one path relative to the baseline root")
    #  `--vistest-platform`, and no `--vistest-profile` alias. A profile in
    #  this package is the rules for reading somebody else's snapshot file
    #  names (`NamingProfile`, `SuiteProfile`); a third meaning for the word,
    #  in the public flag of a library, would be paid for by everyone who reads
    #  the two together. The name is changed now because after publication it
    #  cannot be.
    group.addoption("--vistest-platform", default=None,
                    dest="vistest_platform", metavar="NAME",
                    help="Platform directory for baselines, e.g. "
                         "linux-chromium-1x-1440x900 — keep the OS in it: "
                         "without it every machine shares one set. Default: "
                         "taken from the page.")
    group.addoption("--vistest-report", default=None, metavar="PATH",
                    help="Where to write the HTML report "
                         "(default: .vistest/report/index.html)")
    group.addoption("--vistest-require-checks", action="store_true",
                    help="Fail the run unless the VisTest report contains at least "
                         "one visual check")
    group.addoption("--vistest-json-report", metavar="PATH",
                    help="Write versioned visual check results as JSON for CI")
    group.addoption("--vistest-require-snapshots", metavar="PATH",
                    help="Require snapshot and platform pairs listed in a JSON file")
    group.addoption("--vistest-config", default=None, metavar="PATH",
                    help="Path to vistest.yaml")

    for name, help_text in _INI.items():
        parser.addini(name, help_text, default="")
    parser.addini("vistest_update_checks",
                  "Require passing tests for a selected update, one per line: "
                  "snapshot.png = test_file.py::test_name", type="linelist")

    #  Halves of the plugin other packages offer — the server's fixtures and
    #  flags among them — through the `vistest.pytest` entry point: each
    #  returns a plugin module, or None when it has nothing to offer here.
    #  pytest_addoption is a historic hook: a plugin registered here gets its
    #  own call at once.
    for name, module in _offered_plugins():
        if not pluginmanager.has_plugin(name):
            pluginmanager.register(module, name)


def _offered_plugins() -> list[tuple[str, object]]:
    """(name, module) of every `vistest.pytest` entry point that offers one."""
    from importlib.metadata import entry_points

    out = []
    for ep in entry_points(group="vistest.pytest"):
        module = ep.load()()
        if module is not None:
            out.append((SERVER_PLUGIN if ep.name == "server" else f"vistest.{ep.name}",
                        module))
    return out


#: The name the server's half of the plugin is registered under.
SERVER_PLUGIN = "vistest.server"


#: The environment variable of each setting the command line and the ini have.
_ENV = {"vistest_baselines": "VISTEST_BASELINES", "vistest_platform": "VISTEST_PLATFORM",
        "vistest_report": "VISTEST_REPORT"}


def _setting(config, option: str, ini: str) -> str:
    """The command line, then the environment, then the project's ini — the
    order every setting has (README, «Where a setting comes from»)."""
    import os

    value = config.getoption(option, None)
    if value:
        return str(value)
    env = (os.getenv(_ENV[ini]) or "").strip() if ini in _ENV else ""
    if env:
        return env
    return str(config.getini(ini) or "").strip()


def _is_worker(config) -> bool:
    """True in an xdist worker process, false in the controller and without xdist."""
    return hasattr(config, "workerinput")


# --------------------------------------------------------------------------- #
#  Advisory work
#
#  Every hook this module registers runs inside somebody else's test run, and
#  most of what they do is decoration: clearing yesterday's rows, assembling a
#  report, printing a summary. An exception out of any of them is not a failed
#  test — pytest turns it into INTERNALERROR and the session dies where it
#  stands, with the remaining tests unreported and no report written. That is
#  the shape of the outage this wrapper exists to prevent: eleven tests, one
#  screenshot legitimately different, and the run ends at the fifth.
#
#  So the rule the package already follows for optional parts applies to its
#  own hooks first: an optional piece failing is a warning and the run carries
#  on. The one deliberate exception is a broken configuration, which is raised
#  from `pytest_configure` on purpose — a suite running under thresholds
#  nobody chose is worse than a suite that refuses to start, and it fails
#  before any test has run rather than in the middle.
# --------------------------------------------------------------------------- #
@contextmanager
def _advisory(what: str):
    """Do this, or warn about it — but never take the session down."""
    try:
        yield
    except Exception as exc:          # noqa: BLE001 - deliberately everything
        import warnings

        from .library.errors import VisTestWarning

        warnings.warn(f"vistest: {what} ({exc!r}). The tests themselves are "
                      "unaffected.", VisTestWarning, stacklevel=3)


# --------------------------------------------------------------------------- #
#  Wiring
# --------------------------------------------------------------------------- #
def pytest_configure(config):
    config.addinivalue_line("markers", "visual: test contains visual checks")

    from .library import context as _context

    root = Path(config.rootpath)
    baselines = _setting(config, "vistest_baselines", "vistest_baselines")
    report = _setting(config, "vistest_report", "vistest_report")

    from .core.settings import ConfigError

    named = config.getoption("--vistest-config")
    if named and not Path(named).is_file():
        #  Named on purpose and not there: a typo in the path used to run the
        #  suite on the defaults, in silence.
        raise pytest.UsageError(f"vistest: --vistest-config {named}: no such file")
    try:
        ctx = _context.LibraryContext(
            root=root,
            baselines=(root / baselines) if baselines else None,
            report=(root / report) if report else None,
            platform_override=_setting(config, "vistest_platform",
                                       "vistest_platform"),
            update=config.getoption("--vistest-update"),
            config_path=config.getoption("--vistest-config"),
            origin="pytest",
        )
    except ConfigError as e:
        #  A broken vistest.yaml stops the run before any test, on purpose —
        #  but as one line naming the file and the key, the way pytest says a
        #  bad option, not as thirty lines of INTERNALERROR (review v1, 2.6).
        raise pytest.UsageError(f"vistest: {' '.join(str(e).split())}") from None
    _context.install(ctx)
    config._vistest_context = ctx

    #  vistest.yaml keys this run does not read: one warning per run, from
    #  the controller — the workers only mark it as said (review v1, 2.3).
    unread = _context.warn_unread_once(ctx.config, say=False)
    if unread and not _is_worker(config):
        from .library.errors import VisTestWarning

        config.issue_config_time_warning(VisTestWarning(unread), stacklevel=2)

    json_report = config.getoption("--vistest-json-report")
    manifest = config.getoption("--vistest-require-snapshots")
    selected = config.getoption("--vistest-update-snapshot")
    if selected is not None:
        from .library.acceptance import target

        if ctx.update is None:
            raise pytest.UsageError("--vistest-update-snapshot requires --vistest-update")
        try:
            ctx.update_target = target(selected)
        except ValueError as exc:
            raise pytest.UsageError(f"--vistest-update-snapshot: {exc}") from exc
    if rules := config.getini("vistest_update_checks"):
        _configure_update_checks(config, ctx, rules)
    if json_report is not None or manifest is not None or selected is not None:
        _configure_ci(config, ctx, root / json_report if json_report is not None else None,
                      root / manifest if manifest is not None else None)
    elif not _is_worker(config):
        #  Yesterday's rows are not this run's report. Cleared here rather than
        #  at session start because under xdist the controller configures
        #  before any worker exists — clearing later would race the workers
        #  that have already begun writing.
        #
        if config.getoption("--vistest-require-checks"):
            try:
                if ctx.parts_dir.exists():
                    shutil.rmtree(ctx.parts_dir)
            except OSError as exc:
                raise pytest.UsageError(
                    f"vistest: could not clear previous check results in {ctx.parts_dir}: {exc}"
                ) from None
        else:
            with _advisory(f"could not clear {ctx.parts_dir}"):
                shutil.rmtree(ctx.parts_dir, ignore_errors=True)


def _configure_update_checks(config, ctx, rules: list[str]) -> None:
    import os

    from .library.acceptance import UpdateChecks, required_checks

    try:
        required = required_checks(rules)
    except ValueError as exc:
        raise pytest.UsageError(f"vistest_update_checks: {exc}") from exc
    ctx.protected_snapshots = set(required)
    if ctx.update_target is not None and not _is_worker(config):
        checks = required.get(os.path.normcase(ctx.update_target))
        if checks:
            config._vistest_update_checks = UpdateChecks(checks)
            config.pluginmanager.register(config._vistest_update_checks)


def _configure_ci(config, ctx, path: Path | None, manifest: Path | None) -> None:
    ctx.report_baseline_digest = path is not None
    if _is_worker(config):
        ctx.report_parts_dir = Path(config.workerinput["vistest_parts_dir"])
        return

    from tempfile import TemporaryDirectory

    from .report import ci, coverage
    from .report.library import Parts

    if manifest is not None:
        try:
            if manifest.resolve() == ctx.report.resolve() or (
                path is not None and manifest.resolve() == path.resolve()
            ):
                raise ValueError("the manifest and report files need different paths")
            config._vistest_required_snapshots = coverage.load(manifest)
        except (OSError, ValueError) as exc:
            raise pytest.UsageError(
                f"vistest: invalid required snapshots file {manifest}: {exc}"
            ) from exc
    try:
        if path is not None:
            if path.resolve() == ctx.report.resolve():
                raise pytest.UsageError(
                    "vistest: the HTML and JSON reports need different paths"
                )
            ci.write(path, Parts())
        parts = TemporaryDirectory(prefix="vistest-pytest-")
        config.add_cleanup(parts.cleanup)
        ctx.report_parts_dir = Path(parts.name)
    except OSError as exc:
        raise pytest.UsageError(f"vistest: could not initialize CI reporting: {exc}") from exc
    config._vistest_json_report = path
    config._vistest_ci_issues = {}


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    if hasattr(node.config, "_vistest_ci_issues"):
        node.workerinput["vistest_parts_dir"] = str(node.config._vistest_context.parts_dir)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    issues = getattr(node.config, "_vistest_ci_issues", None)
    if issues is None:
        return
    if error is not None:
        issues["worker_errors"] = issues.get("worker_errors", 0) + 1
    worker_issues = getattr(node, "workeroutput", {}).get("vistest_report_issues", {})
    for issue, count in worker_issues.items():
        issues[issue] = issues.get(issue, 0) + count


def pytest_collection_finish(session):
    """Count the requests of every browser context the tests will create.

    The readiness wait before a screenshot (capture/ready.py) cannot see a
    request the page started before the check: the count has to run from the
    moment the context is created. Playwright gives no event for that, so its
    sync API's three ways of making a context are wrapped
    (`capture.inflight.install_hooks`). Only when the tests imported
    Playwright — by the end of collection they have — and
    `capture.track_requests` is on (the default).
    """
    import sys

    if "playwright.sync_api" not in sys.modules:
        return
    ctx = getattr(session.config, "_vistest_context", None)
    with _advisory("could not count the requests of browser contexts"):
        if ctx is not None and not ctx.config.capture.track_requests:
            return
        from .capture.inflight import install_hooks

        install_hooks()


def pytest_collectreport(report):
    if report.failed:
        from .library.context import current

        ctx = current()
        if ctx.update_target is not None:
            ctx.count_report_issue("collection_errors")


def pytest_unconfigure(config):
    with _advisory("could not release the library context"):
        from .library import context as _context

        _context.uninstall()


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    """Assemble the report. Once, in the process that owns the run.

    Report assembly is advisory by default. With --vistest-require-checks,
    a successful session needs a report containing at least one check.
    """
    config = session.config
    if _is_worker(config):
        if "vistest_parts_dir" in config.workerinput:
            config.workeroutput["vistest_report_issues"] = config._vistest_context.report_issues
        return
    ctx = config._vistest_context
    selected = _finish_selected_update(session, ctx) if ctx.update_target is not None else None
    with _advisory("the report could not be assembled"):
        _finish(session, exitstatus, selected)
    parts = getattr(config, "_vistest_parts", None)
    if config.getoption("--vistest-require-checks") and (parts is None or not parts.entries):
        config._vistest_required_checks_missing = True
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if hasattr(config, "_vistest_ci_issues"):
        _finish_ci(session, parts if parts is not None else selected)


def _finish_ci(session, parts) -> None:
    from .report import ci, coverage
    from .report.library import read_parts

    config = session.config
    ctx = config._vistest_context
    issues = config._vistest_ci_issues
    for issue, count in ctx.report_issues.items():
        issues[issue] = issues.get(issue, 0) + count
    exit_code = int(session.exitstatus)
    if (session.shouldstop or session.shouldfail or exit_code not in (
        pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED, pytest.ExitCode.NO_TESTS_COLLECTED
    )):
        issues["run_stopped_early"] = 1

    path = config._vistest_json_report
    try:
        if parts is None:
            parts = read_parts(ctx.parts_dir)
        required = getattr(config, "_vistest_required_snapshots", None)
        result = None
        if required is not None:
            result = coverage.check(required, parts)
            config._vistest_coverage = result
            if result["status"] == "failed" and session.exitstatus == pytest.ExitCode.OK:
                session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if path is not None:
            ci.write(path, parts, exit_code=int(session.exitstatus), issues=issues,
                     coverage=result,
                     baseline_update_blocked=getattr(config, "_vistest_blocked", None))
    except OSError as exc:
        config._vistest_json_error = f"Could not finalize CI report: {exc}"
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


def _finish_selected_update(session, ctx):
    import os

    from .library.acceptance import publish
    from .report.library import Parts, read_parts

    config = session.config
    try:
        parts = read_parts(ctx.parts_dir)
    except OSError:
        parts = Parts(unreadable=1)
    selected_path = os.path.normcase(ctx.update_target)
    rows = [entry for entry in parts.entries
            if os.path.normcase(f'{entry.get("key")}.png') == selected_path]
    checks = getattr(config, "_vistest_update_checks", None)
    unmet = checks.unmet() if checks and any(r.get("update_candidate") for r in rows) else []
    if (parts.unreadable or ctx.report_issues or config._vistest_ci_issues
            or session.shouldstop or session.shouldfail or session.exitstatus not in (
                pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED,
                pytest.ExitCode.NO_TESTS_COLLECTED
            )):
        error = "the run did not collect a complete set of visual check results"
    elif not rows:
        error = "the selected snapshot was not checked"
    elif len(rows) != 1 or rows[0]["key"] in parts.collisions:
        error = "multiple checks own the selected baseline"
    elif not rows[0].get("nodeid") or rows[0].get("verdict") == "error":
        error = "the selected check did not finish with a usable result"
    elif unmet:
        error = "required functional checks did not pass"
    else:
        try:
            update = publish(ctx.parts_dir, ctx.store, rows[0])
        except (OSError, ValueError) as exc:
            error = str(exc)
        else:
            if update is not None and ctx.report_baseline_digest:
                rows[0]["baseline_update"] = update
            action = "Accepted" if update is not None else "No update for"
            config._vistest_update_message = f"{action} {ctx.update_target}"
            return parts

    config._vistest_blocked = {"snapshot": ctx.update_target, "reason": error, "checks": unmet}
    for check in unmet:
        error += f"\n  {check['nodeid']} ({check['reason']})"
    config._vistest_update_message = f"Baseline update blocked for {ctx.update_target}: {error}"
    config._vistest_ci_issues["baseline_update_blocked"] = 1
    for entry in rows:
        if entry.get("update_candidate"):
            entry.update(verdict="error", action="error", reason=error,
                         lines=[["reason", error]])
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    return parts


def _finish(session, exitstatus, prepared=None) -> None:
    config = session.config
    ctx = getattr(config, "_vistest_context", None)
    if ctx is None or _is_worker(config):
        return
    if not any(ctx.parts_dir.glob("*.json")):
        #  No visual checks ran. An empty report file would be worse than none:
        #  next week somebody opens it and concludes everything passed.
        return

    from .report.library import build

    options = {"parts": prepared} if prepared is not None else {}
    parts = build(ctx.parts_dir, ctx.report, title=f"VisTest — {ctx.root.name}", **options)
    config._vistest_parts = parts

    if parts.collisions and exitstatus == 0:
        #  Two tests comparing against one baseline is not a reporting problem
        #  to mention in passing. Under `--vistest-update` they overwrite each
        #  other's file in the user's repository and whichever finished last
        #  decides what the baseline is — which under `-n` is not even the same
        #  test twice in a row. A green run that did that is worse than a red
        #  one, so the run goes red.
        session.exitstatus = 1


#: Suppressed differences spelled out in the run summary without -v.
SUMMARY_SUPPRESSED = 5


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Print where things went. Advisory to the last line.

    This is the final hook of the run and it prints; there is nothing here
    worth a session for. It has also been handed `parts` assembled from files
    written by other processes, which is exactly the kind of input that is
    occasionally not what it claims.
    """
    with _advisory("the summary could not be printed"):
        _summary(terminalreporter, exitstatus, config)


def _coverage_summary(terminalreporter, coverage: dict) -> None:
    if coverage["status"] == "passed":
        terminalreporter.write_line(f'Required snapshot comparisons: {coverage["required"]}')
        return

    for row in coverage["missing"]:
        platform = row["platform"] or "flat"
        alternatives = ", ".join(value or "flat" for value in row["observed_platforms"])
        observed = f" (observed on {alternatives})" if alternatives else ""
        terminalreporter.write_line(
            f'Missing required snapshot: {row["name"]} [{platform}]{observed}', red=True
        )
    for row in coverage["unverified"]:
        terminalreporter.write_line(
            f'Required snapshot has no comparison: {row["name"]} [{row["platform"] or "flat"}]',
            red=True,
        )


def _summary(terminalreporter, exitstatus, config) -> None:
    parts = getattr(config, "_vistest_parts", None)
    ctx = getattr(config, "_vistest_context", None)
    missing = getattr(config, "_vistest_required_checks_missing", False)
    json_error = getattr(config, "_vistest_json_error", None)
    coverage = getattr(config, "_vistest_coverage", None)
    update_message = getattr(config, "_vistest_update_message", None)
    if parts is None and not (missing or json_error or coverage is not None or update_message):
        return

    terminalreporter.write_sep("-", "vistest")
    if json_error:
        terminalreporter.write_line(json_error, red=True, bold=True)
    if missing:
        terminalreporter.write_line(
            "--vistest-require-checks: no visual checks recorded in this run's report",
            red=True, bold=True,
        )
    if coverage is not None:
        _coverage_summary(terminalreporter, coverage)
    if update_message:
        terminalreporter.write_line(update_message)

    if parts is not None:
        for key, tests in sorted(parts.collisions.items()):
            terminalreporter.write_line(
                f"name collision: {key} — written by {', '.join(tests)}",
                red=True, bold=True)
            terminalreporter.write_line(
                "  these tests compare against one baseline; only the last to "
                "finish is in the report"
                + (", and with --vistest-update they overwrite each other's baseline file"
                   if ctx is not None and ctx.update and ctx.update_target is None else "")
                + ". Give each check its own name.")

        #  Differences the engine did not count, said out loud whatever the
        #  outcome: "1 difference suppressed as rendering noise".
        from .plugins.runtime import say_suppressed
        from .report.library import total_suppressed

        for line in say_suppressed(total_suppressed(parts.entries)):
            terminalreporter.write_line(line, yellow=True)
        #  The first few, with the reason the engine gave: each one is a
        #  claim about the pixels that somebody can disagree with.
        from .library.errors import suppressed_line

        listed = [(e.get("name") or e.get("nodeid") or "?", r)
                  for e in parts.entries
                  for r in (e.get("suppressed") or []) if isinstance(r, dict)]
        shown = listed if config.getoption("verbose") > 0 else listed[:SUMMARY_SUPPRESSED]
        for name, r in shown:
            terminalreporter.write_line(f"  {name}: {suppressed_line(r)}")
        if len(shown) < len(listed):
            terminalreporter.write_line(
                f"  ... {len(listed) - len(shown)} more: -v lists them all, "
                "the report shows each on its snapshot")

        if parts.unreadable:
            terminalreporter.write_line(
                f"{parts.unreadable} check"
                f"{'s' if parts.unreadable != 1 else ''} could not be read "
                "into this report")

        if parts.report is not None:
            terminalreporter.write_line(f"Report: {parts.report}")
        if ctx is not None and ctx.update and ctx.update_target is None:
            terminalreporter.write_line(
                f"--vistest-update={ctx.update_mode}: baselines written to "
                f"{ctx.baselines} — commit them, or CI has nothing to compare "
                "against.")


# --------------------------------------------------------------------------- #
#  Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def vistest_config(request):
    """The loaded `VisTestConfig` for this run."""
    return request.config._vistest_context.config


@pytest.fixture
def vistest(request):
    """`expect_screenshot`, for suites that would rather ask for a fixture.

    Identical to importing the function. It exists because a fixture is
    discoverable — `pytest --fixtures` lists it with this docstring — and
    because a project that wants to wrap every check in its own defaults has
    one place to override.
    """
    from . import expect_screenshot

    request.node.add_marker(pytest.mark.visual)
    return expect_screenshot


# --------------------------------------------------------------------------- #
#  Reporting into pytest itself
# --------------------------------------------------------------------------- #
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Attach the visual diff to the report — and never do worse than that.

    This is a hookwrapper, so an exception raised here does not fail one test:
    pytest turns it into INTERNALERROR and the whole session dies, mid-run,
    with every remaining test unreported. Decorating a report is the least
    important thing this package does, and it is not allowed to cost a run.
    Everything below is therefore advisory: it either decorates, or warns.
    """
    outcome = yield
    try:
        report = outcome.get_result()
    except BaseException:
        #  Somebody else's hook failed, and pytest is already carrying that
        #  exception. Reading it here must not turn it into ours, and there is
        #  no report to decorate anyway.
        return
    with _advisory("the visual diff could not be attached to the report"):
        _describe_visual_failure(report, call)


def _describe_visual_failure(report, call) -> None:
    if call.when != "call" or call.excinfo is None:
        return

    error = call.excinfo.value
    from .library.errors import VisualCheckError

    if isinstance(error, VisualCheckError):
        #  The message is already the failure's own text: a "Visual diff"
        #  section with the same lines printed it twice (review v1, 4.2).
        _attach_allure_files(error.artifacts)
        if error.result is not None:
            _attach_allure_result(error.result)


def _allure():
    try:
        import allure
    except ImportError:
        return None
    return allure


def _attach_allure_files(artifacts: dict) -> None:
    allure = _allure()
    if allure is None:
        return
    titles = {"baseline": "Baseline", "actual": "Actual screenshot",
              "diff": "What changed"}
    for key, path in artifacts.items():
        if not path or key == "report" or not Path(path).exists():
            continue
        allure.attach.file(path, name=titles.get(key, key),
                           attachment_type=allure.attachment_type.PNG)


def _attach_allure_result(result) -> None:
    allure = _allure()
    if allure is None:
        return
    allure.attach(result.to_json(), name="result.json",
                  attachment_type=allure.attachment_type.JSON)
