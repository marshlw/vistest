# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

import json

import pytest

from scripts.measure_baseline_review import JOB_NAME, main, measure

RUN = 123456789
ATTEMPT = 2
SNAPSHOT = "chromium/profile"
COMMIT = "a" * 40
AUTHOR = 101
DIGEST = "b" * 64


@pytest.fixture
def job():
    return {
        "id": 90, "name": JOB_NAME, "run_id": RUN, "run_attempt": ATTEMPT,
        "head_sha": COMMIT, "status": "completed", "conclusion": "failure",
        "completed_at": "2026-12-05T12:00:10Z",
        "steps": [
            {"name": "Visual comparison", "conclusion": "failure",
             "completed_at": "2026-12-05T12:00:01Z"},
            {"name": "Upload visual evidence", "conclusion": "success",
             "completed_at": "2026-12-05T12:00:07Z"},
        ],
    }


@pytest.fixture
def report():
    return {"schema_version": 1, "status": "failed", "snapshots": [
        {"key": SNAPSHOT, "status": "failed", "actual_sha256": DIGEST},
    ]}


def review(review_id, when, *, decision="reject", commit=COMMIT, attempt=ATTEMPT,
           reviewer=202, reviewer_type="User", state="COMMENTED", snapshot=SNAPSHOT):
    return {
        "id": review_id, "commit_id": commit, "state": state, "submitted_at": when,
        "user": {"id": reviewer, "type": reviewer_type},
        "body": (f"Visual decision: {decision}\r\nRun attempt: {RUN}/{attempt}\r\n"
                 f"Snapshot: {snapshot}\r\n\r\nReason"),
    }


def test_cli_measures_the_first_matching_independent_decision(job, report, tmp_path, capsys):
    quick = "2026-12-05T12:00:11Z"
    reviews = [
        review(91, quick, reviewer=AUTHOR),
        review(92, quick, reviewer_type="Bot"),
        review(93, quick, commit="c" * 40),
        review(94, quick, attempt=1),
        review(95, quick, snapshot="unrelated"),
        review(96, quick, state="DISMISSED"),
        review(97, None, state="PENDING"),
        review(98, "2026-12-05T12:00:30Z", decision="accept"),
        review(99, "2026-12-05T15:00:24+03:00"),
    ]
    for key, data in {
        "jobs": [{"jobs": [{**job, "run_attempt": 1}]}, {"jobs": [job]}],
        "reviews": [reviews[:4], reviews[4:]],
        "pr": {"user": {"id": AUTHOR}},
        "report": report,
    }.items():
        (tmp_path / f"{key}.json").write_text(json.dumps(data), encoding="utf-8")
    main([
        "--jobs", str(tmp_path / "jobs.json"), "--reviews", str(tmp_path / "reviews.json"),
        "--pr", str(tmp_path / "pr.json"), "--report", str(tmp_path / "report.json"),
        "--run", str(RUN), "--attempt", str(ATTEMPT), "--snapshot", SNAPSHOT,
        "--expected", "reject",
    ])
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "measured"
    assert result["job_id"] == 90
    assert result["review_id"] == 99
    assert result["review_submitted_at"] == "2026-12-05T12:00:24+00:00"
    assert result["actual_sha256"] == DIGEST
    assert result["evidence_seconds"] == 6
    assert result["decision_seconds"] == 14
    assert result["agrees_with_expected"] is True


@pytest.mark.parametrize(("reviewed_at", "status"), [
    (None, "awaiting_review"),
    ("2026-12-05T12:00:09Z", "review_before_job_end"),
])
def test_partial_results_never_supply_decision_elapsed_time(job, report, reviewed_at, status):
    reviews = [review(99, reviewed_at)] if reviewed_at else []
    result = measure([job], reviews, AUTHOR, report,
                     run=RUN, attempt=ATTEMPT, snapshot=SNAPSHOT)
    assert result["status"] == status
    assert result["evidence_seconds"] == 6
    assert "decision_seconds" not in result


@pytest.mark.parametrize("problem", ["duplicate", "upload", "report", "snapshot", "time"])
def test_setup_issues_stay_out_of_the_sample(job, report, problem):
    jobs = [job]
    if problem == "duplicate":
        jobs.append({**job, "id": 91})
    elif problem == "upload":
        job["steps"][1]["conclusion"] = "failure"
    elif problem == "report":
        report["status"] = "incomplete"
    elif problem == "snapshot":
        report["snapshots"][0]["status"] = "missing_baseline"
    elif problem == "time":
        job["completed_at"] = "2026-12-05T12:00:05Z"
    reviews = [review(99, "2026-12-05T12:00:24Z")]
    result = measure(jobs, reviews, AUTHOR, report, run=RUN, attempt=ATTEMPT, snapshot=SNAPSHOT)
    assert result["status"] == "setup_issue"
    assert "decision_seconds" not in result
