# Baseline review timing on GitHub Actions

Measure the time from the visual job's completion to an independent
reviewer's first submitted decision. Use a short-lived pilot PR with
synthetic data for each case. Keep the approved baseline fixed while
producing the failing report.

## Capture the failure

Add this example job to the pilot repository's pull request workflow.
Use the visual test path and setup steps from your project. Install a
VisTest build that provides the [CI JSON PNG hashes](../GUIDE.md#ci-json-report)
before running pytest.
Point `--vistest-baselines` at the committed PNG directory.

```yaml
visual-pilot:
  name: Visual baseline pilot
  runs-on: ubuntu-latest
  permissions:
    contents: read
  steps:
    - uses: actions/checkout@v5
      with:
        ref: ${{ github.event.pull_request.head.sha }}
        persist-credentials: false
    - uses: actions/setup-python@v6
      with:
        python-version: "3.12"
    - name: Install project and test dependencies
      run: python -m pip install -e ".[browser]"
    - name: Install Chromium
      run: python -m playwright install --with-deps chromium
    - name: Visual comparison
      run: >-
        python -m pytest tests/test_profile_visual.py -q --tb=short
        --vistest-require-checks
        --vistest-baselines=__vistest__
        --vistest-json-report=visual-review/ci.json
        --vistest-report=visual-review/report.html
    - name: Upload visual evidence
      if: ${{ !cancelled() }}
      uses: actions/upload-artifact@v4
      with:
        name: visual-review-${{ github.run_id }}-${{ github.run_attempt }}
        path: |
          visual-review/ci.json
          visual-review/report.html
        if-no-files-found: error
```

For pilot runs, keep both reports. A comparable failure has
`status: failed` in the CI JSON and a `failed` row for the selected key.
Record a missing baseline, incomplete results, or a failed artifact upload
as a setup issue. Count unchanged controls that fail separately. The job
keeps pytest's failing result and uploads the evidence in a later step.
[GitHub Actions status expressions](https://docs.github.com/en/actions/reference/workflows-and-actions/expressions#status-check-functions)

## Collect a decision

Give the reviewer the task intent, artifact link, and the snapshot key. If
there is a proposed baseline, give them the PNG or its SHA-256. Keep expected
outcomes with the pilot organizer until decisions have been recorded. Include
an intentional change, a regression, and a case that requires further evidence.

Use the first submitted PR review for this case and commit from a reviewer
other than the author. A review of type **Comment** can record the decision
without changing PR approval state. Start the review with three lines and
include a short reason below them.

```text
Visual decision: accept
Run attempt: 123456789/1
Snapshot: chromium/profile
```

Use `accept` for the expected change with a matching PNG, `reject` for a
regression, and `defer` if an approval or the matching PNG is missing. For
acceptance, compare the failed JSON's `actual_sha256` with the proposed PNG
and check the same digest in the acceptance report, the committed PNG, and
the verification run's `baseline_sha256`.

## Calculate the intervals

Read the exact Actions attempt and the review's submission timestamp from
GitHub. The job and review must reference the same PR head commit. Use the
attempt from the reviewer’s record, since a rerun can share the original run ID.

```bash
repo=OWNER/REPO
run=123456789
attempt=1
pr=42
gh api --paginate --slurp "repos/$repo/actions/runs/$run/attempts/$attempt/jobs" > jobs.json
gh api --paginate --slurp "repos/$repo/pulls/$pr/reviews" > reviews.json
```

Pick the **Visual baseline pilot** job. Record `completed_at` for the
failed **Visual comparison** step, the successful **Upload visual evidence**
step, and the job itself. The chosen PR review supplies `submitted_at`.
[GitHub workflow jobs API](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)
· [GitHub PR reviews API](https://docs.github.com/en/rest/pulls/reviews#list-reviews-for-a-pull-request)

| Interval | Start | End |
| --- | --- | --- |
| Evidence preparation and upload | Visual comparison step completed | Upload step completed |
| Failed CI to decision | Visual job completed | PR review submitted |

Store these four UTC timestamps, the run, attempt, job, review, snapshot
key, verified decision, and expected outcome in the pilot results. Calculate
elapsed seconds in UTC. If a review arrived before the job completed, report
that case separately with its timestamps. Report the sample size, median and
range for comparable cases, and decision agreement with the expected outcomes.
Record cases with no submitted decision separately.
