import json
from fractions import Fraction
from typing import cast

from lxml import etree

from bbb_presentation_video.events import Event
from bbb_presentation_video.events.excalidraw import ElementEvent, parse_element

ELEMENT = {"id": "abc", "type": "rectangle", "x": 1, "y": 2, "version": 3}


def element_xml(deleted: bool) -> etree._Element:
    return etree.fromstring(
        '<event timestamp="1000" module="WHITEBOARD" eventname="ExcalidrawElementEvent">'
        f"<elementData>{json.dumps(ELEMENT)}</elementData>"
        "<userId>w_1</userId><presentation>pres-1</presentation>"
        f"<isDeleted>{'true' if deleted else 'false'}</isDeleted><version>3</version>"
        "<pageNumber>2</pageNumber><elementId>abc</elementId>"
        "<whiteboardId>pres-1/3</whiteboardId></event>"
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
