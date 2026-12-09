# SPDX-FileCopyrightText: 2026 BigBlueButton Inc. and by respective authors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Events of the Excalidraw whiteboard (meetings created with whiteboardEngine=excalidraw).

Each ``ExcalidrawElementEvent`` carries the full element as the whiteboard server accepted
it; a deleted element is recorded as its tombstone (``isDeleted`` true)."""

import json
from typing import Any, Dict, Optional, TypedDict

from lxml import etree

from bbb_presentation_video.events.helpers import xml_subelement, xml_subelement_opt


class ElementEvent(TypedDict):
    name: str
    id: str
    presentation: str
    slide: int
    page_id: Optional[str]
    user_id: str
    deleted: bool
    element: Dict[str, Any]


def parse_element(event: ElementEvent, element: etree._Element) -> None:
    name = event["name"]
    event["id"] = xml_subelement(element, name, "elementId")
    event["presentation"] = xml_subelement(element, name, "presentation")
    event["slide"] = int(xml_subelement(element, name, "pageNumber"))
    # The id of the page, when the recording has one. Named like the same field of the
    # tldraw events, so whatever resolves a page id to a slide number covers both.
    event["page_id"] = xml_subelement_opt(element, "whiteboardId")
    event["user_id"] = xml_subelement(element, name, "userId")
    event["deleted"] = xml_subelement(element, name, "isDeleted") == "true"
    event["element"] = json.loads(xml_subelement(element, name, "elementData"))
    event["name"] = "excalidraw.element"
