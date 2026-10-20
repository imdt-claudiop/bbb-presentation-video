# SPDX-FileCopyrightText: 2026 BigBlueButton Inc. and by respective authors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render the Excalidraw whiteboard.

The elements are drawn by bbb-excalidraw-svg, the renderer of the annotated PDF export
(bbb-export-annotations), which turns Excalidraw elements into SVG the way Excalidraw draws
them. It runs as one Node process for the whole video; each changed page is sent to it once
and the SVG it returns is drawn with librsvg."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any, Dict, Generic, List, Optional, TypeVar, cast

import cairo
import gi

gi.require_version("Rsvg", "2.0")
from gi.repository import Rsvg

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


class SvgRenderer:
    """The bbb-excalidraw-svg process: elements in, SVG nodes out."""

    process: Optional[subprocess.Popen[str]] = None

    def __init__(self, cli: Optional[str] = None) -> None:
        self.cli = cli or os.environ.get("BBB_EXCALIDRAW_SVG_CLI", DEFAULT_CLI)

    def start(self) -> bool:
        if self.process is not None:
            return self.process.poll() is None
        node = shutil.which("node")
        if node is None or not os.path.exists(self.cli):
            print(f"\tExcalidraw: renderer not found (node: {node}, cli: {self.cli})")
            return False
        self.process = subprocess.Popen(
            # librsvg reads no woff2 fonts: the text comes as glyph outlines
            [node, self.cli, "--text-as-outlines"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=os.path.dirname(self.cli),
        )
        return True

    def render(self, elements: List[Dict[str, Any]]) -> Optional[str]:
        if not self.start():
            return None
        process = self.process
        assert process is not None and process.stdin and process.stdout
        process.stdin.write(json.dumps({"elements": elements}) + "\n")
        process.stdin.flush()
        line = process.stdout.readline()
        if not line:
            print("\tExcalidraw: renderer exited")
            return None
        answer = json.loads(line)
        if "error" in answer:
            print(f"\tExcalidraw: renderer error: {answer['error']}")
            return None
        return cast(str, answer["svg"])

    def close(self) -> None:
        if self.process is not None and self.process.stdin:
            self.process.stdin.close()
            self.process.wait()


class ExcalidrawRenderer(Generic[CairoSomeSurface]):
    """Render the elements of the current page of the Excalidraw whiteboard."""

    ctx: cairo.Context[CairoSomeSurface]
    presentation: Optional[str] = None
    slide: Optional[int] = None
    presentation_slide: Dict[str, int]
    elements: Dict[str, Dict[int, Dict[str, Dict[str, Any]]]]
    """Live elements by presentation, slide and element id."""
    changed: bool = False
    transform: Transform
    pattern: Optional[cairo.Pattern] = None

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
        self.svg = svg or SvgRenderer()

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
        if event["deleted"]:
            page.pop(event["id"], None)
        else:
            page[event["id"]] = event["element"]
        if event["presentation"] == self.presentation and event["slide"] == self.slide:
            self.changed = True

    def update(self, event: Event) -> None:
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
        return list(page.values())

    def finalize_frame(self, transform: Transform) -> bool:
        transform_changed = self.transform != transform
        if not self.changed and not transform_changed:
            return False
        self.transform = transform
        self.changed = False

        elements = self.page_elements()
        if not elements:
            had_pattern = self.pattern is not None
            self.pattern = None
            return had_pattern

        fragment = self.svg.render(elements)
        if fragment is None:
            self.pattern = None
            return True

        document = (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{2 * EXTENT}" height="{2 * EXTENT}" '
            f'viewBox="{-EXTENT} {-EXTENT} {2 * EXTENT} {2 * EXTENT}">'
            f"{fragment}</svg>"
        )
        handle = Rsvg.Handle.new_from_data(document.encode("utf-8"))
        viewport = Rsvg.Rectangle()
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
