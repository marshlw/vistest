# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""Measure one baseline review using exported GitHub Actions and PR data."""

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path

JOB_NAME = "Visual baseline pilot"
DECISIONS = ("accept", "reject", "defer")
REVIEW_STATES = {"APPROVED", "CHANGES_REQUESTED", "COMMENTED"}


def _utc(value):
    clock = datetime.fromisoformat(value)
    if clock.tzinfo is None:
        raise ValueError(f"Expected a timestamp with a timezone: {value}")
    return clock.astimezone(UTC)


def _first_review(reviews, author_id, commit, run_attempt, snapshot):
    submitted = []
    for review in reviews:
        user = review.get("user") or {}
        if (user.get("id") in (None, author_id) or user.get("type") != "User"
                or review.get("commit_id") != commit or review.get("state") not in REVIEW_STATES
                or not review.get("submitted_at")):
            continue
        lines = (review.get("body") or "").strip().splitlines()[:3]
        if len(lines) != 3 or lines[1:] != [
            f"Run attempt: {run_attempt}", f"Snapshot: {snapshot}",
        ]:
            continue
        decision = lines[0].removeprefix("Visual decision: ")
        if lines[0].startswith("Visual decision: ") and decision in DECISIONS:
            submitted.append((_utc(review["submitted_at"]), review["id"], decision))
    return min(submitted, default=None)


def measure(jobs, reviews, author_id, report, *, run, attempt, snapshot, expected=None,
            job_name=JOB_NAME):
    """Keep setup issues, undecided cases and early reviews out of the elapsed sample."""
    result = {"run_id": run, "run_attempt": attempt, "snapshot": snapshot,
              "expected": expected, "status": "setup_issue"}
    matches = [
        job for job in jobs
        if (job["name"], job["run_id"], job.get("run_attempt")) == (job_name, run, attempt)
    ]
    if len(matches) != 1:
        return {**result, "reason": "Expected exactly one pilot job for this run attempt"}
    job, = matches
    result.update(job_id=job["id"], commit=job["head_sha"])
    if job["status"] != "completed" or job["conclusion"] != "failure":
        return {**result, "reason": "The pilot job did not finish with failure"}
    steps = {step["name"]: step for step in job["steps"]}
    comparison = steps.get("Visual comparison", {})
    upload = steps.get("Upload visual evidence", {})
    if comparison.get("conclusion") != "failure" or upload.get("conclusion") != "success":
        return {**result, "reason": "Expected failed comparison and successful upload"}
    compared_at = _utc(comparison["completed_at"])
    uploaded_at = _utc(upload["completed_at"])
    job_end = _utc(job["completed_at"])
    result.update(comparison_completed_at=compared_at.isoformat(),
                  evidence_uploaded_at=uploaded_at.isoformat(),
                  job_completed_at=job_end.isoformat())
    if not compared_at <= uploaded_at <= job_end:
        return {**result, "reason": "The job timestamps are out of sequence"}
    if report is None or report.get("schema_version") != 1 or report.get("status") != "failed":
        return {**result, "reason": "Expected a failed version 1 CI report"}
    rows = [row for row in report["snapshots"] if row["key"] == snapshot]
    if (len(rows) != 1 or rows[0]["status"] != "failed"
            or not re.fullmatch(r"[a-f0-9]{64}", rows[0].get("actual_sha256") or "")):
        return {**result, "reason": "Expected one failed snapshot with an actual SHA-256"}
    result.update(evidence_seconds=(uploaded_at - compared_at).total_seconds(),
                  actual_sha256=rows[0]["actual_sha256"])
    review = _first_review(reviews, author_id, job["head_sha"], f"{run}/{attempt}", snapshot)
    if review is None:
        return {**result, "status": "awaiting_review"}
    reviewed_at, review_id, decision = review
    result.update(review_id=review_id, decision=decision,
                  review_submitted_at=reviewed_at.isoformat())
    if expected is not None:
        result["agrees_with_expected"] = decision == expected
    if reviewed_at < job_end:
        return {**result, "status": "review_before_job_end"}
    return {**result, "status": "measured",
            "decision_seconds": (reviewed_at - job_end).total_seconds()}


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", required=True, type=Path,
                        help="job pages from gh api --paginate --slurp")
    parser.add_argument("--reviews", required=True, type=Path,
                        help="review pages from gh api --paginate --slurp")
    parser.add_argument("--pr", required=True, type=Path, help="PR JSON, including the author")
    parser.add_argument("--report", type=Path, help="ci.json from the attempt's artifact")
    parser.add_argument("--run", required=True, type=int)
    parser.add_argument("--attempt", required=True, type=int)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--expected", choices=DECISIONS)
    parser.add_argument("--job-name", default=JOB_NAME)
    args = parser.parse_args(argv)
    try:
        jobs = [job for page in _read(args.jobs) for job in page["jobs"]]
        reviews = [review for page in _read(args.reviews) for review in page]
        author_id = _read(args.pr)["user"]["id"]
        report = _read(args.report) if args.report else None
        result = measure(jobs, reviews, author_id, report, run=args.run, attempt=args.attempt,
                         snapshot=args.snapshot, expected=args.expected, job_name=args.job_name)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(f"Could not read pilot data: {exc}")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
