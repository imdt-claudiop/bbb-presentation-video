from __future__ import annotations

import struct
from pathlib import Path

import cairo
import gi
import pytest
from packaging.version import Version

gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GdkPixbuf

from bbb_presentation_video.events.helpers import Position, Size
from bbb_presentation_video.events.tldraw import ShapeData
from bbb_presentation_video.renderer.presentation import Transform
from bbb_presentation_video.renderer.tldraw import TldrawRenderer
from bbb_presentation_video.renderer.tldraw.shape import ImageShape
from bbb_presentation_video.renderer.tldraw.v2.shape import image
from bbb_presentation_video.renderer.tldraw.v2.shape.image import (
    MAX_IMAGE_PIXELS,
    ImageCache,
    finalize_image,
    load_pixbuf,
    read_pixbuf,
    upload_filename,
)


def test_upload_filename_accepts_supported_types() -> None:
    for extension in ["png", "PNG", "jpg", "jpeg", "gif", "webp", "WEBP"]:
        src = f"/bigbluebutton/fileUpload/meeting-id/44c71706.{extension}"
        assert upload_filename(src) == f"44c71706.{extension}"


def test_upload_filename_rejects_unsupported_types() -> None:
    assert upload_filename("/bigbluebutton/fileUpload/meeting-id/44c71706.svg") is None
    assert upload_filename("/bigbluebutton/fileUpload/meeting-id/44c71706") is None
    assert upload_filename("") is None


def test_upload_filename_strips_directories() -> None:
    """A source can only ever name a file directly inside the file-uploads directory."""
    assert upload_filename("../../../etc/shadow.png") == "shadow.png"
    assert upload_filename("/etc/ssl/private/server.png") == "server.png"
    assert upload_filename("../../../etc/shadow") is None


def test_load_pixbuf_without_file_uploads_directory(tmp_path: Path) -> None:
    """Recordings made before pasted images were archived still have to render."""
    shape = ImageShape()
    shape.src = "/bigbluebutton/fileUpload/meeting-id/44c71706.png"
    cache: ImageCache = {}

    assert load_pixbuf(shape, str(tmp_path), cache) is None
    assert cache == {"44c71706.png": None}


def test_load_pixbuf_without_source(tmp_path: Path) -> None:
    assert load_pixbuf(ImageShape(), str(tmp_path), {}) is None


def write_upload(directory: Path) -> None:
    """Put a readable one pixel image where an archived upload would be."""
    file_uploads = directory / "file-uploads"
    file_uploads.mkdir()
    cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1).write_to_png(
        str(file_uploads / "44c71706.png")
    )


def image_shape(size: Size) -> ImageShape:
    shape = ImageShape()
    shape.src = "/bigbluebutton/fileUpload/meeting-id/44c71706.png"
    shape.size = size
    return shape


def test_finalize_image_with_degenerate_size(tmp_path: Path) -> None:
    """A shape whose size never got set must be skipped, not crash the render."""
    write_upload(tmp_path)
    ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10))

    finalize_image(ctx, "shape:test", image_shape(Size(0, 0)), str(tmp_path), {})


def test_finalize_image_with_a_size(tmp_path: Path) -> None:
    write_upload(tmp_path)
    ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10))
    shape = image_shape(Size(4, 3))
    cache: ImageCache = {}

    finalize_image(ctx, "shape:test", shape, str(tmp_path), cache)

    assert cache["44c71706.png"] is not None


def test_finalize_image_draws_for_every_shape_sharing_the_image(tmp_path: Path) -> None:
    """A shared decoded image has to draw for the second shape as much as the first."""
    file_uploads = tmp_path / "file-uploads"
    file_uploads.mkdir()
    upload = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2, 2)
    painter = cairo.Context(upload)
    painter.set_source_rgb(1, 0, 0)
    painter.paint()
    upload.write_to_png(str(file_uploads / "44c71706.png"))

    cache: ImageCache = {}
    for _ in range(2):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10)
        finalize_image(
            cairo.Context(surface),
            "shape:test",
            image_shape(Size(10, 10)),
            str(tmp_path),
            cache,
        )
        surface.flush()

        # Away from the edges, where scaling a two pixel image blends towards
        # transparent. Cairo keeps ARGB32 as native byte order, premultiplied.
        centre = 5 * surface.get_stride() + 5 * 4
        (pixel,) = struct.unpack_from("=I", bytes(surface.get_data()), centre)
        assert pixel == 0xFFFF0000, "expected opaque red"


def test_shapes_sharing_a_file_share_one_decoded_image(tmp_path: Path) -> None:
    """Pasting the same upload many times must not decode it many times."""
    write_upload(tmp_path)

    cache: ImageCache = {}
    first = load_pixbuf(image_shape(Size(4, 3)), str(tmp_path), cache)
    second = load_pixbuf(image_shape(Size(9, 9)), str(tmp_path), cache)

    assert first is not None
    assert first is second
    assert cache == {"44c71706.png": first}


def test_load_pixbuf_with_excessive_dimensions(tmp_path: Path) -> None:
    """A file small enough to archive can still decode to gigabytes."""
    file_uploads = tmp_path / "file-uploads"
    file_uploads.mkdir()
    # Written rather than committed, since the repository keeps no binary
    # fixtures. Just over the limit, so a missing check would decode it.
    side = 4097
    assert side * side > MAX_IMAGE_PIXELS
    cairo.ImageSurface(cairo.FORMAT_ARGB32, side, side).write_to_png(
        str(file_uploads / "44c71706.png")
    )

    shape = image_shape(Size(4, 3))

    assert load_pixbuf(shape, str(tmp_path), {}) is None


def test_finalize_image_draws_a_webp_upload(tmp_path: Path) -> None:
    """The whiteboard accepts webp, so a pasted webp has to draw like any other.

    Decoding it relies on the webp loader for gdk-pixbuf, which the package
    declares as a dependency.
    """
    file_uploads = tmp_path / "file-uploads"
    file_uploads.mkdir()
    # Written rather than committed, since the repository keeps no binary
    # fixtures. The webp encoder is lossy, so the colour is compared with a
    # tolerance below.
    upload = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 16, 16)
    upload.fill(0xFF0000FF)
    upload.savev(str(file_uploads / "44c71706.webp"), "webp", ["quality"], ["100"])

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10)
    shape = ImageShape()
    shape.src = "/bigbluebutton/fileUpload/meeting-id/44c71706.webp"
    shape.size = Size(10, 10)

    finalize_image(cairo.Context(surface), "shape:test", shape, str(tmp_path), {})
    surface.flush()

    centre = 5 * surface.get_stride() + 5 * 4
    (pixel,) = struct.unpack_from("=I", bytes(surface.get_data()), centre)
    alpha, red, green, blue = pixel.to_bytes(4, "big")
    assert alpha == 0xFF, "expected an opaque pixel"
    assert red >= 0xF0, f"expected red, got {pixel:08x}"
    assert green <= 0x10 and blue <= 0x10, f"expected red, got {pixel:08x}"


def write_colour_png(
    directory: Path, name: str, colour: int, width: int = 2, height: int = 2
) -> Path:
    uploads = directory / "file-uploads"
    uploads.mkdir(exist_ok=True)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
    pixbuf.fill(colour)
    pixbuf.savev(str(uploads / name), "png", [], [])
    return uploads / name


def make_renderer(directory: Path) -> TldrawRenderer[cairo.ImageSurface]:
    size = Size(20, 20)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 20, 20)
    transform = Transform(Size(0, 0), 1, size, Position(0, 0), 1, size)
    renderer = TldrawRenderer(
        cairo.Context(surface), str(directory), transform, Version("4.1.0")
    )
    show_presentation(renderer, "deck")
    return renderer


def show_presentation(
    renderer: TldrawRenderer[cairo.ImageSurface], presentation: str
) -> None:
    renderer.update(
        {
            "name": "presentation",
            "presentation": presentation,
            "pod_id": "DEFAULT_PRESENTATION_POD",
        }
    )


def show_slide(renderer: TldrawRenderer[cairo.ImageSurface], slide: int) -> None:
    renderer.update(
        {"name": "slide", "slide": slide, "pod_id": "DEFAULT_PRESENTATION_POD"}
    )


def add_shape(
    renderer: TldrawRenderer[cairo.ImageSurface], shape_id: str, data: ShapeData
) -> None:
    renderer.update(
        {
            "name": "tldraw.add_shape",
            "id": shape_id,
            "presentation": "deck",
            "slide": 0,
            "user_id": "presenter",
            "data": data,
        }
    )


def add_image(
    renderer: TldrawRenderer[cairo.ImageSurface], shape_id: str, filename: str
) -> None:
    add_shape(
        renderer,
        shape_id,
        {
            "type": "image",
            "props": {"w": 10, "h": 10},
            "meta": {"bbbImageSrc": f"/uploads/{filename}"},
        },
    )
    renderer.finalize_frame(renderer.transform)


def delete_shape(renderer: TldrawRenderer[cairo.ImageSurface], shape_id: str) -> None:
    renderer.update(
        {
            "name": "tldraw.delete_shape",
            "id": shape_id,
            "presentation": "deck",
            "slide": 0,
            "user_id": "presenter",
        }
    )


@pytest.fixture
def renderer_with_image(tmp_path: Path) -> TldrawRenderer[cairo.ImageSurface]:
    write_colour_png(tmp_path, "red.png", 0xFF0000FF)
    renderer = make_renderer(tmp_path)
    add_image(renderer, "shape:first", "red.png")
    assert set(renderer.image_cache) == {"red.png"}
    return renderer


def test_deleting_the_last_image_releases_its_file(
    renderer_with_image: TldrawRenderer[cairo.ImageSurface],
) -> None:
    delete_shape(renderer_with_image, "shape:first")

    assert not renderer_with_image.image_cache


def test_deleting_one_of_two_images_keeps_the_shared_file(
    renderer_with_image: TldrawRenderer[cairo.ImageSurface],
) -> None:
    add_image(renderer_with_image, "shape:second", "red.png")
    delete_shape(renderer_with_image, "shape:first")

    assert set(renderer_with_image.image_cache) == {"red.png"}


def test_changing_slides_releases_cached_images(
    renderer_with_image: TldrawRenderer[cairo.ImageSurface],
) -> None:
    renderer_with_image.ensure_shape_structure("deck", 1)
    show_slide(renderer_with_image, 1)

    assert not renderer_with_image.image_cache


def test_changing_to_a_slide_without_shapes_releases_cached_images(
    renderer_with_image: TldrawRenderer[cairo.ImageSurface],
) -> None:
    show_slide(renderer_with_image, 2)
    assert not renderer_with_image.finalize_frame(renderer_with_image.transform)

    assert not renderer_with_image.image_cache


def test_changing_presentations_releases_cached_images(
    renderer_with_image: TldrawRenderer[cairo.ImageSurface],
) -> None:
    show_presentation(renderer_with_image, "new deck")

    assert not renderer_with_image.image_cache


def test_moving_or_resizing_an_image_reuses_the_decode_but_a_new_source_is_drawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_colour_png(tmp_path, "red.png", 0xFF0000FF)
    write_colour_png(tmp_path, "blue.png", 0x0000FFFF)
    files_read: list[str] = []
    original_read = image.read_pixbuf

    def counted_read(filepath: str) -> GdkPixbuf.Pixbuf | None:
        files_read.append(Path(filepath).name)
        return original_read(filepath)

    monkeypatch.setattr(image, "read_pixbuf", counted_read)
    renderer = make_renderer(tmp_path)
    add_image(renderer, "shape:first", "red.png")
    add_shape(renderer, "shape:first", {"x": 2, "props": {"w": 12, "h": 12}})
    renderer.finalize_frame(renderer.transform)
    assert files_read == ["red.png"]

    add_shape(renderer, "shape:first", {"meta": {"bbbImageSrc": "/uploads/blue.png"}})
    renderer.finalize_frame(renderer.transform)
    renderer.render()
    surface = renderer.ctx.get_target()
    surface.flush()
    sample = 5 * surface.get_stride() + 7 * 4
    assert struct.unpack_from("=I", surface.get_data(), sample) == (0xFF0000FF,)
    assert files_read == ["red.png", "blue.png"]
    assert set(renderer.image_cache) == {"blue.png"}


@pytest.mark.parametrize(("width", "height"), [(32768, 10), (10, 32768)])
def test_image_over_the_side_limit_is_skipped_before_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int, height: int
) -> None:
    upload = write_colour_png(tmp_path, "wide.png", 0xFF0000FF, width, height)

    def unexpected_decode(filepath: str) -> None:
        pytest.fail(f"unexpected image decode: {filepath}")

    monkeypatch.setattr(GdkPixbuf.Pixbuf, "new_from_file", unexpected_decode)
    assert read_pixbuf(str(upload)) is None


def test_image_at_the_side_limit_is_accepted(tmp_path: Path) -> None:
    upload = write_colour_png(tmp_path, "wide.png", 0xFF0000FF, width=32767, height=10)

    pixbuf = read_pixbuf(str(upload))

    assert pixbuf is not None
    assert (pixbuf.get_width(), pixbuf.get_height()) == (32767, 10)


def test_renderer_skips_image_over_the_side_limit(tmp_path: Path) -> None:
    write_colour_png(tmp_path, "wide.png", 0xFF0000FF, width=32768, height=10)
    renderer = make_renderer(tmp_path)

    add_image(renderer, "shape:wide", "wide.png")
    renderer.render()

    surface = renderer.ctx.get_target()
    surface.flush()
    assert not any(surface.get_data())


def test_jpeg_embedded_orientation_rotates_dimensions_and_pixels(
    tmp_path: Path,
) -> None:
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 40, 20)
    pixbuf.new_subpixbuf(0, 0, 20, 20).fill(0xFF0000FF)
    pixbuf.new_subpixbuf(20, 0, 20, 20).fill(0x0000FFFF)
    _, jpeg = pixbuf.save_to_bufferv("jpeg", ["quality"], ["100"])
    # EXIF orientation 6 (90 degrees clockwise), encoded in a big-endian TIFF IFD.
    exif = b"Exif\0\0MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, 6, 0, 0)
    upload = tmp_path / "oriented.jpg"
    upload.write_bytes(
        jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + jpeg[2:]
    )

    oriented = read_pixbuf(str(upload))

    assert oriented is not None
    assert (oriented.get_width(), oriented.get_height()) == (20, 40)
    pixels = oriented.get_pixels()
    top = 8 * oriented.get_rowstride() + 10 * oriented.get_n_channels()
    bottom = 32 * oriented.get_rowstride() + 10 * oriented.get_n_channels()
    assert pixels[top] > 0xF0 and pixels[top + 2] < 0x10
    assert pixels[bottom] < 0x10 and pixels[bottom + 2] > 0xF0


def test_failed_orientation_is_reported_and_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    upload = write_colour_png(tmp_path, "red.png", 0xFF0000FF)
    monkeypatch.setattr(
        GdkPixbuf.Pixbuf, "apply_embedded_orientation", lambda self: None
    )

    assert read_pixbuf(str(upload)) is None
    assert "failed to apply embedded orientation" in capsys.readouterr().out
