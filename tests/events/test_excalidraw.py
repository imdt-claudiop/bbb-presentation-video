import json
from fractions import Fraction
from pathlib import Path
from typing import cast

from lxml import etree

from bbb_presentation_video.events import Event, parse_events
from bbb_presentation_video.events.excalidraw import ElementEvent, parse_element

ELEMENT = {"id": "abc", "type": "rectangle", "x": 1, "y": 2, "version": 3}


def element_xml(deleted: bool, page_id: bool = True) -> etree._Element:
    whiteboard_id = "<whiteboardId>pres-1/3</whiteboardId>" if page_id else ""
    return etree.fromstring(
        '<event timestamp="1000" module="WHITEBOARD" eventname="ExcalidrawElementEvent">'
        f"<elementData>{json.dumps(ELEMENT)}</elementData>"
        "<userId>w_1</userId><presentation>pres-1</presentation>"
        f"<isDeleted>{'true' if deleted else 'false'}</isDeleted><version>3</version>"
        "<pageNumber>2</pageNumber><elementId>abc</elementId>"
        f"{whiteboard_id}</event>"
    )


def test_parse_element() -> None:
    event = cast(
        ElementEvent, {"name": "ExcalidrawElementEvent", "timestamp": Fraction(1)}
    )
    parse_element(event, element_xml(False))
    assert event["name"] == "excalidraw.element"
    assert event["id"] == "abc"
    assert event["presentation"] == "pres-1"
    assert event["slide"] == 2
    assert event["user_id"] == "w_1"
    assert event["deleted"] is False
    assert event["element"] == ELEMENT


def test_parse_deleted_element() -> None:
    event = cast(
        ElementEvent, {"name": "ExcalidrawElementEvent", "timestamp": Fraction(1)}
    )
    parse_element(event, element_xml(True))
    assert event["deleted"] is True


def test_parse_page_id() -> None:
    event = cast(
        ElementEvent, {"name": "ExcalidrawElementEvent", "timestamp": Fraction(1)}
    )
    parse_element(event, element_xml(False))
    assert event["page_id"] == "pres-1/3"


def test_parse_without_page_id() -> None:
    event = cast(
        ElementEvent, {"name": "ExcalidrawElementEvent", "timestamp": Fraction(1)}
    )
    parse_element(event, element_xml(False, page_id=False))
    assert event["page_id"] is None
    assert event["slide"] == 2


def events_xml(directory: Path, engine: bool) -> None:
    engine_event = (
        '<event timestamp="1000" module="WHITEBOARD" eventname="WhiteboardEngineEvent">'
        "<engine>excalidraw</engine></event>"
        if engine
        else ""
    )
    (directory / "events.xml").write_text(
        '<recording meeting_id="m" bbb_version="4.1.0"><metadata/>'
        f"{engine_event}"
        '<event timestamp="2000" module="WHITEBOARD" eventname="ExcalidrawElementEvent">'
        f"<elementData>{json.dumps(ELEMENT)}</elementData>"
        "<userId>w_1</userId><presentation>pres-1</presentation>"
        "<isDeleted>false</isDeleted><version>3</version>"
        "<pageNumber>2</pageNumber><elementId>abc</elementId></event></recording>"
    )


def test_recording_with_the_excalidraw_engine(tmp_path: Path) -> None:
    events_xml(tmp_path, engine=True)
    info = parse_events(str(tmp_path))
    assert info.excalidraw_whiteboard
    # The engine event only marks the recording, the renderers never see it
    names = [e["name"] for e in info.events]
    assert "excalidraw.element" in names
    assert "WhiteboardEngineEvent" not in names


def test_recording_without_the_excalidraw_engine(tmp_path: Path) -> None:
    events_xml(tmp_path, engine=False)
    info = parse_events(str(tmp_path))
    assert not info.excalidraw_whiteboard
    assert info.tldraw_whiteboard
