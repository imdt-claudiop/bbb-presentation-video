# SPDX-FileCopyrightText: 2026 BigBlueButton Inc. and by respective authors
#
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from os import path
from typing import Dict, Optional, TypeVar

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Gdk, GdkPixbuf, GLib

from bbb_presentation_video.renderer.tldraw.shape import ImageShape

CairoSomeSurface = TypeVar("CairoSomeSurface", bound=cairo.Surface)
ImageCache = Dict[str, Optional[GdkPixbuf.Pixbuf]]

IMAGE_EXTENSIONS = frozenset(("gif", "jpeg", "jpg", "png", "webp"))
"""Image types that can be pasted onto the whiteboard and that this renderer can
decode.

gdk-pixbuf has no built-in webp support; webp is decoded by the gdk-pixbuf webp
loader, which the package depends on.
"""

MAX_IMAGE_PIXELS = 4096 * 4096
"""Largest image that is worth decoding, in pixels.

A file small enough to be archived can declare enormous dimensions, and decoding
costs four bytes per pixel however small the file was, so the dimensions are read
from the header and checked before the image itself is read.
"""

MAX_IMAGE_SIDE = 32767  # Maximum image dimension supported by Cairo


def upload_filename(src: str) -> Optional[str]:
    """Resolve an image source to a file name within the file-uploads directory.

    Only the base name is kept, so a source crafted by a presenter cannot
    escape the file-uploads directory, and the extension has to be one this
    renderer can decode.
    """
    filename = path.basename(src)
    extension = path.splitext(filename)[1][1:].lower()
    if extension not in IMAGE_EXTENSIONS:
        return None
    return filename


def read_pixbuf(filepath: str) -> Optional[GdkPixbuf.Pixbuf]:
    """Read an image from the file-uploads directory.

    Recordings made before pasted images were archived have no file-uploads
    directory, so an image that cannot be read is reported and skipped instead
    of interrupting the rendering.
    """
    _, width, height = GdkPixbuf.Pixbuf.get_file_info(filepath)
    if width * height > MAX_IMAGE_PIXELS or max(width, height) > MAX_IMAGE_SIDE:
        print(f"\tTldraw: skipping image with excessive dimensions: {filepath}")
        return None

    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(filepath)
    except GLib.Error as error:
        print(f"\tTldraw: failed to read image {filepath}: {error}")
        return None

    oriented_pixbuf = pixbuf.apply_embedded_orientation()
    if oriented_pixbuf is None:
        print(f"\tTldraw: failed to apply embedded orientation to image {filepath}")
        return None

    if oriented_pixbuf.get_width() <= 0 or oriented_pixbuf.get_height() <= 0:
        print(f"\tTldraw: ignoring empty image {filepath}")
        return None

    return oriented_pixbuf


def load_pixbuf(
    shape: ImageShape, directory: str, cache: ImageCache
) -> Optional[GdkPixbuf.Pixbuf]:
    """Share a decode or a read failure among shapes on the active slide."""
    if shape.src is None:
        return None

    filename = upload_filename(shape.src)
    if filename is None:
        print(f"\tTldraw: image has an unsupported source: {shape.src}")
        return None

    if filename not in cache:
        cache[filename] = read_pixbuf(path.join(directory, "file-uploads", filename))
    return cache[filename]


def finalize_image(
    ctx: cairo.Context[CairoSomeSurface],
    id: str,
    shape: ImageShape,
    directory: str,
    cache: ImageCache,
) -> None:
    print(f"\tTldraw: Finalizing Image: {id}")

    pixbuf = load_pixbuf(shape, directory, cache)
    if pixbuf is None:
        return

    if shape.size.width <= 0 or shape.size.height <= 0:
        print(f"\tTldraw: ignoring image with a degenerate size: {id}")
        return

    ctx.rotate(shape.rotation)

    ctx.save()
    ctx.scale(
        shape.size.width / pixbuf.get_width(),
        shape.size.height / pixbuf.get_height(),
    )
    Gdk.cairo_set_source_pixbuf(ctx, pixbuf, 0, 0)
    ctx.paint_with_alpha(shape.style.opacity)
    ctx.restore()
