# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""Orchestrator of comparison. All stages of the cascade are assembled here."""

from __future__ import annotations

import time

import numpy as np

from ..models import ChangeKind, CompareResult, DiffRegion, Verdict
from . import align as _align
from . import antialias as _aa
from . import classify as _cls
from . import color as _color
from . import engines as _engines
from . import explain as _explain
from . import recolour as _recolour
from . import segment as _seg
from . import structure as _struct
from . import warp as _warp
from .settings import DiffConfig


class ImageTooLarge(ValueError):
    """A frame larger than we agree to unfold in memory."""


def _check_size(image: np.ndarray, what: str, limit: int) -> None:
    """The memory guard, before the first allocation of the cascade.

    The limit arrives as an argument — `DiffConfig.max_pixels`, like every
    other engine parameter. It used to be a module-level constant read from
    the environment at import time, which made it the one piece of global
    state left in the core and meant a test could only change it by patching
    the module. Reasoning about the number itself lives with the field.
    """
    h, w = image.shape[:2]
    if limit and h * w > limit:
        raise ImageTooLarge(
            f"{what} is {w}×{h} = {h * w // 1_000_000} Mpx, and the engine "
            f"limit is {limit // 1_000_000} Mpx. Comparing it would need "
            "gigabytes of memory. Capture a smaller area, or raise "
            "VISTEST_ENGINE_MAX_PIXELS deliberately.")


def compare(
    expected_rgb: np.ndarray,
    actual_rgb: np.ndarray,
    *,
    cfg: DiffConfig | None = None,
    name: str = "snapshot",
    ignore_mask: np.ndarray | None = None,
    ai_hooks=None,
    engine: str | None = None,
    v2=None,
    renderer=None,
    _edge_evidence=None,
) -> CompareResult:
    """Compare two RGB images (uint8, H×W×3).

    ignore_mask: bool mask "don't look here" (user masks, stability mask,
                 persistent ignore regions from history).
    ai_hooks:    object with optional methods
                 `refine(regions, exp, act)` and
                 `attribute(regions)`. See vistest.ai.pipeline.AIPipeline.
    engine:      `None` — the one `cfg.engine` names, "v2" unless somebody
                 chose otherwise (`core/engines.py`); "v2" — the path that
                 catches every discernible difference first and takes out
                 only what a named rule explains (`core/v2/`); "v1" — this
                 cascade, deprecated for one release. A v1 result says so
                 in its notes; a v2 result under a preset other than
                 balanced says that the preset does not act on it.
    v2:          `core.v2.V2Config` for engine="v2"; ignored by v1.
    renderer:    `None`, or the renderer's fingerprints as a pair — the
                 canary drawn where the baseline was taken and the one drawn
                 for this screenshot (`core/renderer.py`). v2 explains text
                 re-rasterisation only when the two differ; v1 ignores it.
    """
    cfg = cfg or DiffConfig()
    engine = cfg.engine if engine is None else _engines.check(engine)
    if engine == _engines.V2:
        from .v2 import compare as _compare_v2

        res = _compare_v2(expected_rgb, actual_rgb, cfg=cfg, v2=v2, name=name,
                          ignore_mask=ignore_mask, ai_hooks=ai_hooks,
                          renderer=renderer, _edge_evidence=_edge_evidence)
        if cfg.preset != "balanced":
            res.notes.append(_engines.preset_note(cfg.preset))
        return res
    res = _cascade(expected_rgb, actual_rgb, cfg=cfg, name=name,
                   ignore_mask=ignore_mask, ai_hooks=ai_hooks)
    res.notes.append(_engines.V1_DEPRECATED)
    return res


def _cascade(expected_rgb: np.ndarray, actual_rgb: np.ndarray, *, cfg: DiffConfig,
             name: str, ignore_mask: np.ndarray | None, ai_hooks) -> CompareResult:
    """Engine v1: the cascade. Reached through `compare(..., engine="v1")`."""
    t0 = time.perf_counter()

    # Before the first allocation: further down the cascade a refusal is late.
    _check_size(expected_rgb, "the baseline", cfg.max_pixels)
    _check_size(actual_rgb, "the screenshot", cfg.max_pixels)

    res = CompareResult(name=name, verdict=Verdict.PASS)
    res.size_expected = (int(expected_rgb.shape[1]), int(expected_rgb.shape[0]))
    res.size_actual = (int(actual_rgb.shape[1]), int(actual_rgb.shape[0]))

    # ---------- Identical: nothing to find ----------
    #  The most common pair in a green run, and the one the cascade has least
    #  to say about: no pixel differs, so every stage would conclude nothing,
    #  at the full price of alignment, two colour conversions, CIEDE2000 and
    #  SSIM over the whole frame. The answer is known before any of that.
    if _same_pixels(expected_rgb, actual_rgb):
        return _identical(res, expected_rgb, actual_rgb, t0)

    # ---------- 0. Sizes ----------
    exp, act, padded = _align.reconcile_sizes(expected_rgb, actual_rgb)
    if padded:
        res.size_changed = True
        res.notes.append(
            f"Size changed: {res.size_expected} → {res.size_actual}. "
            "The images were padded to a common size (not cropped), "
            "the difference goes into the diff."
        )
    if ignore_mask is not None and ignore_mask.shape != exp.shape[:2]:
        ignore_mask = _fit_mask(ignore_mask, exp.shape[:2])

    h, w = exp.shape[:2]
    res.total_pixels = h * w

    # ---------- 1. Perceptual lightness ----------
    lab_exp = _color.srgb_to_lab(exp)
    gray_exp = _warp.to_uint8(lab_exp[:, :, 0] * 2.55)
    gray_act_raw = _color.luminance(act)

    # ---------- 2. Global alignment ----------
    act_aligned, al = _align.align_images(
        exp, act, gray_exp, gray_act_raw,
        enabled=cfg.align_enabled,
        max_shift_px=cfg.max_align_shift_px,
    )
    res.align_dx, res.align_dy, res.aligned = al.dx, al.dy, al.applied
    if al.reason:
        res.notes.append(f"Alignment: {al.reason}")

    lab_act = _color.srgb_to_lab(act_aligned)
    gray_act = _warp.to_uint8(lab_act[:, :, 0] * 2.55)

    # ---------- 3. Perceptual and structural maps ----------
    #  ΔE00 only where the RGB differs; exactly 0 elsewhere, which is what
    #  the full formula gives a colour against itself. Same map, bit for bit,
    #  at the cost of the pixels that changed rather than all of them.
    de_map = _color.delta_e_ciede2000_where(
        lab_exp, lab_act, _differs(exp, act_aligned))
    smap, ssim_global = _struct.ssim_map(gray_exp, gray_act)
    res.ssim_global = ssim_global

    color_hit = de_map > cfg.delta_e_threshold
    struct_hit = smap < cfg.ssim_threshold

    # ---------- 4. Candidates: CONSENSUS, not OR ----------
    if cfg.require_consensus:
        # Exception: very strong color difference on a flat fill doesn't change
        # structure (SSIM stays high), so we skip it past consensus — otherwise
        # a background color change would go unnoticed.
        strong_color = de_map > (cfg.delta_e_threshold * 4.0)
        candidate = (color_hit & struct_hit) | strong_color
        # Second exception, for a moderate difference that is uniform over a
        # large area: SSIM is blind to a flat recolour by construction, not by
        # chance. Next to strong colour, not instead of it — see core/recolour.py.
        if cfg.flat_recolour:
            flat, n_flat = _recolour.large_flat_recolour(
                de_map, color_hit,
                min_area_pct=cfg.flat_recolour_min_area_pct,
                max_cv=cfg.flat_recolour_max_cv)
            if n_flat:
                candidate |= flat
                res.notes.append(
                    f"Large flat recolour: {n_flat} area(s) of uniform ΔE00 "
                    f"(σ/μ ≤ {cfg.flat_recolour_max_cv:g}, ≥ "
                    f"{cfg.flat_recolour_min_area_pct:g}% of the frame) taken "
                    "past consensus — SSIM does not see a uniform shift of colour.")
    else:
        candidate = color_hit | struct_hit

    # ---------- 5. Known noise suppression ----------
    #  The per-pixel anti-aliasing test thins groups of changed pixels; it
    #  erases a group whole only when a re-drawing of the baseline explains
    #  it, and that group is reported as suppressed with the re-drawing and
    #  its residual. See explain.explain_antialias and core/refit.py.
    suppress = np.zeros((h, w), dtype=bool)
    aa_explained: list[DiffRegion] = []
    if cfg.antialias_filter:
        aa = _aa.antialias_mask(gray_exp, gray_act, tolerance=cfg.aa_tolerance)
        if cfg.explain_noise:
            aa, aa_explained = _explain.explain_antialias(
                candidate, aa, gray_exp, gray_act, notes=res.notes)
        suppress |= aa
    if ignore_mask is not None:
        suppress |= ignore_mask

    mask = candidate & ~suppress

    de_masked = de_map[mask]
    res.changed_pixels = int(mask.sum())
    res.de_mean = float(de_masked.mean()) if de_masked.size else 0.0
    res.de_p95 = float(np.percentile(de_masked, 95)) if de_masked.size else 0.0
    res.changed_area_pct = 100.0 * res.changed_pixels / max(res.total_pixels, 1)

    # ---------- 6. Segmentation ----------
    cleaned = _seg.clean_mask(mask, open_px=cfg.morph_open_px, close_px=cfg.morph_close_px)
    _, boxes = _seg.components(
        cleaned,
        min_pixels=cfg.min_region_px,
        min_fill=cfg.min_region_fill,
        max_regions=cfg.max_regions,
    )
    boxes = _seg.merge_close_boxes(boxes, gap=max(cfg.morph_close_px * 2, 10))

    # ---------- 7. Classification ----------
    def _classify(box, prefer_shift=None):
        x, y, bw, bh, px, fill, _lbl = box
        return _cls.classify_region(
            (x, y, bw, bh), px, fill,
            gray_exp=gray_exp, gray_act=gray_act,
            de_map=de_map, mask=cleaned,
            total_pixels=res.total_pixels,
            detect_moved=cfg.detect_moved,
            move_search_px=cfg.move_search_px,
            move_match_threshold=cfg.move_match_threshold,
            above_fold_px=cfg.above_fold_px,
            above_fold_weight=cfg.above_fold_weight,
            moved_scale=cfg.moved_severity_scale,
            prefer_shift=prefer_shift,
        )

    regions: list[DiffRegion] = [_classify(b) for b in boxes]

    # 7b. Regions whose content matched equally well in several places get a
    # second look with the shift the unambiguous ones agree on. If there is no
    # such shift, they stay what the first pass made of them — appeared,
    # disappeared, content — and nobody is told a vector that was a guess.
    # Regions too small to search a window with get the same second look:
    # their content either sits exactly at that shift, or they stay as they are.
    ambiguous = [i for i, r in enumerate(regions)
                 if r.move_alternatives > 1 and r.kind is not ChangeKind.MOVED]
    unsearched = [i for i, r in enumerate(regions)
                  if r.kind is not ChangeKind.MOVED
                  and min(r.w, r.h) < _align.MIN_SEARCH_SIDE]
    dominant = (_dominant_shift(regions)
                if cfg.detect_moved and (ambiguous or unsearched) else None)
    if dominant is not None:
        for i in ambiguous + unsearched:
            again = _classify(boxes[i], prefer_shift=dominant)
            if again.kind is ChangeKind.MOVED:
                regions[i] = again
    if ambiguous:
        left = sum(1 for i in ambiguous if regions[i].kind is not ChangeKind.MOVED)
        if left:
            res.notes.append(
                f"{left} region(s) matched equally well in several places "
                "(repeated elements such as checkboxes or list icons); no "
                "shift is named for them — they are reported by what "
                "appeared or disappeared at that spot.")

    # ---------- 7c. Deterministic noise explanations ----------
    # Scroll bars, JPEG re-encoding, subpixel re-rendering. Part of the open
    # engine: it runs with or without the AI layer, and every region it
    # suppresses names the test that explained it. See core/explain.py.
    if cfg.explain_noise and regions:
        regions = _explain.explain_regions(
            regions, expected=exp, actual=act_aligned, raw_mask=mask,
            aligned=bool(res.aligned), size_changed=res.size_changed,
            notes=res.notes)

    regions += aa_explained

    # ---------- 8. AI layer (optional) ----------
    # The layer sees what the open engine could not explain; what it could
    # is already decided and is not handed over to be decided again.
    live = [r for r in regions if not r.suppressed_by]
    if ai_hooks is not None and live:
        try:
            explained = [r for r in regions if r.suppressed_by]
            regions = ai_hooks.refine(live, exp, act_aligned, res) + explained
        except Exception as e:  # AI should never fail the test
            res.notes.append(f"AI layer skipped: {type(e).__name__}: {e}")

    # ---------- 9. Separation and verdict ----------
    #  Every suppressed region says why. A region set aside for its class used
    #  to carry no reason at all, and whoever counted suppressions had to know
    #  the config to tell it from a region nobody looked at.
    ignore_kinds = {ChangeKind(k) for k in cfg.ignore_kinds}
    for r in regions:
        if r.kind in ignore_kinds and not r.suppressed_by:
            r.suppressed_by = f"ignored-kind: {r.kind.value} (diff.ignore_kinds)"
        if r.suppressed_by:
            res.suppressed.append(r)
        else:
            res.regions.append(r)

    res.max_severity = max((r.severity for r in res.regions), default=0.0)
    _account(res, mask)
    res.verdict = _verdict(res, cfg)
    res.duration_ms = int((time.perf_counter() - t0) * 1000)

    # Keep maps for artifact rendering (not serialized to JSON).
    #  Into `maps`, which is typed for arrays, and not into `artifacts`, which
    #  is typed for paths and is serialised into every report.
    res.maps["de_map"] = de_map
    res.maps["mask"] = cleaned
    res.maps["aligned_actual"] = act_aligned
    res.maps["expected"] = exp
    return res


def _differs(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Where the RGB differs, as a bool map.

    Three channel comparisons OR-ed together rather than
    `np.any(a != b, axis=2)`: the same map, but a reduction over an axis of
    length three is the slow way to write it — 15 ms against 2 on a 900×1200
    frame, which on a noisy pair is more than the selective ΔE00 saves.
    """
    d = a != b
    return d[..., 0] | d[..., 1] | d[..., 2]


def _same_pixels(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and np.array_equal(a, b)


def _identical(res: CompareResult, expected: np.ndarray, actual: np.ndarray,
               t0: float) -> CompareResult:
    """The result of a pixel-identical pair, as the full cascade would give it.

    PASS, no regions, nothing suppressed, and the metrics of a perfect match:
    SSIM 1, ΔE 0, no changed pixels, no shift. The maps are there too — a
    zero ΔE map and an empty mask — so that a renderer drawing a heatmap for
    a passing pair gets what it always got. The one visible difference is the
    note, which says why nothing else was computed.
    """
    h, w = expected.shape[:2]
    res.total_pixels = h * w
    res.ssim_global = 1.0
    res.align_dx, res.align_dy, res.aligned = 0.0, 0.0, False
    res.notes.append("Identical to the baseline, pixel for pixel.")
    res.verdict = Verdict.PASS
    res.duration_ms = int((time.perf_counter() - t0) * 1000)
    res.maps["de_map"] = np.zeros((h, w), dtype=np.float32)
    res.maps["mask"] = np.zeros((h, w), dtype=bool)
    res.maps["aligned_actual"] = actual
    res.maps["expected"] = expected
    return res


def _verdict(res: CompareResult, cfg: DiffConfig) -> Verdict:
    reasons = []
    if cfg.fail_on_size_change and res.size_changed:
        dw = abs(res.size_actual[0] - res.size_expected[0])
        dh = abs(res.size_actual[1] - res.size_expected[1])
        if max(dw, dh) > cfg.size_tolerance_px:
            reasons.append(f"size changed by {dw}×{dh}px")

    if res.max_severity >= cfg.fail_severity:
        reasons.append(f"severity {res.max_severity:.1f} ≥ {cfg.fail_severity}")

    if res.changed_area_pct >= cfg.max_changed_area_pct:
        # Area is counted before segmentation: it includes pixels that are
        # later discarded as too small. If no region passes filtering —
        # the engine recognized everything as insignificant, and failing by the
        # sum of discarded pixels means disagreeing with its own decision.
        diffuse = not res.regions
        huge = res.changed_area_pct >= cfg.area_hard_fail_pct

        if diffuse and cfg.area_requires_region and not huge and res.suppressed:
            #  "Nothing passed filtering" would be untrue here: regions were
            #  found and set aside, and the reader has to be sent to them.
            res.notes.append(
                f"Changed {res.changed_area_pct:.3f}% ≥ "
                f"{cfg.max_changed_area_pct}%, but every region found "
                f"({len(res.suppressed)}) was suppressed — see the suppressed "
                "regions for why. No failure. "
                "Turn off with: area_requires_region=false"
            )
        elif diffuse and cfg.area_requires_region and not huge:
            res.notes.append(
                f"Changed {res.changed_area_pct:.3f}% ≥ "
                f"{cfg.max_changed_area_pct}%, but not a single region passed "
                "filtering — the divergence is smeared out and insignificant, "
                "no failure. This is what a subpixel difference between "
                "snapshots from different capture pipelines looks like. "
                "Turn off with: area_requires_region=false"
            )
        else:
            reasons.append(
                f"changed {res.changed_area_pct:.3f}% ≥ "
                f"{cfg.max_changed_area_pct}%"
                + ("  (no significant regions, but the area is large)"
                   if diffuse and huge else "")
            )

    if reasons:
        res.notes.append("Reason for the failure: " + "; ".join(reasons))
        return Verdict.FAIL
    return Verdict.PASS


def _dominant_shift(regions: list[DiffRegion]) -> tuple[int, int] | None:
    """The shift most unambiguous MOVED regions agree on, if any."""
    votes: dict[tuple[int, int], int] = {}
    for r in regions:
        if r.kind is ChangeKind.MOVED and r.move_alternatives <= 1:
            key = (r.moved_dx, r.moved_dy)
            votes[key] = votes.get(key, 0) + 1
    if not votes:
        return None
    best, count = max(votes.items(), key=lambda kv: kv[1])
    # A tie between two different shifts is no tie-breaker at all.
    if sum(1 for c in votes.values() if c == count) > 1:
        return None
    return best


def _account(res: CompareResult, mask: np.ndarray) -> None:
    """Split `changed_pixels` into where those pixels ended up.

    `changed_pixels` / `changed_area_pct` count the change mask **before**
    segmentation. The morphology that follows removes isolated specks, the
    size and density filters remove more, and closing grows boxes past the
    pixels that made them. So the headline area and the list
    of regions can describe very different amounts of the frame, and a reader
    who adds up the boxes cannot reach the percentage. These three numbers
    are the bridge:

      region_pixels      changed pixels inside a reported region;
      suppressed_pixels  changed pixels inside a suppressed region only;
      unassigned_pixels  changed pixels in no region at all.

    They always sum to `changed_pixels`. Boxes, not the cleaned mask, decide
    membership: a region is reported as a box, and a pixel inside the box is
    what a person looking at the picture counts as "in that region".
    """
    h, w = mask.shape[:2]

    def cover(regions) -> np.ndarray:
        out = np.zeros((h, w), dtype=bool)
        for r in regions:
            out[max(0, r.y):r.y + r.h, max(0, r.x):r.x + r.w] = True
        return out

    shown = cover(res.regions)
    hidden = cover(res.suppressed) & ~shown
    res.region_pixels = int((mask & shown).sum())
    res.suppressed_pixels = int((mask & hidden).sum())
    res.unassigned_pixels = int(res.changed_pixels - res.region_pixels
                                - res.suppressed_pixels)
    total = max(res.total_pixels, 1)
    res.region_area_pct = 100.0 * res.region_pixels / total


def _fit_mask(mask: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Fit the mask to image shape (crop/pad with False)."""
    out = np.zeros(shape, dtype=bool)
    hh = min(shape[0], mask.shape[0])
    ww = min(shape[1], mask.shape[1])
    out[:hh, :ww] = mask[:hh, :ww].astype(bool)
    return out


def strip_internal(res: CompareResult) -> CompareResult:
    """Let go of the full-frame maps once the pictures have been drawn.

    Not a serialisation fix any more — `maps` is not serialised, so forgetting
    this call can no longer produce a broken report. What it still buys is
    memory: four arrays the size of the screenshot, held for as long as anybody
    holds the result. In a suite of two hundred snapshots, with the failures
    kept inside exceptions, that is the difference between a run and an
    out-of-memory kill.

    The underscore-prefixed keys are still swept out of `artifacts` for results
    that came from an older version of the engine — through a pickle, a
    long-lived worker, or a caller that built one by hand.
    """
    res.maps.clear()
    for k in list(res.artifacts):
        if k.startswith("_"):
            res.artifacts.pop(k)
    return res
