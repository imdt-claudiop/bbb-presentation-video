# SPDX-FileCopyrightText: 2026 BigBlueButton Inc. and by respective authors
#
# SPDX-License-Identifier: LGPL-3.0-or-later

import cairo

class Rectangle:
    x: float
    y: float
    width: float
    height: float

class Handle:
    @classmethod
    def new_from_data(cls, data: bytes) -> Handle: ...
    def render_document(
        self, cr: cairo.Context[cairo._SomeSurface], viewport: Rectangle
    ) -> bool: ...
