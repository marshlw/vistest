# Changelog

What changed for someone who uses VisTest, release by release, and what to
change in your tests. Every decision, measurement and test behind it is in the
development journal, [docs/dev/journal.md](https://github.com/marshlw/vistest/blob/main/docs/dev/journal.md).

## Unreleased

## 0.2.0a8

- **Require functional checks for baseline updates.** Set
  `vistest_update_checks` in pytest configuration to link a PNG to tests
  that must pass in the same session. Selected updates wait for all local
  workers. Blocked writes identify unmet checks in pytest and CI JSON.
  Bulk updates leave protected snapshots untouched.

- **Pillow is no longer installed at runtime.** The driver uses the same
  PNG codec as the library. Animated GIFs use OpenCV when supported, with
  an optional Pillow fallback for older builds. Projects importing Pillow
  directly should declare it in their own dependencies.

- **Trace accepted baselines in CI JSON.** Match the captured PNG's SHA-256
  in a failed run to the before and after hashes recorded on acceptance,
  then verify the committed baseline in the next run. Blocked writes carry
  no confirmed update.

## 0.2.0a7

- **Keep edge observations for fractional locator crops.** Live CSS-scale
  captures use the same whole-pixel document rectangle as Playwright, so
  a clipped control in a fractional-size form can still be distinguished
  from scrollbar noise when both snapshots carry observations.

## 0.2.0a6

- **Detect buttons clipped at the screenshot edge.** Live CSS-scale viewport
  and locator checks use observations from both captures to tell a button
  appearing or disappearing from scrollbar noise. VisTest records those
  observations when accepting a baseline and refreshes them on retry.
  Older baselines still compare using pixels. Use the same VisTest release
  to accept and compare baselines carrying the new passport field.

- **Show the suppression rule in CI diagnostics.** CI JSON reports and
  `vistest diagnose` include counts by built-in rule such as `scrollbar`,
  including when the visual check passed.

## 0.2.0a5

- **Diagnose unstable visual checks.** Run `vistest diagnose` on several CI
  JSON reports to find mixed verdicts for the same snapshot, platform and
  baseline. CI reports now also record suppression reasons and available
  renderer fingerprints.

- **Accept one baseline at a time.** Combine `--vistest-update` with
  `--vistest-update-snapshot=PNG` to select a path relative to the baseline
  root. VisTest checks for conflicting test owners before writing the baseline.

- **Require specific snapshot comparisons in CI.** Pass
  `--vistest-require-snapshots PATH` with a JSON list of snapshot names and
  platforms. A required pair without a comparison fails the job. Reports
  show observed alternative platforms and renderer canary changes.

- **JSON results for CI.** `pytest --vistest-json-report PATH` writes a
  versioned summary with the pytest exit code, run status, and snapshot
  statuses by key and platform. A run can report an empty or incomplete result
  alongside test failures. Local xdist workers contribute to one artifact.

- **Require visual checks in a dedicated pytest job.** Add
  `--vistest-require-checks` to fail a run whose VisTest report contains no
  checks. Works with serial pytest and xdist.

- **No accumulated instability mask.** `FileBaselineStore` no longer writes
  or reads `stability.png`; `BaselineRecord.stability_mask` is accepted and
  ignored. `capture.stability_sticky` in vistest.yaml loads with one warning
  and does nothing. An old `stability.png` is left in place and not applied.

- **Order report rows when checks share a timestamp.** A later check for
  the same snapshot now wins when the clock gives both checks the same time.

## 0.2.0a3

A description of a change names a color the pictures really have, and the
README this page shows starts with a six-line test and a real failure, with
the one comparison run the project has recorded and what it does not say.
No change to the comparison itself: the same pairs give the same verdicts as
in 0.2.0a2.

### Fixed

- **A description names a color the picture has.** The ink color in
  `recolored: …`, `edges redrawn …` and `shape changed: …; color …` was read
  channel by channel over the region's neighbourhood; with two inks there
  (a blue focus ring over a grey border, a link beside other text) the
  channels came from different pixels and the color said was in neither
  picture: `#d1d5db → #3b82db` for a ring drawn in `#3b82f6`. When that
  reading is no pixel's color, the same reading over the changed pixels is
  said if a pixel has it: `#d1d5db → #3b82f6`. Only the words change; no
  verdict, region or severity does.

## 0.2.0a2

What the first check of 0.2.0a1 on a real application showed, fixed; and
what the engine set aside is now visible on the diff picture. No change to
the comparison itself: the same pairs give the same verdicts as in 0.2.0a1.

### Added

- **What was set aside is on the diff picture.** The differences the engine
  did not count — explained as rendering noise (`suppressed`) or below a
  threshold you set (`below_threshold`) — are drawn on `.vistest/diff/…png`
  and in `vistest compare` pictures as thin grey dashed frames without
  captions, under the colored boxes of what failed; at most 40, the largest.
  One grey legend says what they are: `set aside: 35 subpixel shift; 2 too
  small`, at most three reasons and `+N other`, and `(40 of 45 drawn)` when
  not all are drawn. It is a dark grey strip under the screenshot, not laid
  over it — on an element screenshot a corner legend covered half a button —
  so the diff picture is taller by the strip, and on a narrow picture the
  legend wraps between reasons onto more lines. Without anything set aside
  there is no strip and the picture is the screenshot's size. The failure
  message says where to look: `also: … (dashed grey on the diff picture)`,
  when the picture was written.

### Fixed

- **A blank page is no longer accepted as the baseline in silence.** A
  picture of a page or element that is one color (every pixel within 2
  levels of one color, at most 16 pixels apart) is not written by
  `--vistest-update`: the check fails with `UniformBaseline`, which says the
  color and its share of the picture, and the baseline stays as it was. A
  picture that is one color on purpose: `expect_screenshot(...,
  allow_uniform_baseline=True)`. Pictures handed in (bytes, files, arrays)
  are written as before.
- **A page that shows nothing but its background is waited for.** An
  application whose script has not run yet (an empty `<div id="root">`)
  passed every readiness step and was photographed blank. The check now
  waits, within `capture.ready_timeout_ms`, for something to be drawn in the
  window; when nothing comes, the picture is taken, and the failure or the
  missing-baseline message says `the page showed nothing but its background
  when the picture was taken`.
- **The hint about the focus or the pointer is given only for a change at
  that element.** A background that changed on the whole picture used to
  name the button in focus and advise `blur_focus=True`; the hint now needs
  a failing region at most 4 times the element's area (with its 16 px
  margin) and not the whole picture.

## 0.2.0a1

The first release on PyPI (`pip install "vistest[browser]"`), an alpha: the
public surface may still change between releases, and every change is
listed here with what to change in your tests.

### License

- **VisTest is licensed under Apache-2.0** from this release on (was
  AGPL-3.0-or-later). You can use, change and ship it in open or closed code;
  keep LICENSE and NOTICE with what you distribute. The versions already
  published (0.2.0.dev1–0.2.0.dev3 on TestPyPI) stay under AGPL-3.0-or-later,
  as they were published.

### Security

- **Pillow 13 is allowed** (`pillow>=10.0,<14`, was `<13`): Pillow 13.0.0
  fixes the CVEs reported against 12.3.0. Pillow 13 needs Python 3.11 or
  newer, and so does VisTest now (see Breaking).

### Breaking

- **Python 3.11 or newer is required** (`requires-python = ">=3.11"`; 3.10
  is no longer supported). The reason is Pillow 13 and its security fixes: Pillow 13 does not install on
  3.10, and there pip would have stayed on Pillow 12.x with the CVEs above.
  On 3.10 pip now refuses the package with a message about `requires-python`
  instead of installing it.

- **The server is a separate product, `vistest-server`**, under a commercial
  license, outside this repository. `vistest` is the library: the engine,
  `expect_screenshot`, the pytest plugin and the library's commands. Its
  extras are `browser`, `report` and `dev`; `server`, `full`, `ai` and `ldap`
  are gone from it.
  - the library, as before: `pip install "vistest[browser]"`;
  - from a checkout: `pip install -e ".[browser,report,dev]"`.

  Without the server, `vistest --help` says so in one line, and a server
  command exits with code 2 and the same line.

## 0.2.0.dev3

The library is ready to be shown to someone who has never seen it: its
public surface, its messages and its documentation were reviewed before the
first release on PyPI.

### New

- **The README starts with the library**: install in two lines, one test, the
  first run, CI, the settings, the layout, `vistest check`. The server is
  below, under its own heading. A new English guide,
  [docs/GUIDE.md](https://github.com/marshlw/vistest/blob/main/docs/GUIDE.md),
  has every parameter, flag, key and command; `examples/vistest.yaml` lists
  every key the library reads; `.gitlab-ci.example.yml` is for a project on
  the library.
- **A hung page fails the check in seconds** with `CaptureError` and the
  reason, instead of hanging the run. `timeout_ms=` in the call is the time the
  whole check may spend on the page; a page that stopped answering takes up to
  1.5 s more, to say why.
- **`vistest check NAME ACTUAL` works without a server**: `expect_screenshot`
  on a file, from any language. Exit 0 matches, 1 differs, 2 no baseline yet;
  `--update` accepts; `--json` prints one object (`verdict`, `message`,
  `baseline`, `actual`, `diff`).
- **A failure message you can read**: one thing per line (`reason:`,
  `capture:`, `second look:`, `hint:`), no line longer than 120 characters but
  a path; each change in the same words as the report and `vistest bench` —
  «recolored: #1f2937 → #4d5666, color difference 14.8», «block moved by +1 px
  along y», «edges redrawn within 1 px, same color: the outline changed
  slightly»; the color difference explained once, with its scale; how to
  accept said for where the check runs (pytest, `vistest check`, a script).
- **One order for every setting**: the call or the command line, then the
  environment, then vistest.yaml (`pyproject.toml` for the flags), then the
  default. A key of vistest.yaml the library does not read is named in one
  warning per run.
- **With `vistest[browser]` alone** pytest shows two fixtures and five flags;
  the server's appear with `vistest[server]`. `vistest --help` lists the
  library's commands apart from the server's, and a server command without
  the server says what to install.
- **A console that cannot print `→` and `ΔE`** (a Windows runner's pipe) gets
  `->` and `dE` instead of a crash or `?`.

### Breaking

Before → after. Nothing keeps the old spelling working with a warning: there
was no public release that promised it.

- `from vistest import VisTestConfig` → `from vistest.config import VisTestConfig`;
  likewise `VisualTester`, `VisualMismatch` → `vistest.runner`; `CheckService` →
  `vistest.service`; `visual_check`, `visual_session`, `VisualSession`,
  `VisualTestCase` → `vistest.integrations`; `FileStore`, `SnapshotKey`,
  `SnapshotMeta`, `SnapshotStore` → `vistest.storage`; `ChangeKind`,
  `DiffRegion` → `vistest.models`. The top of the package exports the library
  only: `expect_screenshot`, `BaselineMissing`, `ScreenshotMismatch`,
  `VisualCheckError`, `CaptureError`, `VisTestWarning`, `CompareResult`,
  `Verdict`, `compare`.
- `expect_screenshot(..., threshold=40)` → `fail_severity=40`;
  `threshold={"fail_severity": 40, "max_changed_area_pct": 0.5}` →
  `fail_severity=40, max_changed_area_pct=0.5`.
- `stable_timeout_ms=`, `ready_timeout_ms=` in the call → the same keys under
  `capture:` in vistest.yaml, or `timeout_ms=` for one check.
- `reset_hover_focus=True` → `keep_pointer=False, blur_focus=True`;
  `reset_hover_focus=False` → `keep_pointer=True`.
- `restore_scroll=False` → `capture.match_baseline_scroll: false`;
  `capture.restore_scroll` in vistest.yaml is refused with its new name.
- Engine v1 and the presets are gone from the library: `engine: v1`,
  `preset: strict` (also under `diff:`) and `VISTEST_ENGINE` are refused in one
  line — remove them; choosing an engine in the call, `--vistest-preset`,
  `vistest compare --engine/--preset` and `vistest check --preset` no longer
  exist. There is one engine, v2.
- `visual`, `visual_soft`, `vistest_run_id`, `--vistest-api`,
  `--vistest-perceptual`, `--vistest-fail-on` → `pip install "vistest[server]"`;
  the server's examples moved to `docs/server/examples/`.
- `vistest check NAME IMAGE` against the server's layout → `--api URL`, or a
  server configured with `VISTEST_API_URL` / `service.api_url`. Without one it
  writes into `tests/__vistest__/`, and the first run exits 2.
- `VISTEST_BASELINES`, `VISTEST_PLATFORM`, `VISTEST_REPORT` are read under the
  pytest plugin too, between the flag and `pyproject.toml`.
  `VISTEST_UPDATE_BASELINES` still writes baselines only without the plugin.
- The words of a change in the report and in `POST /api/check`'s regions: the
  kinds `block`, `ink colour`, `ink shape` → `moved`, `color`, `shape`; the text
  «ink colour: A → B, ΔE00 N» → «recolored: A → B, color difference N»; the
  exact counts behind a sentence are in a new `detail`. `vistest compare`
  prints the failure message's words; its `--json` is unchanged.
- The Russian guide is the server's: `docs/GUIDE.md` → `docs/server/GUIDE.ru.md`;
  `docs/GUIDE.md` is the library's English guide.

## 0.2.0.dev2

Capture, after the first trial on a real application.

- The readiness wait holds until nothing of the page has been in flight for the
  whole quiet window, counted from the end of its last request.
- **The pointer is moved off the page before the picture by default**; the
  focus is left alone. This changes the pixels of baselines taken with the
  pointer over something: the capture's version is 3, and a check against an
  older baseline says «the baseline was taken the old way» when it fails —
  look, and accept it again.
- A picture of the window is taken at the scroll its baseline had, and the
  window is put back after.
- The device scale factor is kept in the passport; a check at another one
  says so.
- Baselines live in `tests/__vistest__/`, or `__vistest__/` when the project
  has no `tests/` folder.

## 0.2.0.dev1

- **Engine v2 is the engine**: whatever no rule explains fails, and each change
  is said in words.
- `vistest[browser]` brings `pytest-playwright`, which gives tests the `page`
  fixture.
- The first package on TestPyPI, checked by installing it on Linux, Windows
  and macOS.
