# VisTest - visual regression testing for Python and Playwright.
# Copyright 2026 Kirill Kulagin
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of VisTest, licensed under the Apache License, Version 2.0.
# You may not use it except in compliance with the License. See LICENSE for
# the terms and NOTICE for attribution and the trademark.

"""What a baseline store is, in two shapes.

`BaselineStore` is the service's: it speaks in decoded images and carries
everything the review screen needs — stability masks, the DOM snapshot taken
at approval, ignore boxes, versions.

`SnapshotStore` is the library's: bytes in, bytes out, and a passport beside
them. It exists because the library mode has a different owner for the same
data. There, baselines are files in somebody else's repository, reviewed in
their pull requests and versioned by their git — so the store must not decode
anything it was not asked about, must not keep a history of its own, and must
not need numpy to answer «is there a baseline for this».

Both live here rather than in two files because the pair is the interesting
part: `SnapshotKey` below is the mapping between them, and the archive that
`vistest baselines export` writes is the format they share.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Protocol, runtime_checkable

import numpy as np

from ..core.settings import ConfigError
from ..core.thresholds import EDITABLE, ThresholdError, validate
from .paths import safe_name, split_project

__all__ = [
    "BaselineRecord", "BaselineStore",
    "SnapshotKey", "SnapshotMeta", "SnapshotStore", "platforms_with",
]


# --------------------------------------------------------------------------- #
#  The service's store: decoded images and everything around them
# --------------------------------------------------------------------------- #
@dataclass
class BaselineRecord:
    """One baseline as the service's store holds it.

    `stability_mask` is kept for compatibility: it is accepted and ignored,
    neither stored nor applied (`FileBaselineStore` loads it as None). A
    check's instability mask is that check's. To be removed in phase 6.
    """

    name: str
    image: np.ndarray
    stability_mask: np.ndarray | None = None
    dom: dict | None = None
    ignore_boxes: list[dict] | None = None
    version: int = 1
    meta: dict | None = None


class BaselineStore(ABC):
    @abstractmethod
    def exists(self, name: str) -> bool: ...

    @abstractmethod
    def load(self, name: str) -> BaselineRecord | None: ...

    @abstractmethod
    def save(self, record: BaselineRecord) -> None: ...

    @abstractmethod
    def list_names(self) -> list[str]: ...

    @abstractmethod
    def add_ignore_box(self, name: str, box: dict) -> None: ...


# --------------------------------------------------------------------------- #
#  The library's store: bytes, and the key that addresses them
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SnapshotKey:
    """Everything that decides which file a check is compared against.

    Three parts, and the middle one is the one people get wrong. `platform` is
    the system, the browser, the scale and the window size together —
    `linux-chromium-1x-1440x900` — because a baseline is only comparable
    against a screenshot taken the same way.
    It is NOT a `NamingProfile`: that word is taken in this package, and it
    means the rules for reading somebody else's file names.

    `project` is a prefix inside the name, not a separate level. It is spelled
    out as a field because `SnapshotKey("login.png", project="shop")` is how a
    library user says it, but it is folded into the name at construction, so
    that spelling and `SnapshotKey("shop/login.png")` are the same key and the
    same file. Without that folding the two would compare unequal and address
    one path, which is the sort of thing that stays hidden until a store is
    asked to deduplicate.
    """

    name: str
    platform: str = ""
    project: str = ""

    def __post_init__(self) -> None:
        name = str(self.name).replace("\\", "/").strip("/")
        project = str(self.project or "").replace("\\", "/").strip("/")
        if project and not name.startswith(f"{project}/"):
            name = f"{project}/{name}"
        if not name.lower().endswith(".png"):
            #  `login` and `login.png` are one snapshot. The suffix is part of
            #  the name everywhere else in VisTest — in the store, in the
            #  history, on the review screen — and a name without it would show
            #  up as a second, empty snapshot next to the real one.
            name = f"{name}.png"
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "project", split_project(name)[0])
        object.__setattr__(self, "platform", str(self.platform or "").strip("/"))

    @property
    def folder(self) -> str:
        """The name as a sanitised path without the suffix: `shop/login`.

        This is the unit the export archive is built from and the directory the
        service's store uses, so it is what makes the two layouts one format.
        """
        return safe_name(self.name)

    @property
    def relpath(self) -> PurePosixPath:
        """Where the baseline file sits under a flat store's root."""
        parts = [p for p in (self.platform, f"{self.folder}.png") if p]
        return PurePosixPath(*parts)

    def as_str(self) -> str:
        """A stable id: used in artifact paths and as the report's row key."""
        return f"{self.platform}/{self.folder}" if self.platform else self.folder

    def __str__(self) -> str:
        return self.as_str()

    @classmethod
    def parse(cls, text: str) -> SnapshotKey:
        """The inverse of `as_str`, with the first segment read as the platform.

        A key built this way has `project` where `as_str` put it and not
        necessarily where the original key had it — but `folder`, `relpath` and
        `as_str` all come back identical, and those are what address the file.
        """
        parts = [p for p in str(text).replace("\\", "/").split("/") if p]
        if len(parts) < 2:
            return cls(name="/".join(parts) or "snapshot")
        return cls(name="/".join(parts[1:]), platform=parts[0])


#  What a passport may say. Anything else in the file is a mistake, and saying
#  so is the point: the file sits in the user's repository and is edited by
#  hand there.
_META_KEYS = (
    "version", "width", "height", "sha256", "updated_at", "tool_version",
    "thresholds", "ignore_boxes", "renderer", "capture",
)

#: What `capture` in a passport may say, and of what type each part is.
_CAPTURE_KEYS = {"version": int, "launch": dict, "place": dict, "window_scroll": dict,
                 "device_scale_factor": (int, float), "edge_controls": list}
_LAUNCH_KEYS = {"headless": (bool, type(None)), "scrollbar_px": int}
_PLACE_KEYS = ("x", "y", "scroll_x", "scroll_y")


@dataclass(frozen=True)
class SnapshotMeta:
    """The passport written next to a baseline. Data, and nothing else.

    Optional by design. A baseline is a PNG file, and a PNG file on its own is
    a complete answer to «what should this look like» — a person may drop one
    into the directory by hand, and that has to work. Everything here is either
    reconstructible from the picture (`width`, `height`, `sha256`) or an
    addition somebody made deliberately (`thresholds`, `ignore_boxes`).

    A missing passport is therefore not an error. A passport that is there and
    says something impossible is, loudly and by name — that is the difference
    between absent data and invalid data, and it is the whole of the rule this
    package follows about configuration.
    """

    version: int = 1
    width: int = 0
    height: int = 0
    sha256: str = ""
    updated_at: str = ""
    tool_version: str = ""
    thresholds: dict[str, float] = field(default_factory=dict)
    ignore_boxes: tuple[dict, ...] = ()
    #  The canary of the renderer that drew the picture (library/fingerprint.py):
    #  {"sha256": ..., "canary_version": ...}. Empty when nobody drew one — a
    #  baseline from before the canary, or one not taken from a page. Written
    #  only when set, so a passport without it reads as it always did.
    renderer: dict = field(default_factory=dict)
    #  How the picture of a live page was taken (library: CAPTURE_VERSION):
    #  {"version": 2, "launch": {"headless": true, "scrollbar_px": 0},
    #  "place": {"x", "y", "scroll_x", "scroll_y"}} — the last one for a
    #  Locator: where its element was in the window, so that a check can put
    #  it back there. Written only when set.
    capture: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "version": int(self.version),
            "width": int(self.width),
            "height": int(self.height),
            "sha256": self.sha256,
            "updated_at": self.updated_at,
            "tool_version": self.tool_version,
            "thresholds": dict(self.thresholds),
            "ignore_boxes": [dict(b) for b in self.ignore_boxes],
            **({"renderer": dict(self.renderer)} if self.renderer else {}),
            **({"capture": _copy(self.capture)} if self.capture else {}),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False,
                          sort_keys=True) + "\n"

    def with_(self, **changes) -> SnapshotMeta:
        return replace(self, **changes)

    # ------------------------------------------------------------------ #
    @classmethod
    def from_dict(cls, raw: dict, *, source: str = "") -> SnapshotMeta:
        where = f"{source}: " if source else ""
        if not isinstance(raw, dict):
            raise ConfigError(
                f"{where}a snapshot passport must be an object, "
                f"got {type(raw).__name__}")

        unknown = sorted(set(raw) - set(_META_KEYS))
        if unknown:
            raise ConfigError(
                f"{where}unknown keys {', '.join(repr(k) for k in unknown)}. "
                f"Known keys: {', '.join(_META_KEYS)}.")

        def number(key: str, cast) -> int | float:
            value = raw.get(key, 0)
            try:
                return cast(value)
            except (TypeError, ValueError):
                raise ConfigError(
                    f"{where}{key}: {value!r} is not a number") from None

        def text(key: str) -> str:
            value = raw.get(key, "")
            if value is None:
                return ""
            if not isinstance(value, str):
                raise ConfigError(f"{where}{key}: {value!r} is not a string")
            return value

        thresholds_raw = raw.get("thresholds") or {}
        if not isinstance(thresholds_raw, dict):
            raise ConfigError(
                f"{where}thresholds must be an object, "
                f"got {type(thresholds_raw).__name__}")
        unknown = sorted(set(thresholds_raw) - set(EDITABLE))
        if unknown:
            raise ConfigError(
                f"{where}thresholds: unknown {', '.join(repr(k) for k in unknown)}. "
                f"Editable: {', '.join(sorted(EDITABLE))}.")
        thresholds = {}
        for name, value in thresholds_raw.items():
            try:
                thresholds[name] = validate(name, value)
            except ThresholdError as e:
                raise ConfigError(f"{where}thresholds.{e}") from None

        boxes = raw.get("ignore_boxes") or []
        if not isinstance(boxes, (list, tuple)):
            raise ConfigError(
                f"{where}ignore_boxes must be a list, "
                f"got {type(boxes).__name__}")
        for box in boxes:
            if not isinstance(box, dict):
                raise ConfigError(
                    f"{where}ignore_boxes: {box!r} is not an object")

        renderer = raw.get("renderer") or {}
        if not isinstance(renderer, dict) or (renderer and (
                set(renderer) != {"sha256", "canary_version"}
                or not isinstance(renderer["sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", renderer["sha256"])
                or isinstance(renderer["canary_version"], bool)
                or not isinstance(renderer["canary_version"], int))):
            raise ConfigError(
                f"{where}renderer must be {{\"sha256\": <64 hex digits>, "
                f"\"canary_version\": <a whole number>}}, got {renderer!r}")

        capture = raw.get("capture")
        capture = _check_capture({} if capture is None else capture, where)

        return cls(
            version=int(number("version", int) or 1),
            width=int(number("width", int)),
            height=int(number("height", int)),
            sha256=text("sha256"),
            updated_at=text("updated_at"),
            tool_version=text("tool_version"),
            thresholds=thresholds,
            ignore_boxes=tuple(dict(b) for b in boxes),
            renderer=dict(renderer),
            capture=capture,
        )

    @classmethod
    def from_json(cls, text: str, *, source: str = "") -> SnapshotMeta:
        try:
            raw = json.loads(text)
        except ValueError as e:
            raise ConfigError(
                f"{source or 'snapshot passport'}: not valid JSON ({e})") from None
        return cls.from_dict(raw, source=source)


def platforms_with(store: SnapshotStore, key: SnapshotKey) -> list[str]:
    """Which other platforms hold a baseline for this same snapshot.

    Written against `list()` alone, so any store answers it. Called only on the
    failure path — it is a walk, and it buys the one sentence that turns the
    most confusing message this tool produces into an obvious one: «there is no
    baseline» in a repository that visibly contains one.

    The empty string is a platform like any other here: it is where a run whose
    target is `bytes` puts its baselines, and «you approved these from a page
    and are now comparing from bytes» is exactly the case worth naming.
    """
    try:
        every = store.list()
    except Exception:
        #  This runs while a failure message is being built. A store that
        #  cannot enumerate itself must not replace that message with its own
        #  traceback.
        return []
    return sorted({other.platform for other in every
                   if other.folder == key.folder
                   and other.platform != key.platform})


@runtime_checkable
class SnapshotStore(Protocol):
    """Byte-level baseline storage. No numpy, no database, no service.

    Six methods, and two of them are here for reasons worth writing down.

    `meta` exists so that a snapshot's own thresholds can be read without
    decoding its picture: they are consulted for every check, and unfolding a
    full-page screenshot to reach a two-key dictionary is a cost paid once per
    snapshot per run for nothing.

    `path_of` exists because every message this package prints about a baseline
    has to name the file. A store that is not file-backed returns `None`, and
    the caller says what it can instead.
    """

    def get(self, key: SnapshotKey) -> bytes | None:
        """The baseline picture, or `None` if there is none yet."""
        ...

    def put(self, key: SnapshotKey, png: bytes,
            meta: SnapshotMeta | None = None) -> SnapshotMeta:
        """Write a baseline. Returns the passport as it now stands."""
        ...

    def meta(self, key: SnapshotKey) -> SnapshotMeta | None:
        """The passport, reconstructed from the picture when there is no file."""
        ...

    def history(self, key: SnapshotKey) -> list[SnapshotMeta]:
        """Previous versions, newest first. Empty where version control is the history."""
        ...

    def list(self, prefix: str = "") -> list[SnapshotKey]:
        """Every baseline whose `as_str()` starts with `prefix`, sorted."""
        ...

    def path_of(self, key: SnapshotKey) -> Path | None:
        """Where this baseline lives, for a message a human will read."""
        ...


def _copy(capture: dict) -> dict:
    return {k: (dict(v) if isinstance(v, dict) else v) for k, v in capture.items()}


def _check_capture(raw, where: str) -> dict:
    """`capture` of a passport, checked part by part; {} when absent."""
    def bad(what: str) -> ConfigError:
        return ConfigError(f"{where}capture{what}")

    if not isinstance(raw, dict):
        raise bad(f" must be an object, got {type(raw).__name__}")
    unknown = sorted(set(raw) - set(_CAPTURE_KEYS))
    if unknown:
        raise bad(f": unknown {', '.join(repr(k) for k in unknown)}. "
                  f"Known: {', '.join(_CAPTURE_KEYS)}.")
    out: dict = {}
    for key, kind in _CAPTURE_KEYS.items():
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, kind):
            noun = ("a whole number" if kind is int else
                    "a number" if isinstance(kind, tuple) else
                    "a list" if kind is list else "an object")
            raise bad(f".{key}: {value!r} is not {noun}")
        out[key] = value
    if "version" in out and out["version"] < 1:
        raise bad(f".version: {out['version']!r} is below 1")
    launch = out.get("launch")
    if launch is not None:
        for key, kind in _LAUNCH_KEYS.items():
            value = launch.get(key)
            if key in launch and (not isinstance(value, kind)
                                  or (kind is int and isinstance(value, bool))):
                raise bad(f".launch.{key}: {value!r} is not of the right kind")
        out["launch"] = {k: launch[k] for k in _LAUNCH_KEYS if k in launch}
    dpr = out.get("device_scale_factor")
    if dpr is not None and dpr <= 0:
        raise bad(f".device_scale_factor: {dpr!r} is not above 0")
    window = out.get("window_scroll")
    if window is not None:
        for key in ("x", "y"):
            value = window.get(key)
            if key in window and (isinstance(value, bool) or not isinstance(value, int)):
                raise bad(f".window_scroll.{key}: {value!r} is not a whole number")
        out["window_scroll"] = {k: window[k] for k in ("x", "y") if k in window}
    place = out.get("place")
    if place is not None:
        for key in _PLACE_KEYS:
            value = place.get(key)
            if key in place and (isinstance(value, bool) or not isinstance(value, int)):
                raise bad(f".place.{key}: {value!r} is not a whole number")
        out["place"] = {k: place[k] for k in _PLACE_KEYS if k in place}
    edge_controls = out.get("edge_controls")
    if edge_controls is not None:
        states = ("button", "clear", "gutter", "unknown")
        if len(edge_controls) > 36 or any(
            not isinstance(point, list) or len(point) != 3
            or any(type(coord) is not int or coord < 0 for coord in point[:2])
            or point[2] not in states for point in edge_controls
        ):
            raise bad(".edge_controls: expected at most 36 coordinate and state triples")
        if len({(x, y) for x, y, _ in edge_controls}) != len(edge_controls):
            raise bad(".edge_controls: duplicate coordinates")
    return out
