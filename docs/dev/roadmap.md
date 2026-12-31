# VisTest for QA teams

A QA lead needs to enforce visual coverage in CI, diagnose a red run, review
intentional changes, and trace a baseline decision after merge. This roadmap
complements the [development journal](journal.md).

| Priority | Work | Acceptance criteria |
| --- | --- | --- |
| P0 · implemented | Guard against empty visual runs | `--vistest-require-checks` fails a passing pytest job with zero recorded visual checks, in serial pytest and with xdist. |
| P0 · implemented | Machine-readable CI results | Versioned JSON includes the run outcome and status by snapshot key and platform. Parallel jobs can upload separate results. Empty and incomplete results are distinguishable. The maintainer verified this workflow in a real project. |
| P0 · implemented | Require specific snapshots and environments | CI flags a missing required key or platform even when other checks pass. Diagnostics show observed platforms and report renderer canary changes when detected. |
| P1 · implemented | Accept individual baselines | `--vistest-update-snapshot` selects one baseline path. The controller checks ownership across local xdist workers before writing the baseline. |
| P1 · implemented | [Require functional checks before accepting a baseline](#functional-checks-before-baseline-acceptance) | A protected snapshot can be updated only after all linked checks pass in the same run. A blocked update preserves the baseline and identifies the unmet check in CI. |
| P1 · verified on guest and authenticated screens | Diagnose unstable snapshots | `vistest diagnose` summarizes mixed verdicts, suppression reasons and observed renderer fingerprints across CI reports, grouped by snapshot, platform and baseline. The pilots below verified controlled changes in the real application. |
| P1 · released and verified on a real profile in `0.2.0a7` | Distinguish clipped controls from scrollbars | The browser probe detects changes to a clipped Save button and passes genuine right and bottom scrollbar changes, including inset tracks and transparent thumbs. The frozen corpora must also meet the engine acceptance criteria. |
| P1 · implemented | Trace a baseline decision across CI jobs | The failed, acceptance, and verification reports let a reviewer check the failing screenshot against the accepted and committed PNG by SHA-256. A blocked acceptance carries no confirmed update. |
| P2 · verified on guest login and authenticated profile | Pilot a horizontal overflow check | An opt-in Playwright assertion on a mobile viewport passes for a page that fits and a table with its own horizontal scroll. A deliberately oversized block widens the page and fails with the viewport width and overflow in CSS pixels. |

Engine quality remains a release criterion. Changes to the comparison cascade
are evaluated on the frozen and held-out corpora and on the real application.
For a team pilot, measure false failures, detection of known changes, and time
from CI failure to a baseline decision. The
[GitHub Actions pilot](baseline-review-pilot.md) defines the artifact and
review timestamps. Timing with independent reviewers remains open.

## Functional checks before baseline acceptance

The [pytest configuration](../GUIDE.md#pytest-flags-and-fixtures) links a
snapshot to exact test IDs with `vistest_update_checks`. The controller
holds the selected update until all results arrive. A failed, errored,
skipped or missing required check blocks the write. The pytest summary and
CI JSON (`baseline_update_blocked`) identify the snapshot, check and reason.

The local New Year Run pilot uses a synthetic registration form and a new
runner who has never opted in. It checks that the public-list checkbox is
unchecked on first load and after the form restores its draft on reload.
The same scenarios ran in serial pytest and on two local xdist workers,
with the screenshot and functional tests on different workers.

| Change from the 2026 baseline | Selected update |
| --- | --- |
| Year only, to 2027 | Accepted |
| Checkbox preselected on first load and saved in the draft | Blocked on both checks |
| Same 2027 PNG as the accepted case, checkbox switched on only after reload with its label unchanged | Blocked on reload |
| Reload check omitted, all collected tests passed | Blocked on the missing check |

Every blocked attempt kept the original PNG and passport byte for byte.
Run `python -m pytest -q tests/test_registration_pilot.py` with the browser
and dev extras and Playwright Chromium installed. The pilot used Windows,
Python 3.12.0, OpenCV 5.1.0, Playwright 1.58.0 and Chromium 145.0.7632.6.

## Windows verification

The full local run used Python 3.12.0, OpenCV 5.1.0, Playwright 1.58.0 and three
xdist workers.

```powershell
$env:PYTEST_XDIST_AUTO_NUM_WORKERS = "3"
$env:PYTHONIOENCODING = "utf-8"
python -m pytest -n auto -q --tb=short
```

The suite checks that a refused coroutine cannot resume and normalizes
JSON-escaped project paths before comparing reports from fresh directories.
Both checks previously failed on Windows with Python 3.12.0 and passed after
the fixes. The full run recorded 2,142 passed, 207 skipped, and six failed.
Each failure reproduced on the starting commit (`2550e63`). Four failures
were in the browser and live corpus tests and one was in the renderer
fingerprint test. The sixth was the `vistest bench` CLI test, which passes
when `PYTHONUTF8=1` makes the test process decode subprocess output as UTF-8.
The CLI test now sets `PYTHONIOENCODING=utf-8` for the subprocess and decodes its
output as UTF-8 even when the Windows parent uses a legacy code page.

## Guest-screen pilot

The pilot ran the real application's login and registration pages in local
headless Chromium through a fresh frontend build. It used Windows, Python
3.12.0, OpenCV 5.1.0 and Playwright 1.58.0 at 800 × 800 and 1× scale. A required
snapshot manifest covered both pages. The baseline files were held fixed
across the six measured runs.

```powershell
pytest -q --vistest-require-checks --vistest-require-snapshots required.json --vistest-json-report run-1.json
vistest diagnose run-1.json run-2.json run-3.json run-4.json run-5.json run-6.json
```

Login and registration passed in all three unchanged runs. Hiding the login
submit button in the browser caused both controlled runs to fail on login.
Registration passed in both. Both snapshots passed after restoring the button.
All six reports satisfied coverage for both snapshots. The diagnosis showed
one group with mixed verdicts, corresponding to login on the same baseline.
Both failing runs reported a renderer fingerprint matching that baseline.
Running the diagnosis on the four unchanged reports yielded zero mixed groups.

## Authenticated pilot

A fresh build of the real application used its login and profile APIs with a
synthetic account in a temporary PostgreSQL database. Chromium ran headless
on Windows with Python 3.12.0, OpenCV 5.1.0, Playwright 1.58.0, a 390 × 844
viewport, and 1× scale. The test verified the redirect to login, submitted
the credentials in the browser, and opened the account's profile. It compared
the closed profile and the edit form with the Save button scrolled into view.
A Playwright trial click checked that the button was unobstructed.

The test used the same flags for each measured run and held the baseline files
fixed. Each run directory kept its own HTML and JSON artifacts.

```powershell
python -m pytest ../test_authenticated_profile.py --rootdir=. -q --tb=short `
  --vistest-baselines=../baselines --vistest-require-checks `
  --vistest-require-snapshots=../required.json --vistest-json-report=ci.json
vistest diagnose clean-1/ci.json clean-2/ci.json clean-3/ci.json changed-1/ci.json changed-2/ci.json restored/ci.json
```

The two snapshots passed in all three unchanged runs and after restoration.
In both controlled runs, hiding Save caused only the edit snapshot to fail.
All six runs compared both required snapshots. Diagnosis isolated one mixed
group on the same baseline and reported matching renderer fingerprints in
both failed runs. Diagnosis of the four unchanged runs reported zero mixed
groups.

The first controlled failure took 23 seconds from local pytest exit to the
decision to reject a baseline update. The reviewer knew the mutation, used
the pytest failure and diff, and confirmed the renderer status in JSON. This
measurement covers one local review with the artifacts already available.

### Baseline review timing rehearsal

A single AI reviewer decided seven shuffled cases from ready-to-read
failure artifacts. Six cases came from local pytest runs of a synthetic profile
form and one reused the archived failure for the real clipped Save button in
0.2.0a7. The reviewer saw the task intent, reference and actual PNGs, and any
available screenshot and candidate SHA-256 values. The timer ran from presenting
each packet to recording Accept, Reject, or Defer. CI scheduling and artifact
preparation were outside this interval.

The seven decisions matched the preassigned outcomes. Two approved changes
were accepted, three regressions were rejected, and two cases were deferred
because the candidate PNG differed from the failed capture or approval was
missing. One rejected change included an approved label edit and an unintended
field removal, even though its candidate matched the failed capture byte for
byte. Median decision time was 6.3 seconds (5.4–6.5 seconds). The two accepted
PNGs were written by selected acceptance in isolated directories and each
passed its verification run with the same SHA-256. The measured local review
used Python 3.12.0, OpenCV 5.1.0, Playwright 1.58.0 and Chromium 145.0.7632.6.

This rehearsal measures review with prepared artifacts. The team pilot still
needs independent reviewers and hosted CI timestamps.

### Edge suppression

A separate run cropped the edit form with a Playwright locator. The fixed
navigation overlaid the Save label, leaving a strip of the button along the
bottom edge. When Save was hidden, VisTest classified the strip as
`scrollbar` and passed the check. Scrolling the control clear of the navigation
and comparing the viewport exposed the missing button.

CI reports now include counts by built-in suppression rule, so a passing run
can be inspected for `scrollbar` suppressions in `vistest diagnose`. A replay of
the cropped form with the same baseline recorded `"suppressed_by_rule":
{"scrollbar": 1}`. Diagnosis printed that rule when given the original and
new reports together.

An OpenCV 5.1.0 probe with `compare(expected, actual, engine="v2")` tried
requiring a visible thumb before suppressing an edge band. It caught the
clipped Save button and still suppressed a synthetic track with a visible
thumb. A synthetic track with a transparent thumb started failing. The
current rule is still in use.

A browser probe repeated the comparison on a fixed-width page with horizontal
overflow. In Chromium 145.0.7632.6, launched without Playwright's
`--hide-scrollbars` flag, the two CSS-styled scrollbars passed with the
current rule and failed with the proposed change. One had a visible thumb
and the other a transparent thumb. The default Chromium scrollbar already
failed with the current rule. This gives the next engine investigation two
browser-rendered noise pairs to preserve alongside the clipped-control
regression.

`python -m scripts.diagnose_scrollbars` now reproduces the clipped Save case
with a local HTML form and renders horizontal and vertical scrollbars with
flush or inset tracks and visible or transparent thumbs. It exits with code 1
if any verdict differs from the expected result. Run it from the repository
root with the browser extra and Playwright Chromium installed. With Chromium 145.0.7632.6
and OpenCV 5.1.0, the current rule passed all eight scrollbar cases and caught
the disappearance of an unobstructed Save button. It missed both addition
and removal of the clipped button.

Requiring a candidate band to touch a corner caught both clipped-button
changes but made all four inset scrollbar cases fail. We rejected that rule.
The probe also renders an edge control with the same size and color as an
inset track with a transparent thumb. Chromium produced identical pixels for
these two cases both before and after removal. The document reserved 12 CSS px
for the track and 0 for the control, measured as
`window.innerHeight - document.documentElement.clientHeight`. Extend the
capture-context experiment to scrollable elements and locator crops before
using this evidence in suppression.

### Capture-context experiment

The probe sampled matching CSS-pixel positions near the right and bottom edges
before and after taking each screenshot. The experimental v2 rule retained a
changed region when a hit-tested button appeared or disappeared at one of
those positions and both frames supplied observations without overlapping
scrollbar evidence. The pixel rule still handled missing facts or an
ambiguous scrollable area, including a potential overlay scrollbar with no
reserved gutter.

With Chromium 145.0.7632.6 and OpenCV 5.1.0, the same probe matched 27 of 30
expected verdicts with pixels alone and 30 with capture facts. Both clipped
Save changes failed as expected. A page-edge button with pixel-identical
frames to the removal of a genuine scrollbar also failed, and the genuine
scrollbar passed. All 24 combinations of page, scrollable locator and nested
crop, horizontal and vertical tracks, full-length and inset tracks, and
visible and transparent thumbs still passed. The pixel-identical pairs also
had identical actual-frame capture facts. The distinguishing evidence came
from the baseline frame. A baseline without facts kept the existing verdict.

The synthetic benchmarks with and without AI and the frozen browser benchmark
produced identical reports before and after the experiment. The frozen PNG
inputs exercise compatibility because they carry no capture facts. The full
Windows pytest run was red, so the comparator experiment stayed isolated.

This experiment supplied facts directly to the comparator. Live integration
needs frame-specific facts in the baseline passport and on every retry frame
that takes part in the verdict.

The integration candidate stores the observations in a snapshot passport tied
to the baseline PNG digest. Fresh observations accompany a later verdict
frame, including when that frame is accepted. In a Chromium run through
`expect_screenshot`, both clipped Save changes failed, the legacy passport
kept its pixel verdict, and the 24 genuine scrollbar comparisons passed.

### Released-package verification on the real form

The public wheel for 0.2.0a6 was run against a fresh build of the real
application with a synthetic account. A real Save click updated the profile
through its API, the new value survived reload, and the original value was
restored through the same form.

At the 390 × 844 viewport, the Locator rectangle measured 308 × 612.5 CSS px
and Chromium produced a 308 × 613 PNG. The release did not record edge
observations for the crop. Both runs with Save hidden passed via the
`scrollbar` rule. The two unchanged runs and the restored run passed, as
did the control screenshot of the closed profile in all five runs.

The development build maps CSS positions to Playwright's enclosing screenshot
rectangle in document coordinates and checks the resulting dimensions against
the PNG. Its baseline PNG was byte-identical to the released pilot's baseline
and its passport recorded 18 samples that hit Save. Both removal runs failed
on the crop and all three unchanged or restored runs passed. The closed
profile and required coverage stayed green in all five runs. `vistest diagnose`
reported one mixed group on the same baseline. The released pilot reported zero
mixed groups and two scrollbar suppressions. The old passport still gave its
pixel verdict when used with the development build.

The comparison used Chromium 145.0.7632.6, Playwright 1.58.0 and OpenCV 5.1.0.
From each isolated run directory the command was:

```powershell
python -m pytest "$pilot/test_release_pilot.py::test_real_clipped_save" --rootdir=. -q --tb=short `
  "--vistest-baselines=$baseline" --vistest-require-checks `
  "--vistest-require-snapshots=$manifest" --vistest-json-report=ci.json
```

## Horizontal overflow pilot

The real application's login form ran in Chromium 145.0.7632.6 with mobile
emulation at 390 × 844 CSS px and 1× scale. The login form fit the viewport.
A 640 CSS px table inside a 320 CSS px scrolling container also passed.
Adding a 510 CSS px block to the document made the assertion report
`Page overflows horizontally by 120 CSS px at a 390 CSS px viewport`.
Removing the block restored the passing result. This browser check used no
screenshot comparison.

The same opt-in assertion passed the authenticated profile and its open edit
form at 320, 390, and 768 CSS px. A 640 CSS px table inside a locally scrolling
container passed at all three widths. Adding a block 120 CSS px wider than each
viewport failed with the expected width and overflow in the message. Removal
restored the passing result at each width. The test ran with the same Chromium
and OpenCV versions as the released-package Save pilot.

Call the assertion after the screen is ready in a Playwright test:

```python
from playwright.sync_api import Page


def assert_no_horizontal_overflow(page: Page) -> None:
    viewport, content = page.evaluate("""() => [
        document.documentElement.clientWidth, document.scrollingElement.scrollWidth
    ]""")
    assert content <= viewport, (
        f"Page overflows horizontally by {content - viewport} CSS px "
        f"at a {viewport} CSS px viewport"
    )
```
