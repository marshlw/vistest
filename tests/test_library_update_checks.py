# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""Functional prerequisites for a selected baseline, through real pytest sessions."""

import hashlib
import json

import pytest

from vistest.storage.base import SnapshotKey
from vistest.storage.file import FileStore

from .test_library_update import PICTURE_SOURCE, picture, run

KEY = SnapshotKey("shop/form.png", "mobile")
TARGET = KEY.relpath.as_posix()
SELECT = ("--vistest-update=changed", f"--vistest-update-snapshot={TARGET}",
          "--vistest-json-report=result.json")
CHECK = "test_form.py::test_restore[new]"


@pytest.fixture
def form(tmp_path):
    (tmp_path / "pytest.ini").write_text(f"""[pytest]
vistest_update_checks =
    {TARGET} = test_form.py::test_open
    {TARGET} = {CHECK}
    desktop/shop/form.png = test_other.py::test_other
""", "utf-8")
    (tmp_path / "test_capture.py").write_text(PICTURE_SOURCE + """
def test_capture():
    expect_screenshot(picture("broken"), "shop/form.png", platform="mobile")
""", "utf-8")
    (tmp_path / "test_form.py").write_text("""
import pytest

def test_open():
    pass

@pytest.mark.parametrize("runner", ["new", "returning"])
def test_restore(runner):
    pass
""", "utf-8")
    store = FileStore(tmp_path / "__vistest__")
    store.put(KEY, picture("broken", "before"))
    return store


@pytest.mark.parametrize("workers", [(), ("-n", "2", "--dist=loadfile")],
                         ids=["serial", "xdist"])
def test_only_the_exact_parameter_in_the_current_run_counts(tmp_path, form, workers):
    code, output = run(tmp_path, *workers, *SELECT)
    assert code == 0 and "No update for" in output, output
    passport = form.meta_path_of(KEY).read_bytes()
    code, output = run(tmp_path, *workers, *SELECT, "-k", "not new", state="after")
    assert code == 1 and "3 passed" in output and f"{CHECK} (missing)" in output, output
    report = json.loads((tmp_path / "result.json").read_text("utf-8"))
    assert report["status"] == "incomplete"
    assert report["issues"]["baseline_update_blocked"] == 1
    assert report["snapshots"][0]["status"] == "error"
    assert "baseline_update" not in report["snapshots"][0]
    assert report["baseline_update_blocked"]["snapshot"] == TARGET
    assert report["baseline_update_blocked"]["checks"] == [
        {"nodeid": CHECK, "reason": "missing"}
    ]
    assert form.get(KEY) == picture("broken", "before")
    assert form.meta_path_of(KEY).read_bytes() == passport


@pytest.mark.parametrize("workers", [(), ("-n", "2", "--dist=loadfile")],
                         ids=["serial", "xdist"])
def test_unrelated_failure_does_not_veto_a_valid_update(tmp_path, form, workers):
    (tmp_path / "test_other.py").write_text("def test_other(): assert False\n", "utf-8")
    code, output = run(tmp_path, *workers, *SELECT, state="after")
    assert code == 1 and f"Accepted {TARGET}" in output, output
    assert form.get(KEY) == picture("broken", "after")
    report = json.loads((tmp_path / "result.json").read_text("utf-8"))
    assert "baseline_update_blocked" not in report
    assert report["status"] == "failed"
    assert report["snapshots"][0]["status"] == "baseline_updated"
    assert report["snapshots"][0]["baseline_update"] == {
        "before_sha256": hashlib.sha256(picture("broken", "before")).hexdigest(),
        "after_sha256": hashlib.sha256(form.get(KEY)).hexdigest(),
    }


def test_all_nonpassing_phases_block_creation_and_report_the_reasons(tmp_path):
    checks = {"bad": "failed", "before": "setup error", "after": "teardown error",
              "skip": "skipped", "known": "xfailed", "surprise": "xpassed"}
    lines = [f"    {TARGET} = test_cases.py::test_{name}\n" for name in checks]
    (tmp_path / "pytest.ini").write_text("[pytest]\nvistest_update_checks =\n" + "".join(lines),
                                         "utf-8")
    (tmp_path / "test_cases.py").write_text(PICTURE_SOURCE + """
import pytest

def test_capture():
    expect_screenshot(picture("broken"), "shop/form.png", platform="mobile")

@pytest.fixture
def broken_setup():
    raise RuntimeError()

@pytest.fixture
def broken_teardown():
    yield
    raise RuntimeError()

def test_bad(): assert False
def test_before(broken_setup): pass
def test_after(broken_teardown): pass
def test_skip(): pytest.skip("not exercised")
def test_known(): pytest.xfail("known failure")
@pytest.mark.xfail
def test_surprise(): pass
""", "utf-8")
    code, output = run(tmp_path, *SELECT)
    assert code == 1 and f"Baseline update blocked for {TARGET}" in output, output
    report = json.loads((tmp_path / "result.json").read_text("utf-8"))
    expected = [{"nodeid": f"test_cases.py::test_{name}", "reason": reason}
                for name, reason in checks.items()]
    assert report["baseline_update_blocked"]["checks"] == expected
    for check in expected:
        assert f"{check['nodeid']} ({check['reason']})" in output
    store = FileStore(tmp_path / "__vistest__")
    assert store.get(KEY) is None and not store.meta_path_of(KEY).exists()


def test_bulk_updates_only_write_unprotected_baselines(tmp_path, form):
    (tmp_path / "test_other.py").write_text(PICTURE_SOURCE + """
def test_other():
    expect_screenshot(picture("same"), "unprotected.png")
""", "utf-8")
    code, output = run(tmp_path, "--vistest-update=all", state="after")
    assert code == 1 and "ScreenshotMismatch" in output, output
    assert f'--vistest-update-snapshot="{TARGET}"' in output
    assert form.get(KEY) == picture("broken", "before")
    assert form.get(SnapshotKey("unprotected.png")) == picture("same", "after")


@pytest.mark.parametrize("rule", ["../form.png = test_form.py::test_open", "form.png = "])
def test_invalid_rules_stop_updates_before_any_write(tmp_path, form, rule):
    (tmp_path / "pytest.ini").write_text(f"[pytest]\nvistest_update_checks = {rule}\n",
                                         "utf-8")
    code, output = run(tmp_path, *SELECT, state="after")
    assert code == 4 and "vistest_update_checks" in output, output
    assert form.get(KEY) == picture("broken", "before")
