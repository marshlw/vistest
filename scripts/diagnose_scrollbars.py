# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""Replay edge changes in Chromium and exit 1 if a verdict differs from the expected one."""

from __future__ import annotations

import cv2
import numpy as np
from playwright.sync_api import Page, sync_playwright

from vistest import compare
from vistest.core import pngio
from vistest.models import Verdict


def check(name: str, frames: tuple[bytes, bytes], expected: Verdict) -> bool:
    baseline, actual = (pngio.decode(frame, source=name) for frame in frames)
    if np.array_equal(baseline, actual):
        raise RuntimeError(f"{name}: Chromium did not render the intended change")
    result = compare(baseline, actual, engine="v2")
    rules = sorted({r.suppressed_by.partition(":")[0]
                    for r in result.suppressed if r.suppressed_by})
    detail = f" (suppressed by {', '.join(rules)})" if rules else ""
    print(f"{name}: {result.verdict.value}, expected {expected.value}{detail}")
    return result.verdict is expected


def profile_control(page: Page, *, clipped: bool) -> tuple[bytes, bytes]:
    form_height = 190 if clipped else 240
    page.set_content(f"""
    <style>
      body {{ margin: 0; background: #fafafa }}
      form {{ position: relative; height: {form_height}px }}
      button {{
          position: absolute; top: 182px; inset-inline: 16px;
          height: 36px; border: 0; border-radius: 4px;
          background: #21704a; color: white
      }}
      nav {{
          position: fixed; top: {form_height}px; inset-inline: 0;
          height: 50px; background: white
      }}
    </style>
    <form><label>Profile name <input value="QA"></label><button>Save</button></form>
    <nav>Home</nav>
    """)
    form = page.locator("form")
    button = page.get_by_role("button", name="Save")
    if not clipped:
        button.click(trial=True)
    before = form.screenshot()
    button.evaluate('(element) => element.style.visibility = "hidden"')
    return before, form.screenshot()


def scrollbar(page: Page, axis: str, thumb: str, *, inset: bool) -> tuple[bytes, bytes]:
    # Keep the thumb short enough to expose track on both viewport sizes.
    width, height = (1250, 150) if axis == "bottom" else (150, 1250)
    margins = "0 8px" if axis == "bottom" else "8px 0"
    track_style = f"margin: {margins}" if inset else ""
    page.set_content(f"""
    <style>
      body {{ margin: 0; background: #fafafa }}
      main {{ width: {width}px; height: {height}px }}
      ::-webkit-scrollbar {{ width: 12px; height: 12px }}
      ::-webkit-scrollbar-track {{ background: #ecf0f5; {track_style} }}
      ::-webkit-scrollbar-thumb {{ background: {thumb} }}
    </style>
    <main>Static content</main>
    """)
    before = page.screenshot()
    page.add_style_tag(content="html { overflow: hidden }")
    return before, page.screenshot()


def report_identical_pixels(page: Page) -> None:
    track, clean = scrollbar(page, "bottom", "transparent", inset=True)
    control_gutter = page.evaluate("innerHeight - document.documentElement.clientHeight")
    page.evaluate("""() => {
        const button = document.createElement('button');
        button.setAttribute('aria-label', 'Save');
        button.style = 'position:fixed;bottom:0;inset-inline:8px;height:12px;' +
                       'border:0;border-radius:0;padding:0;background:#ecf0f5';
        document.body.append(button);
    }""")
    control = page.screenshot()
    page.get_by_role("button", name="Save").evaluate("(button) => button.remove()")
    removed = page.screenshot()
    same_before = np.array_equal(pngio.decode(track), pngio.decode(control))
    same_after = np.array_equal(pngio.decode(clean), pngio.decode(removed))
    print(f"Inset scrollbar and edge control: identical pixels before={same_before}, "
          f"after={same_after}")
    track_gutter = page.evaluate("""() => {
        document.documentElement.style.overflow = 'auto';
        return innerHeight - document.documentElement.clientHeight;
    }""")
    print(f"Horizontal viewport gutter: {track_gutter} CSS px for the track, "
          f"{control_gutter} CSS px for the control")


def main() -> int:
    with sync_playwright() as playwright:
        with playwright.chromium.launch(ignore_default_args=["--hide-scrollbars"]) as browser:
            print(f"Chromium {browser.version}, OpenCV {cv2.__version__}")
            page = browser.new_page(
                viewport={"width": 390, "height": 260}, device_scale_factor=1,
            )
            before, after = profile_control(page, clipped=True)
            correct = [
                check("Clipped Save removed", (before, after), Verdict.FAIL),
                check("Clipped Save added", (after, before), Verdict.FAIL),
                check("Unobstructed Save removed", profile_control(page, clipped=False),
                      Verdict.FAIL),
            ]
            for axis in ("bottom", "right"):
                for thumb, color in (("visible", "#bbc2ce"), ("transparent", "transparent")):
                    for inset in (False, True):
                        track = "inset" if inset else "full length"
                        frames = scrollbar(page, axis, color, inset=inset)
                        correct.append(check(f"{axis}, {track}, {thumb} thumb",
                                             frames, Verdict.PASS))
            report_identical_pixels(page)
    print(f"{sum(correct)}/{len(correct)} verdicts matched expectations")
    return int(not all(correct))


if __name__ == "__main__":
    raise SystemExit(main())
