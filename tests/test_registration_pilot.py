# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""A year change can look correct while registration silently changes consent."""

import json

import pytest

from .test_library_update import run

FORM = """
<!doctype html>
<style>form { width: 420px; padding: 16px; font: 20px Arial } h1 { font-size: 38px }</style>
<form>
  <h1>New Year Run YEAR</h1>
  <label>Name <input id="runner"></label>
  <p><label><input id="listed" type="checkbox"> Show me on the public list</label></p>
  <button>Register</button>
</form>
<script>
  const form = document.querySelector("form");
  const runner = document.querySelector("#runner");
  const listed = document.querySelector("#listed");
  const draft = JSON.parse(sessionStorage.getItem("draft"));
  listed.checked = "STATE" === "first";
  form.oninput = () => sessionStorage.setItem("draft",
      JSON.stringify({name: runner.value, listed: listed.checked}));
  if (draft) requestAnimationFrame(() => {
    runner.value = draft.name;
    listed.checked = draft.listed || "STATE" === "reload";
    form.dataset.restored = "yes";
  });
</script>
"""

FIXTURE = """
import os
from pathlib import Path
import pytest

@pytest.fixture
def registration(page, request):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "serial")
    Path(request.node.originalname).write_text(worker)
    state = os.environ["DEMO_STATE"]
    year = "2026" if state == "before" else "2027"
    html = Path("form.html").read_text().replace("YEAR", year).replace("STATE", state)
    page.route("https://run.test/", lambda route: route.fulfill(body=html,
                                                               content_type="text/html"))
    page.goto("https://run.test/")
    return page
"""

CONSENT = """
def test_initial(registration):
    assert not registration.get_by_label("Show me on the public list").is_checked()

def test_reload(registration):
    registration.get_by_label("Name").fill("New runner")
    registration.reload()
    registration.locator("form[data-restored=yes]").wait_for()
    assert registration.get_by_label("Name").input_value() == "New runner"
    assert not registration.get_by_label("Show me on the public list").is_checked()
"""

CAPTURE = """
from vistest import expect_screenshot

def test_capture(registration):
    expect_screenshot(registration.locator("form"), "signup.png", platform="chromium")
"""


@pytest.mark.parametrize("workers", [(), ("-n", "2", "--dist=loadfile")],
                         ids=["serial", "xdist"])
def test_registration_consent(tmp_path, workers):
    pytest.importorskip("pytest_playwright")
    (tmp_path / "form.html").write_text(FORM, "utf-8")
    (tmp_path / "conftest.py").write_text(FIXTURE, "utf-8")
    (tmp_path / "test_capture.py").write_text(CAPTURE, "utf-8")
    (tmp_path / "test_consent.py").write_text(CONSENT, "utf-8")
    target = "chromium/signup.png"
    initial = "test_consent.py::test_initial[chromium]"
    reload = "test_consent.py::test_reload[chromium]"
    (tmp_path / "pytest.ini").write_text(f"""[pytest]
vistest_update_checks =
    {target} = {initial}
    {target} = {reload}
""", "utf-8")
    opts = (*workers, "--vistest-update=changed", f"--vistest-update-snapshot={target}",
            "--vistest-json-report=result.json")
    code, output = run(tmp_path, *opts)
    if "Executable doesn't exist" in output or "playwright install" in output:
        pytest.skip("no Chromium for Playwright on this machine")
    assert code == 0, output
    png = tmp_path / "__vistest__" / target
    passport = png.with_suffix(".json")
    before = png.read_bytes(), passport.read_bytes()
    actual = tmp_path / ".vistest" / "actual" / target

    def attempt(state, *args):
        actual.unlink()
        code, output = run(tmp_path, *opts, *args, state=state)
        if workers:
            assert (tmp_path / "test_capture").read_text() != (
                tmp_path / "test_initial").read_text()
        report = json.loads((tmp_path / "result.json").read_text("utf-8"))
        return code, output, report

    # Typing a name also saves the preselected checkbox in the draft.
    for state, checks, reason in [("first", [initial, reload], "failed"),
                                  ("reload", [reload], "failed"),
                                  ("omitted", [reload], "missing")]:
        args = ("-k", "not test_reload") if state == "omitted" else ()
        code, output, report = attempt(state, *args)
        assert code == 1 and f"Baseline update blocked for {target}" in output, output
        assert all(f"{check} ({reason})" in output for check in checks), output
        assert report["baseline_update_blocked"]["checks"] == [
            {"nodeid": check, "reason": reason} for check in checks
        ]
        assert "baseline_update" not in report["snapshots"][0]
        assert (png.read_bytes(), passport.read_bytes()) == before
        if state == "reload":
            reload_png = actual.read_bytes()
        if state == "omitted":
            assert "2 passed" in output, output

    code, output, report = attempt("year")
    assert code == 0 and report["snapshots"][0]["status"] == "baseline_updated", output
    assert png.read_bytes() == actual.read_bytes() == reload_png != before[0]
    assert passport.read_bytes() != before[1]
