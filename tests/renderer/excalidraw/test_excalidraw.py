from fractions import Fraction
from typing import Any, Dict, List, Optional, cast

import cairo

from bbb_presentation_video.events import Event
from bbb_presentation_video.events.helpers import Position, Size
from bbb_presentation_video.renderer.excalidraw import ExcalidrawRenderer, SvgRenderer
from bbb_presentation_video.renderer.presentation import Transform


class FakeSvg(SvgRenderer):
    """Records what would be sent to bbb-excalidraw-svg and answers with a square."""

    def __init__(self) -> None:
        super().__init__("/nonexistent")
        self.requests: List[List[Dict[str, Any]]] = []

    def render(self, elements: List[Dict[str, Any]]) -> Optional[str]:
        self.requests.append(elements)
        return '<rect x="0" y="0" width="10" height="10" fill="#000"/>'


def renderer() -> "tuple[ExcalidrawRenderer[cairo.ImageSurface], FakeSvg]":
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 64, 36)
    ctx = cairo.Context(surface)
    transform = Transform(
        Size(0, 0), 1.0, Size(64, 36), Position(0, 0), 1.0, Size(64, 36)
    )
    svg = FakeSvg()
    return ExcalidrawRenderer(ctx, transform, svg), svg


def element(id: str, slide: int, deleted: bool = False) -> Event:
    return cast(
        Event,
        {
            "name": "excalidraw.element",
            "timestamp": Fraction(1),
            "id": id,
            "presentation": "p",
            "slide": slide,
            "user_id": "u",
            "deleted": deleted,
            "element": {"id": id, "type": "rectangle"},
        },
    )


def presentation(slide: int) -> List[Event]:
    return [
        cast(
            Event,
            {
                "name": "presentation",
                "timestamp": Fraction(0),
                "pod_id": "",
                "presentation": "p",
            },
        ),
        cast(
            Event,
            {"name": "slide", "timestamp": Fraction(0), "pod_id": "", "slide": slide},
        ),
    ]


def test_draws_the_live_elements_of_the_current_page() -> None:
    r, svg = renderer()
    for e in presentation(1):
        r.update(e)
    r.update(element("a", 1))
    r.update(element("b", 1))
    r.update(element("c", 2))
    r.update(element("a", 1, deleted=True))
    assert r.finalize_frame(r.transform)
    assert [e["id"] for e in svg.requests[-1]] == ["b"]
    assert r.pattern is not None


def test_no_new_render_without_changes() -> None:
    r, svg = renderer()
    for e in presentation(1):
        r.update(e)
    r.update(element("a", 1))
    assert r.finalize_frame(r.transform)
    assert not r.finalize_frame(r.transform)
    # a change on another page does not redraw this one
    r.update(element("c", 2))
    assert not r.finalize_frame(r.transform)
    assert len(svg.requests) == 1


def test_missing_renderer_draws_nothing() -> None:
    assert SvgRenderer("/nonexistent/cli.js").render([{"id": "a"}]) is None
