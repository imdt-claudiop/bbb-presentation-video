# SPDX-FileCopyrightText: 2026 BigBlueButton Inc. and by respective authors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render the Excalidraw whiteboard.

The elements are drawn by bbb-excalidraw-svg, the renderer of the annotated PDF export
(bbb-export-annotations), which turns Excalidraw elements into SVG the way Excalidraw draws
them. It runs as one Node process for the whole video; each changed page is sent to it once
and the SVG it returns is drawn with librsvg.

Everything this needs besides the base package (node, the script, librsvg's typelib) is
optional: when any of it is missing the video shows the slides without the drawings, with one
warning, exactly as it did before the Excalidraw whiteboard was supported."""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
from collections import OrderedDict
from typing import Any, Dict, Generic, List, Optional, TypeVar, cast

import cairo
from gi.repository import GLib

from bbb_presentation_video import events
from bbb_presentation_video.events import Event, excalidraw
from bbb_presentation_video.renderer.presentation import (
    Transform,
    apply_shapes_transform,
)

CairoSomeSurface = TypeVar("CairoSomeSurface", bound=cairo.Surface)

DEFAULT_CLI = (
    "/usr/local/bigbluebutton/bbb-export-annotations/lib/excalidraw-svg/cli.js"
)

# The SVG covers the scene 1:1 in a box larger than any slide, so elements drawn off the
# slide on an infinite whiteboard keep their place.
EXTENT = 100000.0

# How long to wait for the SVG of one page. The first request also loads the fonts.
REQUEST_TIMEOUT = 120.0

# How many rendered pages to keep, so undoing, redoing and coming back to a page do not
# draw it again.
SVG_CACHE_SIZE = 16


def load_rsvg() -> Optional[Any]:
    """Load librsvg's GObject bindings, which only Excalidraw recordings need."""
    try:
        import gi

        gi.require_version("Rsvg", "2.0")
        from gi.repository import Rsvg

        return Rsvg
    except (ImportError, ValueError) as error:
        print(
            f"\tExcalidraw: librsvg bindings (gir1.2-rsvg-2.0) not available: {error}"
        )
        return None


class SvgRenderer:
    """The bbb-excalidraw-svg process: elements in, SVG nodes out.

    Whatever goes wrong (no node, no script, the process dying or not answering) is
    reported once and from then on every request answers None: the video goes on without
    the drawings."""

    process: Optional[subprocess.Popen[str]] = None
    failed: bool = False

    def __init__(self, cli: Optional[str] = None) -> None:
        self.cli = cli or os.environ.get("BBB_EXCALIDRAW_SVG_CLI") or DEFAULT_CLI

    def fail(self, reason: str) -> None:
        if not self.failed:
            print(
                f"\tExcalidraw: {reason}; the video will show the slides without "
                "the Excalidraw drawings"
            )
        self.failed = True
        self.stop()

    def start(self) -> bool:
        if self.failed:
            return False
        if self.process is not None:
            if self.process.poll() is None:
                return True
            self.fail("the SVG renderer exited")
            return False
        node = shutil.which("node")
        if node is None:
            self.fail("node is not installed (needed to draw Excalidraw elements)")
            return False
        if not os.path.isfile(self.cli) or not os.access(self.cli, os.R_OK):
            self.fail(
                f"the SVG renderer {self.cli} was not found (set BBB_EXCALIDRAW_SVG_CLI "
                "to the cli.js of bbb-export-annotations)"
            )
            return False
        try:
            self.process = subprocess.Popen(
                # librsvg reads no woff2 fonts: the text comes as glyph outlines
                [node, self.cli, "--text-as-outlines"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                cwd=os.path.dirname(self.cli),
            )
        except OSError as error:
            self.fail(f"could not start the SVG renderer: {error}")
            return False
        return True

    def render(self, elements: List[Dict[str, Any]]) -> Optional[str]:
        if not self.start():
            return None
        process = self.process
        assert process is not None and process.stdin and process.stdout
        try:
            process.stdin.write(json.dumps({"elements": elements}) + "\n")
            process.stdin.flush()
            ready, _, _ = select.select([process.stdout], [], [], REQUEST_TIMEOUT)
            line = process.stdout.readline() if ready else None
        except (OSError, ValueError) as error:
            self.fail(f"the SVG renderer is not reachable: {error}")
            return None
        if not line:
            self.fail(
                "the SVG renderer did not answer"
                if not ready
                else "the SVG renderer exited"
            )
            return None
        try:
            answer = json.loads(line)
        except ValueError:
            self.fail("the SVG renderer sent something unreadable")
            return None
        if "error" in answer:
            # This page failed, the next ones may work
            print(f"\tExcalidraw: renderer error: {answer['error']}")
            return None
        return cast(str, answer["svg"])

    def stop(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()

    def close(self) -> None:
        self.stop()


def page_key(elements: List[Dict[str, Any]]) -> str:
    return json.dumps(elements, sort_keys=True, separators=(",", ":"))


class ExcalidrawRenderer(Generic[CairoSomeSurface]):
    """Render the elements of the current page of the Excalidraw whiteboard.

    Pages are named like the tldraw renderer names them, by presentation and slide number
    (see the page_id of the events for recordings where pages can be inserted)."""

    ctx: cairo.Context[CairoSomeSurface]
    presentation: Optional[str] = None
    slide: Optional[int] = None
    presentation_slide: Dict[str, int]
    elements: Dict[str, Dict[int, Dict[str, Dict[str, Any]]]]
    """The elements by presentation, slide and element id, in the order they first appeared.
    Deleted elements stay as their tombstone, so that an undo puts them back in place."""
    changed: bool = False
    transform: Transform
    pattern: Optional[cairo.Pattern] = None
    rsvg: Optional[Any]
    cache: "OrderedDict[str, str]"
    """The SVG of recently drawn pages, by their elements."""

    def __init__(
        self,
        ctx: cairo.Context[CairoSomeSurface],
        transform: Transform,
        svg: Optional[SvgRenderer] = None,
    ) -> None:
        self.ctx = ctx
        self.transform = transform
        self.presentation_slide = {}
        self.elements = {}
        self.cache = OrderedDict()
        self.svg = svg or SvgRenderer()
        self.rsvg = load_rsvg()
        if self.rsvg is None:
            print(
                "\tExcalidraw: the video will show the slides without the "
                "Excalidraw drawings"
            )

    @property
    def enabled(self) -> bool:
        return self.rsvg is not None and not self.svg.failed

    def presentation_event(self, event: events.PresentationEvent) -> None:
        presentation = event["presentation"]
        if self.presentation == presentation:
            return
        self.presentation = presentation
        self.slide = self.presentation_slide.get(presentation, 0)
        self.changed = True

    def slide_event(self, event: events.SlideEvent) -> None:
        if self.presentation is None or self.slide == event["slide"]:
            return
        self.slide = event["slide"]
        self.presentation_slide[self.presentation] = self.slide
        self.changed = True

    def element_event(self, event: excalidraw.ElementEvent) -> None:
        page = self.elements.setdefault(event["presentation"], {}).setdefault(
            event["slide"], {}
        )
        element = event["element"]
        if event["deleted"] and not element.get("isDeleted"):
            element = {**element, "isDeleted": True}
        page[event["id"]] = element
        if event["presentation"] == self.presentation and event["slide"] == self.slide:
            self.changed = True

    def update(self, event: Event) -> None:
        if self.rsvg is None:
            return
        name = event["name"]
        if name == "presentation":
            self.presentation_event(cast(events.PresentationEvent, event))
        elif name == "slide":
            self.slide_event(cast(events.SlideEvent, event))
        elif name == "excalidraw.element":
            self.element_event(cast(excalidraw.ElementEvent, event))

    def page_elements(self) -> List[Dict[str, Any]]:
        if self.presentation is None or self.slide is None:
            return []
        page = self.elements.get(self.presentation, {}).get(self.slide, {})
        return [e for e in page.values() if not e.get("isDeleted")]

    def page_svg(self, elements: List[Dict[str, Any]]) -> Optional[str]:
        key = page_key(elements)
        fragment = self.cache.get(key)
        if fragment is not None:
            self.cache.move_to_end(key)
            return fragment
        fragment = self.svg.render(elements)
        if fragment is not None:
            self.cache[key] = fragment
            if len(self.cache) > SVG_CACHE_SIZE:
                self.cache.popitem(last=False)
        return fragment

    def finalize_frame(self, transform: Transform) -> bool:
        transform_changed = self.transform != transform
        if not self.changed and not transform_changed:
            return False
        self.transform = transform
        self.changed = False

        elements = self.page_elements() if self.enabled else []
        if not elements:
            had_pattern = self.pattern is not None
            self.pattern = None
            return had_pattern

        fragment = self.page_svg(elements)
        if fragment is None:
            had_pattern = self.pattern is not None
            self.pattern = None
            return had_pattern

        assert self.rsvg is not None
        document = (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{2 * EXTENT}" height="{2 * EXTENT}" '
            f'viewBox="{-EXTENT} {-EXTENT} {2 * EXTENT} {2 * EXTENT}">'
            f"{fragment}</svg>"
        )
        try:
            handle = self.rsvg.Handle.new_from_data(document.encode("utf-8"))
        except GLib.Error as error:
            print(f"\tExcalidraw: could not read the SVG: {error}")
            had_pattern = self.pattern is not None
            self.pattern = None
            return had_pattern
        viewport = self.rsvg.Rectangle()
        viewport.x = -EXTENT
        viewport.y = -EXTENT
        viewport.width = 2 * EXTENT
        viewport.height = 2 * EXTENT

        ctx = self.ctx
        ctx.push_group()
        apply_shapes_transform(ctx, transform)
        handle.render_document(ctx, viewport)
        self.pattern = ctx.pop_group()
        print(f"\tExcalidraw: rendered {len(elements)} elements")
        return True

    def render(self) -> None:
        if self.pattern is not None:
            ctx = self.ctx
            ctx.save()
            ctx.set_source(self.pattern)
            ctx.paint()
            ctx.restore()

    def close(self) -> None:
        self.svg.close()
