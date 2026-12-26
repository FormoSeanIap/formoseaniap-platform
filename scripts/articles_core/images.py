"""Read an article image's size from its file header, with the standard library only.

Article images get width and height attributes so the browser saves their
space before they load. Without them, lazy images that load while a reader
jumps to a section push the heading further down the page.

Only PNG and JPEG are read, the two formats the articles use. The size is
``None`` when the file is another format or is broken, and also when its
EXIF metadata can make a browser draw it at a size other than its pixels: a
quarter turn (orientation 5-8 swaps width and height) or a resolution other
than 72 dpi (browsers that follow the HTML standard's density correction
scale the image). Those images keep sizing themselves when they load.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_START = b"\xff\xd8"
JPEG_EXIF_HEADER = b"Exif\x00\x00"
JPEG_APP1 = 0xE1
# Start-of-frame markers carry the image size: C0-CF, except C4 (DHT), C8 (JPG) and CC (DAC).
JPEG_FRAME_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Markers with no length field after them: TEM, RST0-RST7 and SOI.
JPEG_STANDALONE_MARKERS = frozenset({0x01, *range(0xD0, 0xD9)})
# End of image, or start of scan: either one before a frame header means no size.
JPEG_STOP_MARKERS = frozenset({0xD9, 0xDA})

EXIF_ORIENTATION = 0x0112
EXIF_X_RESOLUTION = 0x011A
EXIF_Y_RESOLUTION = 0x011B
EXIF_RESOLUTION_UNIT = 0x0128
EXIF_SHORT = 3
EXIF_RATIONAL = 5
EXIF_UNIT_INCH = 2
# Orientations 1-4 keep width and height in place (as stored, mirrored or turned half way).
EXIF_UPRIGHT_ORIENTATIONS = frozenset({1, 2, 3, 4})
# The resolution at which browsers draw one image pixel as one CSS pixel.
EXIF_NATURAL_DPI = 72


def read_image_size(path: Path) -> tuple[int, int] | None:
    """Return ``(width, height)`` in pixels when a browser draws the image at that size."""
    try:
        with path.open("rb") as handle:
            signature = handle.read(len(PNG_SIGNATURE))
            if signature == PNG_SIGNATURE:
                return _png_size(handle)
            if signature.startswith(JPEG_START):
                handle.seek(len(JPEG_START))
                return _jpeg_size(handle)
    except (OSError, struct.error):
        return None
    return None


def _png_size(handle: BinaryIO) -> tuple[int, int] | None:
    size = None
    while True:
        length, chunk_type = struct.unpack(">I4s", handle.read(8))
        if chunk_type == b"IHDR":
            width, height = struct.unpack(">II", handle.read(8))
            size = _positive_size(width, height)
            handle.seek(length - 8, 1)
        elif chunk_type == b"eXIf":
            if not _exif_keeps_size(handle.read(length)):
                return None
        elif chunk_type == b"IEND":
            return size
        else:
            handle.seek(length, 1)
        handle.seek(4, 1)  # chunk CRC


def _jpeg_size(handle: BinaryIO) -> tuple[int, int] | None:
    while True:
        if handle.read(1) != b"\xff":
            return None
        marker = handle.read(1)
        while marker == b"\xff":  # fill bytes may pad a marker
            marker = handle.read(1)
        if not marker or marker[0] in JPEG_STOP_MARKERS:
            return None
        if marker[0] in JPEG_STANDALONE_MARKERS:
            continue
        (segment_length,) = struct.unpack(">H", handle.read(2))
        payload_length = segment_length - 2
        if payload_length < 0:
            return None
        if marker[0] in JPEG_FRAME_MARKERS:
            _precision, height, width = struct.unpack(">BHH", handle.read(5))
            return _positive_size(width, height)
        if marker[0] == JPEG_APP1:
            payload = handle.read(payload_length)
            if payload.startswith(JPEG_EXIF_HEADER) and not _exif_keeps_size(
                payload[len(JPEG_EXIF_HEADER):]
            ):
                return None
        else:
            handle.seek(payload_length, 1)


def _exif_keeps_size(tiff: bytes) -> bool:
    """Whether EXIF metadata (a TIFF structure) leaves the drawn size at the pixel size."""
    byte_order = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if byte_order is None:
        return False
    try:
        tags = _first_ifd_tags(tiff, byte_order)
    except struct.error:
        return False

    if tags.get(EXIF_ORIENTATION, 1) not in EXIF_UPRIGHT_ORIENTATIONS:
        return False
    natural_resolution = tags.get(EXIF_RESOLUTION_UNIT, EXIF_UNIT_INCH) == EXIF_UNIT_INCH
    for tag in (EXIF_X_RESOLUTION, EXIF_Y_RESOLUTION):
        if tag in tags and not (natural_resolution and tags[tag] == EXIF_NATURAL_DPI):
            return False
    return True


def _first_ifd_tags(tiff: bytes, byte_order: str) -> dict[int, float | int | None]:
    """Read the SHORT and RATIONAL values of the first image directory."""
    (directory,) = struct.unpack_from(byte_order + "I", tiff, 4)
    (count,) = struct.unpack_from(byte_order + "H", tiff, directory)
    tags: dict[int, float | int | None] = {}
    for index in range(count):
        entry = directory + 2 + index * 12
        tag, field_type = struct.unpack_from(byte_order + "HH", tiff, entry)
        value_field = entry + 8
        if field_type == EXIF_SHORT:
            # A value that fits in the 4-byte field sits at its start, in either byte order.
            (tags[tag],) = struct.unpack_from(byte_order + "H", tiff, value_field)
        elif field_type == EXIF_RATIONAL:
            (offset,) = struct.unpack_from(byte_order + "I", tiff, value_field)
            numerator, denominator = struct.unpack_from(byte_order + "II", tiff, offset)
            tags[tag] = numerator / denominator if denominator else None
    return tags


def _positive_size(width: int, height: int) -> tuple[int, int] | None:
    return (width, height) if width > 0 and height > 0 else None
