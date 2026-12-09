import os
import stat
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, cast

import cairo
import pytest

from bbb_presentation_video.events import Event
from bbb_presentation_video.events.helpers import Position, Size
from bbb_presentation_video.renderer import excalidraw
from bbb_presentation_video.renderer.excalidraw import (
    ExcalidrawRenderer,
    SvgRenderer,
    load_rsvg,
)
from bbb_presentation_video.renderer.presentation import Transform

needs_rsvg = pytest.mark.skipif(
    load_rsvg() is None, reason="librsvg bindings (gir1.2-rsvg-2.0) not installed"
)


class FakeSvg(SvgRenderer):
    """Records what would be sent to bbb-excalidraw-svg and answers with a square."""

    def __init__(self) -> None:
        super().__init__("/nonexistent")
        self.requests: List[List[Dict[str, Any]]] = []

    def render(self, elements: List[Dict[str, Any]]) -> Optional[str]:
        self.requests.append(elements)
        return '<rect x="0" y="0" width="10" height="10" fill="#000"/>'


def renderer(
    svg: Optional[SvgRenderer] = None,
) -> "tuple[ExcalidrawRenderer[cairo.ImageSurface], FakeSvg]":
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 64, 36)
    ctx = cairo.Context(surface)
    transform = Transform(
        Size(0, 0), 1.0, Size(64, 36), Position(0, 0), 1.0, Size(64, 36)
    )
    fake = FakeSvg()
    return ExcalidrawRenderer(ctx, transform, svg or fake), fake


def element(
    id: str,
    slide: int,
    deleted: bool = False,
    presentation: str = "p",
    version: int = 1,
) -> Event:
    return cast(
        Event,
        {
            "name": "excalidraw.element",
            "timestamp": Fraction(1),
            "id": id,
            "presentation": presentation,
            "slide": slide,
            "page_id": None,
            "user_id": "u",
            "deleted": deleted,
            "element": {
                "id": id,
                "type": "rectangle",
                "version": version,
                "isDeleted": deleted,
            },
        },
    )


def presentation(slide: int, name: str = "p") -> List[Event]:
    return [
        cast(
            Event,
            {
                "name": "presentation",
                "timestamp": Fraction(0),
                "pod_id": "",
                "presentation": name,
            },
        ),
        cast(
            Event,
            {"name": "slide", "timestamp": Fraction(0), "pod_id": "", "slide": slide},
        ),
    ]


def ids(requests: List[Dict[str, Any]]) -> List[str]:
    return [e["id"] for e in requests]


@needs_rsvg
def test_draws_the_live_elements_of_the_current_page() -> None:
    r, svg = renderer()
    for e in presentation(1):
        r.update(e)
    r.update(element("a", 1))
    r.update(element("b", 1))
    r.update(element("c", 2))
    r.update(element("a", 1, deleted=True))
    assert r.finalize_frame(r.transform)
    assert ids(svg.requests[-1]) == ["b"]
    assert r.pattern is not None


@needs_rsvg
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


@needs_rsvg
def test_pages_are_told_apart_by_presentation_and_slide() -> None:
    r, svg = renderer()
    for e in presentation(0, "p"):
        r.update(e)
    r.update(element("a", 0, presentation="p"))
    r.update(element("b", 0, presentation="other"))
    r.update(element("c", 1, presentation="p"))
    r.finalize_frame(r.transform)
    assert ids(r.page_elements()) == ["a"]

    # Moving to another slide shows only that slide's elements
    r.update(presentation(1)[1])
    r.finalize_frame(r.transform)
    assert ids(r.page_elements()) == ["c"]

    # And back: the first slide is as it was left
    r.update(presentation(0)[1])
    r.finalize_frame(r.transform)
    assert ids(r.page_elements()) == ["a"]


@needs_rsvg
def test_a_presentation_comes_back_on_its_last_slide() -> None:
    r, svg = renderer()
    for e in presentation(2, "p"):
        r.update(e)
    r.update(element("a", 2, presentation="p"))
    r.update(element("b", 0, presentation="q"))
    for e in presentation(0, "q")[:1]:
        r.update(e)
    r.finalize_frame(r.transform)
    assert ids(r.page_elements()) == ["b"]
    r.update(presentation(0, "p")[0])
    r.finalize_frame(r.transform)
    assert ids(r.page_elements()) == ["a"]


@needs_rsvg
def test_coming_back_to_a_page_does_not_ask_the_renderer_again() -> None:
    r, svg = renderer()
    for e in presentation(0):
        r.update(e)
    r.update(element("a", 0))
    r.finalize_frame(r.transform)
    r.update(presentation(1)[1])
    r.finalize_frame(r.transform)
    r.update(presentation(0)[1])
    assert r.finalize_frame(r.transform)
    assert r.pattern is not None
    assert len(svg.requests) == 1


@needs_rsvg
def test_an_undone_element_keeps_its_place() -> None:
    r, svg = renderer()
    for e in presentation(0):
        r.update(e)
    for id in ("a", "b", "c"):
        r.update(element(id, 0))
    r.update(element("a", 0, deleted=True, version=2))
    r.update(element("a", 0, version=3))
    r.finalize_frame(r.transform)
    assert ids(svg.requests[-1]) == ["a", "b", "c"]


@needs_rsvg
def test_a_cleared_page_draws_nothing() -> None:
    r, svg = renderer()
    for e in presentation(0):
        r.update(e)
    r.update(element("a", 0))
    r.update(element("b", 0))
    assert r.finalize_frame(r.transform)
    assert r.pattern is not None
    r.update(element("a", 0, deleted=True, version=2))
    r.update(element("b", 0, deleted=True, version=2))
    assert r.finalize_frame(r.transform)
    assert r.pattern is None
    # nothing to send for an empty page
    assert len(svg.requests) == 1
    # and nothing left to redraw
    assert not r.finalize_frame(r.transform)


@needs_rsvg
def test_a_tombstone_with_a_live_flag_is_still_deleted() -> None:
    r, svg = renderer()
    for e in presentation(0):
        r.update(e)
    r.update(element("a", 0))
    e = element("a", 0, deleted=True, version=2)
    cast(Dict[str, Any], e)["element"]["isDeleted"] = False
    r.update(e)
    r.finalize_frame(r.transform)
    assert r.pattern is None


@needs_rsvg
def test_a_new_transform_redraws_the_same_page_from_the_cache() -> None:
    r, svg = renderer()
    for e in presentation(0):
        r.update(e)
    r.update(element("a", 0))
    r.finalize_frame(r.transform)
    zoomed = Transform(Size(0, 0), 2.0, Size(64, 36), Position(0, 0), 2.0, Size(64, 36))
    assert r.finalize_frame(zoomed)
    assert len(svg.requests) == 1


@needs_rsvg
def test_draws_pixels() -> None:
    """The SVG the renderer answers with ends up on the cairo surface, in scene coordinates."""
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 64, 36)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    transform = Transform(
        Size(0, 0), 1.0, Size(64, 36), Position(0, 0), 1.0, Size(64, 36)
    )
    r: ExcalidrawRenderer[cairo.ImageSurface] = ExcalidrawRenderer(
        ctx, transform, FakeSvg()
    )
    for e in presentation(0):
        r.update(e)
    r.update(element("a", 0))
    assert r.finalize_frame(r.transform)
    r.render()
    surface.flush()
    data = surface.get_data()
    stride = surface.get_stride()

    def pixel(x: int, y: int) -> bytes:
        return bytes(data[y * stride + 4 * x : y * stride + 4 * x + 3])

    assert pixel(2, 2) == b"\x00\x00\x00"  # inside the black square
    assert pixel(40, 20) == b"\xff\xff\xff"  # outside it


def test_without_librsvg_nothing_is_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excalidraw, "load_rsvg", lambda: None)
    r, svg = renderer()
    for e in presentation(0):
        r.update(e)
    r.update(element("a", 0))
    assert not r.enabled
    assert not r.finalize_frame(r.transform)
    assert svg.requests == []
    assert r.pattern is None


def stub_node(directory: Path, script: str) -> Dict[str, str]:
    """A `node` which runs the given shell script, for the SvgRenderer to start."""
    node = directory / "node"
    node.write_text(f"#!/bin/sh\n{script}\n")
    node.chmod(node.stat().st_mode | stat.S_IXUSR)
    cli = directory / "cli.js"
    cli.write_text("")
    return {"PATH": f"{directory}{os.pathsep}{os.environ['PATH']}", "cli": str(cli)}


def test_missing_renderer_draws_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    svg = SvgRenderer("/nonexistent/cli.js")
    assert svg.render([{"id": "a"}]) is None
    assert svg.render([{"id": "b"}]) is None
    # one warning, not one for every page
    assert capsys.readouterr().out.count("was not found") == 1


def test_the_cli_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BBB_EXCALIDRAW_SVG_CLI", "/somewhere/cli.js")
    assert SvgRenderer().cli == "/somewhere/cli.js"
    monkeypatch.delenv("BBB_EXCALIDRAW_SVG_CLI")
    assert SvgRenderer().cli == excalidraw.DEFAULT_CLI
    monkeypatch.setenv("BBB_EXCALIDRAW_SVG_CLI", "")
    assert SvgRenderer().cli == excalidraw.DEFAULT_CLI


def test_no_node_draws_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(excalidraw.shutil, "which", lambda name: None)
    svg = SvgRenderer(__file__)
    assert svg.render([{"id": "a"}]) is None
    assert svg.failed
    assert "node is not installed" in capsys.readouterr().out


def test_asks_the_renderer_once_per_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = stub_node(
        tmp_path,
        'while read line; do echo \'{"svg": "<g/>"}\'; done',
    )
    monkeypatch.setenv("PATH", env["PATH"])
    svg = SvgRenderer(env["cli"])
    assert svg.render([{"id": "a"}]) == "<g/>"
    assert svg.render([{"id": "b"}]) == "<g/>"
    svg.close()


def test_an_error_for_one_page_is_not_fatal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = stub_node(
        tmp_path,
        'while read line; do echo \'{"error": "bad element"}\'; done',
    )
    monkeypatch.setenv("PATH", env["PATH"])
    svg = SvgRenderer(env["cli"])
    assert svg.render([{"id": "a"}]) is None
    assert not svg.failed
    svg.close()


def test_a_renderer_that_dies_is_reported_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = stub_node(tmp_path, "exit 1")
    monkeypatch.setenv("PATH", env["PATH"])
    svg = SvgRenderer(env["cli"])
    assert svg.render([{"id": "a"}]) is None
    assert svg.render([{"id": "b"}]) is None
    assert capsys.readouterr().out.count("the SVG renderer exited") == 1
    svg.close()


def test_a_renderer_that_does_not_answer_is_given_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = stub_node(tmp_path, "sleep 30")
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setattr(excalidraw, "REQUEST_TIMEOUT", 0.2)
    svg = SvgRenderer(env["cli"])
    assert svg.render([{"id": "a"}]) is None
    assert svg.failed
    assert "did not answer" in capsys.readouterr().out
    assert svg.process is None  # and it was stopped


def test_unreadable_answer_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env = stub_node(tmp_path, "while read line; do echo not json; done")
    monkeypatch.setenv("PATH", env["PATH"])
    svg = SvgRenderer(env["cli"])
    assert svg.render([{"id": "a"}]) is None
    assert svg.failed
    assert "unreadable" in capsys.readouterr().out
    svg.close()
