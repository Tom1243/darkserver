"""Development-time, lossless codecs and inspectors for Dark Eden visual assets.

The client repository's SpriteLib and tools/engine/sprite are the format
references. These codecs preserve serialized row words, nested counts, index
offsets, flags and trailing bytes. Raster previews are derived views; the raw
models remain the authoritative editable representation.
"""

from __future__ import annotations

import hashlib
import os
import struct
import time
from functools import lru_cache
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import Counter
from pathlib import Path
from typing import Any


class VisualFormatError(ValueError):
    """A visual resource cannot be safely parsed or encoded."""


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise VisualFormatError(f"truncated visual resource at byte {self.pos}; need {size} bytes")
        out = self.data[self.pos:self.pos + size]
        self.pos += size
        return out

    def unpack(self, fmt: str) -> tuple[int, ...]:
        try:
            return struct.unpack(fmt, self.take(struct.calcsize(fmt)))
        except struct.error as exc:
            raise VisualFormatError(f"invalid visual resource at byte {self.pos}: {exc}") from exc


def _check_rows(width: int, height: int, rows: list[list[int]]) -> None:
    if width > 8192 or height > 8192 or width * height > 16_777_216:
        raise VisualFormatError(f"unreasonable sprite dimensions {width}x{height}")
    if len(rows) != height:
        raise VisualFormatError(f"sprite has {len(rows)} rows but height is {height}")
    for y, row in enumerate(rows):
        if len(row) > 65535:
            raise VisualFormatError(f"sprite row {y} contains more than 65535 words")
        if any(int(word) < 0 or int(word) > 65535 for word in row):
            raise VisualFormatError(f"sprite row {y} contains a value outside uint16")


def _decode_rows(data: bytes, pos: int, height: int) -> tuple[list[list[int]], int]:
    r = _Reader(data)
    r.pos = pos
    rows = []
    for _ in range(height):
        (word_count,) = r.unpack("<H")
        rows.append(list(r.unpack("<" + "H" * word_count)) if word_count else [])
    return rows, r.pos


def _parse_runs(words: list[int], mode: str) -> tuple[int, int, bool]:
    """Return segment count, serialized opaque pixel count and parse status."""
    if not words:
        return 0, 0, False
    segment_count = words[0]
    pos = 1
    opaque = 0
    if mode == "shadow":
        if len(words) != 1 + segment_count * 2:
            return segment_count, 0, False
        return segment_count, sum(words[pos + i * 2 + 1] for i in range(segment_count)), True
    for _ in range(segment_count):
        if pos + 2 > len(words):
            return segment_count, opaque, False
        _transparent, color_count = words[pos:pos + 2]
        pos += 2
        if mode == "indexed":
            index_count = color_count
            if pos + index_count + 1 > len(words):
                return segment_count, opaque, False
            pos += index_count
            direct_count = words[pos]
            pos += 1
            if pos + direct_count > len(words):
                return segment_count, opaque, False
            pos += direct_count
            opaque += index_count + direct_count
        else:
            take = color_count * (2 if mode == "alpha" else 1)
            if pos + take > len(words):
                return segment_count, opaque, False
            pos += take
            opaque += color_count
    return segment_count, opaque, pos == len(words)


def decode_sprite_pack(data: bytes, variant: str = "spk") -> dict[str, Any]:
    """Decode sequential SPK, indexed ISPK, alpha ASPK, or shadow SSPK records."""
    variant = variant.lower().lstrip(".")
    if variant not in {"spk", "ispk", "aspk", "sspk"}:
        raise VisualFormatError(f"unsupported sprite pack variant {variant}")
    r = _Reader(data)
    (count,) = r.unpack("<H")
    if count > (len(data) - 2) // 4:
        raise VisualFormatError(f"sprite count {count} cannot fit in resource")
    sprites = []
    mode = {"spk": "rgb565", "ispk": "indexed", "aspk": "alpha", "sspk": "shadow"}[variant]
    for sprite_id in range(count):
        start = r.pos
        width, height = r.unpack("<HH")
        if width > 8192 or height > 8192 or width * height > 16_777_216:
            raise VisualFormatError(f"sprite {sprite_id} has unreasonable dimensions {width}x{height}")
        rows, r.pos = _decode_rows(data, r.pos, height)
        _check_rows(width, height, rows)
        row_summaries = [_parse_runs(row, {"aspk": "alpha", "ispk": "indexed", "sspk": "shadow"}.get(variant, "plain"))
                         for row in rows]
        sprites.append({"id": sprite_id, "width": width, "height": height, "rows": rows,
                        "offset": start, "row_parse_status": "verified" if all(x[2] for x in row_summaries) else "unresolved",
                        "segment_count": sum(x[0] for x in row_summaries),
                        "opaque_pixels": sum(x[1] for x in row_summaries)})
    return {"format": f"darkeden-{variant}", "version": 1, "pixel_encoding": mode,
            "sprites": sprites, "trailing_bytes": data[r.pos:]}


def encode_sprite_pack(doc: dict[str, Any]) -> bytes:
    fmt = str(doc.get("format", ""))
    variant = fmt.removeprefix("darkeden-")
    if variant not in {"spk", "ispk", "aspk", "sspk"} or doc.get("version") != 1:
        raise VisualFormatError(f"unsupported sprite pack source format {fmt!r}")
    sprites = doc["sprites"]
    if len(sprites) > 65535:
        raise VisualFormatError("sprite pack exceeds uint16 sprite count")
    out = bytearray(struct.pack("<H", len(sprites)))
    gaps = doc.get("record_gaps")
    if gaps is not None and len(gaps) != max(0, len(sprites) - 1):
        raise VisualFormatError("indexed sprite pack must have one preserved gap between each adjacent record")
    for expected_id, sprite in enumerate(sprites):
        if int(sprite.get("id", expected_id)) != expected_id:
            raise VisualFormatError("sprite identifiers must remain their original sequential pack slots")
        width, height = int(sprite["width"]), int(sprite["height"])
        rows = [[int(v) for v in row] for row in sprite["rows"]]
        _check_rows(width, height, rows)
        out.extend(struct.pack("<HH", width, height))
        for row in rows:
            out.extend(struct.pack("<H", len(row)))
            if row:
                out.extend(struct.pack("<" + "H" * len(row), *row))
        if gaps is not None and expected_id < len(sprites) - 1:
            out.extend(bytes(gaps[expected_id]))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def _palette_sprite_row_status(row: bytes, width: int, alpha: bool) -> tuple[bool, int, int]:
    """Inspect the runtime's byte RLE without changing its serialized bytes."""
    if not row:
        return False, 0, 0
    segments = row[0]
    pos = 1
    covered = opaque = 0
    for _ in range(segments):
        if pos + 2 > len(row):
            return False, covered, opaque
        transparent, count = row[pos:pos + 2]
        pos += 2
        if transparent == 0 and count == 0:
            return False, covered, opaque
        covered += transparent + count
        payload_size = count * (2 if alpha else 1)
        if pos + payload_size > len(row):
            return False, covered, opaque
        pos += payload_size
        opaque += count
    return pos == len(row) and covered <= width, covered, opaque


def decode_palette_sprite_pack(data: bytes, *, alpha: bool) -> dict[str, Any]:
    """Decode CSpritePal/CAlphaSpritePal pack records and retain every row byte."""
    r = _Reader(data)
    (count,) = r.unpack("<H")
    sprites = []
    for sprite_id in range(count):
        start = r.pos
        (size, width, height) = r.unpack("<IHH")
        if width > 8192 or height > 8192 or width * height > 16_777_216:
            raise VisualFormatError(f"palette sprite {sprite_id} has unreasonable dimensions {width}x{height}")
        if size > len(data) - r.pos - height * 2:
            raise VisualFormatError(f"palette sprite {sprite_id} data and row table exceed resource bounds")
        pixels = r.take(size)
        row_lengths = list(r.unpack("<" + "H" * height)) if height else []
        if sum(row_lengths) != size:
            raise VisualFormatError(f"palette sprite {sprite_id} row lengths do not total its declared data size")
        rows = []
        row_pos = 0
        segment_count = 0
        for row_length in row_lengths:
            row = pixels[row_pos:row_pos + row_length]
            rows.append(row)
            segment_count += row[0] if row else 0
            row_pos += row_length
        row_status = [_palette_sprite_row_status(row, width, alpha) for row in rows]
        sprites.append({"id": sprite_id, "width": width, "height": height, "size": size,
                        "pixels": pixels, "row_lengths": row_lengths, "offset": start,
                        "row_parse_status": "verified" if all(x[0] for x in row_status) else "unresolved",
                        "segment_count": segment_count,
                        "opaque_pixels": sum(x[2] for x in row_status)})
    return {"format": "darkeden-palasp" if alpha else "darkeden-palspk", "version": 1,
            "pixel_encoding": "palette_alpha_index" if alpha else "palette_index",
            "sprites": sprites, "trailing_bytes": data[r.pos:]}


def encode_palette_sprite_pack(doc: dict[str, Any]) -> bytes:
    fmt = str(doc.get("format", ""))
    if fmt not in {"darkeden-palspk", "darkeden-palasp"} or doc.get("version") != 1:
        raise VisualFormatError(f"unsupported palette sprite source format {fmt!r}")
    if len(doc["sprites"]) > 65535:
        raise VisualFormatError("palette sprite pack exceeds uint16 sprite count")
    out = bytearray(struct.pack("<H", len(doc["sprites"])))
    for expected_id, sprite in enumerate(doc["sprites"]):
        if int(sprite.get("id", expected_id)) != expected_id:
            raise VisualFormatError("palette sprite identifiers must retain their original order")
        width, height = int(sprite["width"]), int(sprite["height"])
        if width < 0 or height < 0 or width > 8192 or height > 8192 or width * height > 16_777_216:
            raise VisualFormatError(f"palette sprite {expected_id} has unreasonable dimensions {width}x{height}")
        try:
            pixels = (bytes(sprite["pixels"]) if isinstance(sprite.get("pixels"), (bytes, bytearray))
                      else bytes.fromhex(str(sprite["pixels_hex"])))
        except (KeyError, ValueError) as exc:
            raise VisualFormatError(f"palette sprite {expected_id} pixel data is not valid bytes or hex") from exc
        row_lengths = [int(value) for value in sprite["row_lengths"]]
        if len(row_lengths) != height or any(value < 0 or value > 65535 for value in row_lengths):
            raise VisualFormatError(f"palette sprite {expected_id} row table does not match its height")
        if sum(row_lengths) != len(pixels):
            raise VisualFormatError(f"palette sprite {expected_id} row lengths do not total pixel data size")
        if len(pixels) > 0xFFFFFFFF:
            raise VisualFormatError("palette sprite data exceeds uint32 size")
        out.extend(struct.pack("<IHH", len(pixels), width, height))
        out.extend(pixels)
        if row_lengths:
            out.extend(struct.pack("<" + "H" * len(row_lengths), *row_lengths))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_offset_index(data: bytes, variant: str = "spki") -> dict[str, Any]:
    variant = variant.lower().lstrip(".")
    if variant not in {"spki", "ispki", "aspki", "sspki", "cfpki", "efpki", "afpki"}:
        raise VisualFormatError(f"unsupported visual index variant {variant}")
    # Some client writers wrap the usual uint16 count + uint32 offsets in an
    # 11-byte envelope. Accept it only when both length fields, tag bytes, and
    # inner index length agree exactly. The original envelope is retained.
    if len(data) >= 11 and data[2:6] == b"\x00\x00\x01\x01" and data[10:11] == b"\x01":
        payload_length = struct.unpack_from("<H", data, 0)[0]
        payload_length_32 = struct.unpack_from("<I", data, 6)[0]
        if payload_length == payload_length_32 == len(data) - 11:
            inner = data[11:]
            if not inner and payload_length == 0:
                return {"format": f"darkeden-{variant}", "version": 1, "offsets": [],
                        "trailing_bytes": b"", "container_header": data[:11]}
            doc = decode_offset_index(inner, variant)
            doc["container_header"] = data[:11]
            return doc
    r = _Reader(data)
    (count,) = r.unpack("<H")
    if count > (len(data) - 2) // 4:
        raise VisualFormatError(f"index count {count} cannot fit in resource")
    offsets = list(r.unpack("<" + "I" * count)) if count else []
    return {"format": f"darkeden-{variant}", "version": 1, "offsets": offsets,
            "trailing_bytes": data[r.pos:]}


def encode_offset_index(doc: dict[str, Any]) -> bytes:
    fmt = str(doc.get("format", ""))
    if fmt not in {"darkeden-spki", "darkeden-ispki", "darkeden-aspki", "darkeden-sspki", "darkeden-cfpki", "darkeden-efpki", "darkeden-afpki"} or doc.get("version") != 1:
        raise VisualFormatError(f"unsupported index source format {fmt!r}")
    offsets = [int(offset) for offset in doc["offsets"]]
    if len(offsets) > 65535 or any(offset < 0 or offset > 0xFFFFFFFF for offset in offsets):
        raise VisualFormatError("invalid visual index offset list")
    out = bytearray(struct.pack("<H", len(offsets)))
    if offsets:
        out.extend(struct.pack("<" + "I" * len(offsets), *offsets))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    header = doc.get("container_header")
    if header is not None:
        header = bytes(header)
        if len(header) != 11 or header[2:6] != b"\x00\x00\x01\x01" or header[10:11] != b"\x01":
            raise VisualFormatError("invalid preserved visual index envelope")
        declared = struct.unpack_from("<H", header, 0)[0]
        declared_32 = struct.unpack_from("<I", header, 6)[0]
        if declared != declared_32 or declared not in ({0, len(out)} if not offsets and not out[2:] else {len(out)}):
            raise VisualFormatError("visual index envelope length does not match encoded payload")
        return header + bytes(out) if offsets or out[2:] else header
    return bytes(out)


def decode_indexed_sprite_pack(data: bytes, variant: str, offsets: list[int]) -> dict[str, Any]:
    """Decode records from authoritative sidecar offsets and preserve opaque gaps."""
    variant = variant.lower().lstrip(".")
    if variant not in {"spk", "ispk", "aspk", "sspk"}:
        raise VisualFormatError(f"unsupported sprite pack variant {variant}")
    r = _Reader(data)
    (count,) = r.unpack("<H")
    if count != len(offsets):
        raise VisualFormatError(f"index has {len(offsets)} offsets but pack declares {count} records")
    if count and (offsets[0] != 2 or any(a >= b for a, b in zip(offsets, offsets[1:]))):
        raise VisualFormatError("sprite index offsets must start at byte 2 and increase strictly")
    if any(offset < 2 or offset >= len(data) for offset in offsets):
        raise VisualFormatError("sprite index offset is outside the packed resource")
    mode = {"spk": "rgb565", "ispk": "indexed", "aspk": "alpha", "sspk": "shadow"}[variant]
    sprites, gaps = [], []
    row_mode = {"aspk": "alpha", "ispk": "indexed", "sspk": "shadow"}.get(variant, "plain")
    for sprite_id, start in enumerate(offsets):
        limit = offsets[sprite_id + 1] if sprite_id + 1 < count else len(data)
        r.pos = start
        width, height = r.unpack("<HH")
        if width > 8192 or height > 8192 or width * height > 16_777_216:
            raise VisualFormatError(f"sprite {sprite_id} has unreasonable dimensions {width}x{height}")
        rows, end = _decode_rows(data[:limit], r.pos, height)
        _check_rows(width, height, rows)
        row_summaries = [_parse_runs(row, row_mode) for row in rows]
        if end > limit:
            raise VisualFormatError(f"sprite {sprite_id} record overlaps the next indexed offset")
        sprites.append({"id": sprite_id, "width": width, "height": height, "rows": rows,
                        "offset": start, "row_parse_status": "verified" if all(x[2] for x in row_summaries) else "unresolved",
                        "segment_count": sum(x[0] for x in row_summaries),
                        "opaque_pixels": sum(x[1] for x in row_summaries)})
        if sprite_id + 1 < count:
            gaps.append(data[end:limit])
        else:
            trailing = data[end:]
    return {"format": f"darkeden-{variant}", "version": 1, "pixel_encoding": mode,
            "sprites": sprites, "record_gaps": gaps, "trailing_bytes": trailing if count else data[2:]}


def decode_sprite_record(pack_path: Path, index_path: Path, sprite_id: int) -> dict[str, Any]:
    """Decode one indexed sprite without expanding an entire large pack.

    This uses the existing sidecar-offset and row codecs, seeking only to the
    selected record. It is intended for interactive viewers of Tile and
    ImageObject packs where decoding every unrelated image would be wasteful.
    """
    pack_path, index_path = Path(pack_path), Path(index_path)
    variant = pack_path.suffix.casefold().lstrip(".")
    if variant not in {"spk", "ispk", "aspk", "sspk"}:
        raise VisualFormatError(f"unsupported indexed sprite pack {pack_path.suffix}")
    index_suffix = _index_variant_for_pack(pack_path.suffix)
    if not index_suffix or index_path.suffix.casefold() != index_suffix:
        raise VisualFormatError(f"index extension {index_path.suffix} does not match {pack_path.suffix}")
    index_doc = decode_offset_index(index_path.read_bytes(), index_path.suffix[1:])
    offsets = index_doc["offsets"]
    size = pack_path.stat().st_size
    if not 0 <= int(sprite_id) < len(offsets):
        raise VisualFormatError(f"sprite ID {sprite_id} is outside indexed pack ({len(offsets)} records)")
    sprite_id = int(sprite_id)
    start = int(offsets[sprite_id])
    limit = int(offsets[sprite_id + 1]) if sprite_id + 1 < len(offsets) else size
    with pack_path.open("rb") as stream:
        count_raw = stream.read(2)
        if len(count_raw) != 2:
            raise VisualFormatError("sprite pack has no complete record count")
        count = int.from_bytes(count_raw, "little")
        if count != len(offsets):
            raise VisualFormatError(f"index has {len(offsets)} offsets but pack declares {count} records")
        if start < 2 or start >= limit or limit > size:
            raise VisualFormatError(f"sprite {sprite_id} index range is outside the pack")
        stream.seek(start)
        record = stream.read(limit - start)
    r = _Reader(record)
    width, height = r.unpack("<HH")
    if width > 8192 or height > 8192 or width * height > 16_777_216:
        raise VisualFormatError(f"sprite {sprite_id} has unreasonable dimensions {width}x{height}")
    rows, end = _decode_rows(record, r.pos, height)
    _check_rows(width, height, rows)
    row_mode = {"aspk": "alpha", "ispk": "indexed", "sspk": "shadow"}.get(variant, "plain")
    row_summaries = [_parse_runs(row, row_mode) for row in rows]
    if end > len(record):
        raise VisualFormatError(f"sprite {sprite_id} row data overlaps the next indexed record")
    return {"id": sprite_id, "width": width, "height": height, "rows": rows,
            "offset": start, "row_parse_status": "verified" if all(x[2] for x in row_summaries) else "unresolved",
            "segment_count": sum(x[0] for x in row_summaries),
            "opaque_pixels": sum(x[1] for x in row_summaries)}


def rasterize_rgb565_sprite(sprite: dict[str, Any], transparent_color: int = 0) -> bytes:
    """Convert a decoded RGB565 SPK record's RLE rows to top-down RGBA bytes.

    Pixel and color-key behavior matches the shared legacy client viewer
    implementation. This is a derived preview only; the raw sprite rows
    remain the authoritative editable representation.
    """
    width, height = int(sprite["width"]), int(sprite["height"])
    if width < 0 or height < 0 or width * height > 16_777_216:
        raise VisualFormatError(f"unreasonable sprite dimensions {width}x{height}")
    rows = sprite.get("rows", [])
    _check_rows(width, height, rows)
    output = bytearray(width * height * 4)
    for y, row in enumerate(rows):
        if not row:
            continue
        if not _parse_runs(row, "plain")[2]:
            raise VisualFormatError(f"sprite row {y} has an invalid RGB565 RLE record")
        segments, cursor, x = int(row[0]), 1, 0
        for _ in range(segments):
            if cursor + 2 > len(row):
                raise VisualFormatError(f"sprite row {y} has a truncated RLE segment")
            transparent, color_count = int(row[cursor]), int(row[cursor + 1])
            cursor += 2
            x += transparent
            if cursor + color_count > len(row):
                raise VisualFormatError(f"sprite row {y} has truncated RGB565 pixels")
            for value in row[cursor:cursor + color_count]:
                if x >= width:
                    break
                color = int(value)
                offset = (y * width + x) * 4
                output[offset] = ((color >> 11) & 0x1F) * 255 // 31
                output[offset + 1] = ((color >> 5) & 0x3F) * 255 // 63
                output[offset + 2] = (color & 0x1F) * 255 // 31
                output[offset + 3] = 0 if color == transparent_color else 255
                x += 1
            cursor += color_count
    return bytes(output)


def rasterize_shadow_sprite(sprite: dict[str, Any], color: tuple[int, int, int, int] = (0, 0, 0, 112)) -> bytes:
    """Rasterize an SSPK shadow mask as a translucent overlay.

    SSPK rows contain a segment count followed by (transparent pixels,
    shadow pixels) byte pairs. They do not contain RGB565 colors. Keeping this
    path separate prevents valid shadow rows from being misread as RGB565 RLE.
    The raw shadow representation remains unchanged; ``color`` only controls
    the editor preview.
    """
    width, height = int(sprite["width"]), int(sprite["height"])
    if width < 0 or height < 0 or width * height > 16_777_216:
        raise VisualFormatError(f"unreasonable sprite dimensions {width}x{height}")
    rows = sprite.get("rows", [])
    _check_rows(width, height, rows)
    if any(not _parse_runs(row, "shadow")[2] for row in rows):
        raise VisualFormatError("shadow sprite contains an invalid SSPK RLE row")
    if len(color) != 4 or any(not 0 <= int(channel) <= 255 for channel in color):
        raise VisualFormatError("shadow preview color must contain four byte channels")
    output = bytearray(width * height * 4)
    for y, row in enumerate(rows):
        cursor = 1
        x = 0
        for _ in range(int(row[0])):
            x += int(row[cursor])
            count = int(row[cursor + 1])
            cursor += 2
            for _ in range(count):
                if x < width:
                    offset = (y * width + x) * 4
                    output[offset:offset + 4] = bytes(color)
                x += 1
    return bytes(output)


_CREATURE_COLOR_SEEDS = (
    (0, 0, 31), (0, 63, 0), (31, 0, 0), (0, 63, 63), (31, 0, 31), (31, 63, 0),
    (0, 0, 16), (0, 32, 0), (16, 0, 0), (0, 32, 32), (16, 0, 16), (16, 32, 0),
    (16, 63, 0), (16, 0, 31), (31, 32, 0), (0, 32, 31), (31, 0, 16), (0, 63, 16),
    (16, 63, 16), (16, 32, 31), (31, 32, 16), (16, 63, 31), (31, 32, 31),
    (31, 63, 16), (16, 32, 16), (24, 48, 24), (8, 16, 8), (30, 48, 18),
    (25, 30, 11), (21, 24, 11), (19, 30, 13), (21, 36, 11), (22, 32, 9),
)


@lru_cache(maxsize=1)
def creature_color_sets() -> tuple[tuple[int, ...], ...]:
    """Generate creature color gradients from the shared client C++ renderer."""
    sets = [[0] * 30 for _ in range(33 * 15)]

    def gradient(target: list[int], start: tuple[int, int, int], end: tuple[int, int, int]):
        steps = len(target)
        if steps <= 0:
            return
        divisor = steps - 1
        delta = tuple((end[i] - start[i]) / divisor for i in range(3)) if divisor else (0, 0, 0)
        color = [float(value) for value in start]
        for at in range(steps):
            r, g, b = (int(value) for value in color)
            target[at] = ((r & 31) << 11) | ((g & 63) << 5) | (b & 31)
            color = [color[i] + delta[i] for i in range(3)]

    for seed_id, seed in enumerate(_CREATURE_COLOR_SEEDS):
        for split in range(15, 0, -1):
            set_id = seed_id * 15 + (15 - split)
            if split == 15:
                left = [0] * split; gradient(left, (31, 63, 31), seed); sets[set_id][:split] = left
            else:
                base_color = sets[seed_id * 15][15 - split]
                base_rgb = ((base_color >> 11) & 31, (base_color >> 5) & 63, base_color & 31)
                left = [0] * split; gradient(left, base_rgb, seed)
                sets[set_id][:split] = left
            tail = [0] * (30 - split); gradient(tail, seed, (0, 0, 0))
            sets[set_id][split:] = tail
    return tuple(tuple(row) for row in sets)


def rasterize_indexed_sprite(sprite: dict[str, Any], color_set_ids: tuple[int, ...] = (0, 0)) -> bytes:
    """Rasterize an ISPK record using the client C++ indexed-color convention."""
    width, height = int(sprite["width"]), int(sprite["height"])
    if width < 0 or height < 0 or width * height > 16_777_216:
        raise VisualFormatError(f"unreasonable indexed sprite dimensions {width}x{height}")
    rows = sprite.get("rows", [])
    _check_rows(width, height, rows)
    palettes = creature_color_sets()
    if any(not 0 <= int(value) < len(palettes) for value in color_set_ids):
        raise VisualFormatError("creature colorset ID is outside the client color table")
    output = bytearray(width * height * 4)
    for y, row in enumerate(rows):
        if not row:
            continue
        if not _parse_runs(row, "indexed")[2]:
            raise VisualFormatError(f"sprite row {y} has an invalid indexed RLE record")
        segments, cursor, x = int(row[0]), 1, 0
        for _ in range(segments):
            x += int(row[cursor]); indexed_count = int(row[cursor + 1]); cursor += 2
            if x + indexed_count > width:
                raise VisualFormatError(f"indexed sprite row {y} exceeds its declared width")
            for value in row[cursor:cursor + indexed_count]:
                color_slot, gradation = (int(value) >> 8) & 0xFF, int(value) & 0xFF
                palette_id = int(color_set_ids[color_slot]) if color_slot < len(color_set_ids) else 0
                if not 0 <= palette_id < len(palettes) or gradation >= 30:
                    raise VisualFormatError(f"invalid creature color set {palette_id} or gradation {gradation}")
                color = palettes[palette_id][gradation]
                offset = (y * width + x) * 4
                output[offset:offset + 4] = bytes((((color >> 11) & 31) * 255 // 31,
                                                   ((color >> 5) & 63) * 255 // 63,
                                                   (color & 31) * 255 // 31, 255))
                x += 1
            cursor += indexed_count
            direct_count = int(row[cursor]); cursor += 1
            if x + direct_count > width:
                raise VisualFormatError(f"indexed sprite row {y} exceeds its declared width")
            for color in row[cursor:cursor + direct_count]:
                color = int(color); offset = (y * width + x) * 4
                output[offset:offset + 4] = bytes((((color >> 11) & 31) * 255 // 31,
                                                   ((color >> 5) & 63) * 255 // 63,
                                                   (color & 31) * 255 // 31, 0 if color == 0 else 255))
                x += 1
            cursor += direct_count
    return bytes(output)


def _check_nested_count(r: _Reader, remaining_bytes_per_entry: int, label: str) -> int:
    (count,) = r.unpack("<H")
    if count > (len(r.data) - r.pos) // remaining_bytes_per_entry:
        raise VisualFormatError(f"{label} count {count} cannot fit in resource")
    return count


def decode_creature_frame_pack(data: bytes) -> dict[str, Any]:
    """Decode client CCreatureFramePack: creature/action/direction/frame nesting."""
    r = _Reader(data)
    creature_count = _check_nested_count(r, 1, "creature")
    creatures = []
    record_offsets = []
    for creature_id in range(creature_count):
        record_offsets.append(r.pos)
        (action_count,) = r.unpack("<B")
        actions = []
        for action_id in range(action_count):
            (direction_count,) = r.unpack("<B")
            directions = []
            for direction_id in range(direction_count):
                frame_count = _check_nested_count(r, 6, "frame")
                frames = [dict(zip(("sprite_id", "x_offset", "y_offset"), r.unpack("<Hhh")))
                          for _ in range(frame_count)]
                directions.append({"id": direction_id, "frames": frames})
            actions.append({"id": action_id, "directions": directions})
        creatures.append({"id": creature_id, "actions": actions})
    return {"format": "darkeden-cfpk", "version": 1, "creatures": creatures,
            "record_offsets": record_offsets,
            "trailing_bytes": data[r.pos:]}


def encode_creature_frame_pack(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-cfpk" or doc.get("version") != 1:
        raise VisualFormatError("unsupported creature frame pack source format")
    creatures = doc["creatures"]
    if len(creatures) > 65535:
        raise VisualFormatError("too many creature frame entries")
    out = bytearray(struct.pack("<H", len(creatures)))
    for creature_id, creature in enumerate(creatures):
        if int(creature.get("id", creature_id)) != creature_id:
            raise VisualFormatError("creature frame identifiers must retain their original order")
        actions = creature["actions"]
        if len(actions) > 255:
            raise VisualFormatError("too many actions for uint8 frame-pack count")
        out.extend(struct.pack("<B", len(actions)))
        for action_id, action in enumerate(actions):
            if int(action.get("id", action_id)) != action_id:
                raise VisualFormatError("action identifiers must retain their original order")
            directions = action["directions"]
            if len(directions) > 255:
                raise VisualFormatError("too many directions for uint8 frame-pack count")
            out.extend(struct.pack("<B", len(directions)))
            for direction_id, direction in enumerate(directions):
                if int(direction.get("id", direction_id)) != direction_id:
                    raise VisualFormatError("direction identifiers must retain their original order")
                frames = direction["frames"]
                if len(frames) > 65535:
                    raise VisualFormatError("too many frames for uint16 frame count")
                out.extend(struct.pack("<H", len(frames)))
                for frame in frames:
                    out.extend(struct.pack("<Hhh", int(frame["sprite_id"]),
                                           int(frame["x_offset"]), int(frame["y_offset"])))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_effect_frame_pack(data: bytes) -> dict[str, Any]:
    """Decode direction-based effect frames, retaining the packed light flag byte."""
    r = _Reader(data)
    effect_count = _check_nested_count(r, 1, "effect")
    effects = []
    record_offsets = []
    for effect_id in range(effect_count):
        record_offsets.append(r.pos)
        (direction_count,) = r.unpack("<B")
        directions = []
        for direction_id in range(direction_count):
            frame_count = _check_nested_count(r, 7, "effect frame")
            frames = []
            for _ in range(frame_count):
                sprite_id, x_offset, y_offset, light_byte = r.unpack("<HhhB")
                frames.append({"sprite_id": sprite_id, "x_offset": x_offset, "y_offset": y_offset,
                               "light_byte": light_byte, "light": light_byte & 0x7F,
                               "is_background": bool(light_byte & 0x80)})
            directions.append({"id": direction_id, "frames": frames})
        effects.append({"id": effect_id, "directions": directions})
    return {"format": "darkeden-efpk", "version": 1, "effects": effects,
            "record_offsets": record_offsets,
            "trailing_bytes": data[r.pos:]}


def decode_palette_pack(data: bytes) -> dict[str, Any]:
    """Decode MPalettePack: uint16 palette count, then byte count + RGB565 words."""
    r = _Reader(data)
    (count,) = r.unpack("<H")
    if count > len(data) - r.pos:
        raise VisualFormatError(f"palette count {count} cannot fit in resource")
    palettes = []
    for palette_id in range(count):
        (color_count,) = r.unpack("<B")
        colors = list(r.unpack("<" + "H" * color_count)) if color_count else []
        palettes.append({"id": palette_id, "colors_rgb565": colors})
    return {"format": "darkeden-ppk", "version": 1, "color_encoding": "rgb565",
            "palettes": palettes, "trailing_bytes": data[r.pos:]}


def encode_palette_pack(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-ppk" or doc.get("version") != 1:
        raise VisualFormatError("unsupported palette pack source format")
    palettes = doc["palettes"]
    if len(palettes) > 65535:
        raise VisualFormatError("too many palettes for uint16 palette count")
    out = bytearray(struct.pack("<H", len(palettes)))
    for palette_id, palette in enumerate(palettes):
        if int(palette.get("id", palette_id)) != palette_id:
            raise VisualFormatError("palette identifiers must retain their original order")
        colors = [int(color) for color in palette["colors_rgb565"]]
        if len(colors) > 255 or any(color < 0 or color > 65535 for color in colors):
            raise VisualFormatError("palette colors must fit the client uint8/uint16 fields")
        out.extend(struct.pack("<B", len(colors)))
        if colors:
            out.extend(struct.pack("<" + "H" * len(colors), *colors))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def encode_effect_frame_pack(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-efpk" or doc.get("version") != 1:
        raise VisualFormatError("unsupported effect frame pack source format")
    effects = doc["effects"]
    if len(effects) > 65535:
        raise VisualFormatError("too many effect frame entries")
    out = bytearray(struct.pack("<H", len(effects)))
    for effect_id, effect in enumerate(effects):
        if int(effect.get("id", effect_id)) != effect_id:
            raise VisualFormatError("effect frame identifiers must retain their original order")
        directions = effect["directions"]
        if len(directions) > 255:
            raise VisualFormatError("too many directions for uint8 frame-pack count")
        out.extend(struct.pack("<B", len(directions)))
        for direction_id, direction in enumerate(directions):
            if int(direction.get("id", direction_id)) != direction_id:
                raise VisualFormatError("direction identifiers must retain their original order")
            frames = direction["frames"]
            if len(frames) > 65535:
                raise VisualFormatError("too many frames for uint16 frame count")
            out.extend(struct.pack("<H", len(frames)))
            for frame in frames:
                light_byte = frame.get("light_byte")
                if light_byte is None:
                    light = int(frame.get("light", 0))
                    background = bool(frame.get("is_background", False))
                    if light < 0 or light > 0x7F:
                        raise VisualFormatError("effect frame light value must fit seven bits")
                    light_byte = light | (0x80 if background else 0)
                elif (("light" in frame and int(frame["light"]) != (int(light_byte) & 0x7F)) or
                      ("is_background" in frame and bool(frame["is_background"]) != bool(int(light_byte) & 0x80))):
                    raise VisualFormatError("effect frame light/background fields conflict with authoritative light_byte")
                if int(light_byte) < 0 or int(light_byte) > 0xFF:
                    raise VisualFormatError("effect frame light byte must fit uint8")
                out.extend(struct.pack("<HhhB", int(frame["sprite_id"]), int(frame["x_offset"]),
                                       int(frame["y_offset"]), int(light_byte)))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_animation_object_frame_pack(data: bytes) -> dict[str, Any]:
    """Decode CAnimationFramePack (AnimationObject.afpk) and retain set offsets.

    Source layout is CFramePack<FRAME_ARRAY>: uint16 set count, then for each
    set a uint16 frame count followed by CFrame records (uint16 sprite ID,
    int16 X offset, int16 Y offset). Its .afpki sidecar points at each set.
    """
    r = _Reader(data)
    set_count = _check_nested_count(r, 2, "animation object set")
    animation_sets, record_offsets = [], []
    for set_id in range(set_count):
        record_offsets.append(r.pos)
        frame_count = _check_nested_count(r, 6, f"animation object set {set_id} frame")
        frames = []
        for frame_id in range(frame_count):
            sprite_id, x_offset, y_offset = r.unpack("<Hhh")
            frames.append({"id": frame_id, "sprite_id": sprite_id,
                           "x_offset": x_offset, "y_offset": y_offset})
        animation_sets.append({"id": set_id, "frames": frames})
    return {"format": "darkeden-afpk", "version": 1, "animation_sets": animation_sets,
            "record_offsets": record_offsets, "trailing_bytes": data[r.pos:]}


def encode_animation_object_frame_pack(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-afpk" or doc.get("version") != 1:
        raise VisualFormatError("unsupported animation-object frame pack source format")
    animation_sets = doc["animation_sets"]
    if len(animation_sets) > 65535:
        raise VisualFormatError("too many animation-object frame sets")
    out = bytearray(struct.pack("<H", len(animation_sets)))
    for set_id, animation_set in enumerate(animation_sets):
        if int(animation_set.get("id", set_id)) != set_id:
            raise VisualFormatError("animation-object frame set IDs must retain their original order")
        frames = animation_set["frames"]
        if len(frames) > 65535:
            raise VisualFormatError("too many frames in animation-object frame set")
        out.extend(struct.pack("<H", len(frames)))
        for frame_id, frame in enumerate(frames):
            if int(frame.get("id", frame_id)) != frame_id:
                raise VisualFormatError("animation-object frame IDs must retain their original order")
            out.extend(struct.pack("<Hhh", int(frame["sprite_id"]),
                                   int(frame["x_offset"]), int(frame["y_offset"])))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_visual_bytes(data: bytes, suffix: str) -> dict[str, Any]:
    suffix = suffix.lower()
    if suffix in {".spk", ".ispk", ".aspk", ".sspk"}:
        try:
            return decode_sprite_pack(data, suffix[1:])
        except VisualFormatError as sequential_error:
            if suffix not in {".spk", ".aspk"}:
                raise
            try:
                return decode_palette_sprite_pack(data, alpha=suffix == ".aspk")
            except VisualFormatError as palette_error:
                raise VisualFormatError(
                    f"sequential {suffix[1:]} decode failed ({sequential_error}); "
                    f"palette sprite decode failed ({palette_error})") from palette_error
    if suffix in {".spki", ".ispki", ".aspki", ".sspki", ".cfpki", ".efpki", ".afpki"}:
        return decode_offset_index(data, suffix[1:])
    if suffix == ".cfpk":
        return decode_creature_frame_pack(data)
    if suffix == ".efpk":
        return decode_effect_frame_pack(data)
    if suffix == ".afpk":
        return decode_animation_object_frame_pack(data)
    if suffix == ".ppk":
        return decode_palette_pack(data)
    raise VisualFormatError(f"no visual codec for {suffix}")


def encode_visual_document(doc: dict[str, Any]) -> bytes:
    fmt = str(doc.get("format", ""))
    if fmt in {"darkeden-palspk", "darkeden-palasp"}:
        return encode_palette_sprite_pack(doc)
    if fmt.startswith("darkeden-") and fmt.removeprefix("darkeden-") in {"spk", "ispk", "aspk", "sspk"}:
        return encode_sprite_pack(doc)
    if fmt in {"darkeden-spki", "darkeden-ispki", "darkeden-aspki", "darkeden-sspki", "darkeden-cfpki", "darkeden-efpki", "darkeden-afpki"}:
        return encode_offset_index(doc)
    if fmt == "darkeden-cfpk":
        return encode_creature_frame_pack(doc)
    if fmt == "darkeden-efpk":
        return encode_effect_frame_pack(doc)
    if fmt == "darkeden-afpk":
        return encode_animation_object_frame_pack(doc)
    if fmt == "darkeden-ppk":
        return encode_palette_pack(doc)
    raise VisualFormatError(f"unknown visual document format {fmt!r}")


def _index_variant_for_pack(suffix: str) -> str | None:
    return {".spk": ".spki", ".ispk": ".ispki", ".aspk": ".aspki", ".sspk": ".sspki",
            ".cfpk": ".cfpki", ".efpk": ".efpki", ".afpk": ".afpki"}.get(suffix.lower())


def _casefold_sibling(path: Path, suffix: str) -> tuple[Path | None, bool]:
    """Return a unique same-directory, same-stem sibling without case sensitivity."""
    stem = path.stem.casefold()
    matches = [candidate for candidate in path.parent.iterdir()
               if candidate.is_file() and candidate.stem.casefold() == stem
               and candidate.suffix.casefold() == suffix.casefold()]
    return (matches[0], False) if len(matches) == 1 else (None, len(matches) > 1)


def verify_visual_file(path: Path) -> dict[str, Any]:
    """Decode and re-encode one supported visual file; check its sidecar when present."""
    path = Path(path)
    raw = path.read_bytes()
    sequential_decode_error = None
    try:
        doc = decode_visual_bytes(raw, path.suffix)
    except VisualFormatError as exc:
        if path.suffix.casefold() not in {".spk", ".ispk", ".aspk", ".sspk"}:
            raise
        sequential_decode_error = exc
        index_suffix = _index_variant_for_pack(path.suffix)
        index_path, ambiguous = _casefold_sibling(path, index_suffix or "")
        if ambiguous or index_path is None:
            raise
        index_doc = decode_offset_index(index_path.read_bytes(), index_suffix[1:])
        doc = decode_indexed_sprite_pack(raw, path.suffix, index_doc["offsets"])
    rebuilt = encode_visual_document(doc)
    if rebuilt != raw:
        mismatch = next((i for i, (a, b) in enumerate(zip(raw, rebuilt)) if a != b), None)
        raise VisualFormatError(f"round-trip mismatch at byte {mismatch}; source={len(raw)} rebuilt={len(rebuilt)}")
    result = summarize_visual_document(doc)
    result.update({"decode_status": "verified", "roundtrip_status": "byte_exact",
                   "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                   "codec_sha256": hashlib.sha256(rebuilt).hexdigest()})
    index_suffix = _index_variant_for_pack(path.suffix)
    if index_suffix:
        index_path, ambiguous_index = _casefold_sibling(path, index_suffix)
        if ambiguous_index:
            result["index_status"] = "ambiguous_pair"
            result["index_issue"] = f"multiple case-insensitive {index_suffix} siblings match this pack"
        elif index_path is not None:
            try:
                index_raw = index_path.read_bytes()
                index_doc = decode_offset_index(index_raw, index_suffix[1:])
                if path.suffix.casefold() in {".spk", ".ispk", ".aspk", ".sspk"} and index_doc["offsets"]:
                    sequential_starts = [int(item.get("offset", -1)) for item in doc.get("sprites", [])]
                    if len(index_doc["offsets"]) != len(sequential_starts) or index_doc["offsets"] != sequential_starts:
                        try:
                            indexed_doc = decode_indexed_sprite_pack(raw, path.suffix, index_doc["offsets"])
                            indexed_rebuilt = encode_visual_document(indexed_doc)
                            if indexed_rebuilt != raw:
                                raise VisualFormatError("indexed sprite records do not reconstruct byte-for-byte")
                            doc = indexed_doc
                            rebuilt = indexed_rebuilt
                            result = summarize_visual_document(doc)
                        except VisualFormatError as exc:
                            if sequential_decode_error is not None:
                                raise VisualFormatError(
                                    f"sequential decode failed ({sequential_decode_error}); indexed decode failed ({exc})") from exc
                            result["index_status"] = "invalid_relationship"
                            result["index_issue"] = str(exc)
                index_rebuilt = encode_offset_index(index_doc)
                if index_rebuilt != index_raw:
                    raise VisualFormatError("index does not round-trip byte-for-byte")
                starts = [int(item.get("offset", -1)) for item in doc.get("sprites", [])]
                if not starts:
                    starts = list(doc.get("record_offsets", []))
                offsets = index_doc["offsets"]
                if len(offsets) != len(starts):
                    result["index_status"] = "invalid_relationship"
                    result["index_issue"] = f"index has {len(offsets)} offsets but pack has {len(starts)} records"
                elif all(offset == start for offset, start in zip(offsets, starts)):
                    result["index_status"] = "verified"
                else:
                    result["index_status"] = "invalid_relationship"
                    result.setdefault("index_issue", "index offsets do not match decoded pack record starts")
            except (OSError, VisualFormatError) as exc:
                result["index_status"] = "invalid_index"
                result["index_issue"] = f"{index_path.name}: {exc}"
        elif index_path is None:
            result["index_status"] = "not_present"
    if path.suffix.casefold() in {".spki", ".ispki", ".aspki", ".sspki", ".cfpki", ".efpki", ".afpki"}:
        pack_suffix = {".spki": ".spk", ".ispki": ".ispk", ".aspki": ".aspk", ".sspki": ".sspk",
                       ".cfpki": ".cfpk", ".efpki": ".efpk", ".afpki": ".afpk"}[path.suffix.casefold()]
        pack_path, ambiguous_pack = _casefold_sibling(path, pack_suffix)
        if ambiguous_pack:
            result["pair_status"] = "ambiguous_pair"
            result["pair_issue"] = f"multiple case-insensitive {pack_suffix} siblings match this index"
        elif pack_path is None:
            result["pair_status"] = "not_present"
        else:
            result["pair_status"] = "paired"
    return result


def summarize_visual_document(doc: dict[str, Any]) -> dict[str, Any]:
    fmt = doc["format"]
    if fmt in {"darkeden-palspk", "darkeden-palasp"}:
        sprites = doc["sprites"]
        return {"format": fmt, "sprite_count": len(sprites),
                "pixel_encoding": doc["pixel_encoding"],
                "rle_status": "verified" if all(s["row_parse_status"] == "verified" for s in sprites) else "unresolved",
                "record_offsets": [s["offset"] for s in sprites],
                "trailing_bytes": len(doc.get("trailing_bytes", b"")),
                "sprite_records": len(sprites),
                "segments": sum(s["segment_count"] for s in sprites),
                "opaque_pixels": sum(s["opaque_pixels"] for s in sprites)}
    if fmt in {"darkeden-spk", "darkeden-ispk", "darkeden-aspk", "darkeden-sspk"}:
        sprites = doc["sprites"]
        dimensions = Counter(f"{s['width']}x{s['height']}" for s in sprites)
        return {"format": fmt, "sprite_count": len(sprites), "dimensions": dict(sorted(dimensions.items())),
                "pixel_encoding": doc["pixel_encoding"],
                "rle_status": "verified" if all(s["row_parse_status"] == "verified" for s in sprites) else "unresolved",
                "record_offsets": [s["offset"] for s in sprites],
                "trailing_bytes": len(doc.get("trailing_bytes", b"")),
                "sprite_records": len(sprites),
                "segments": sum(s["segment_count"] for s in sprites),
                "opaque_pixels": sum(s["opaque_pixels"] for s in sprites)}
    if fmt in {"darkeden-spki", "darkeden-ispki", "darkeden-aspki", "darkeden-sspki", "darkeden-cfpki", "darkeden-efpki", "darkeden-afpki"}:
        return {"format": fmt, "offset_count": len(doc["offsets"]), "offsets": doc["offsets"],
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    if fmt == "darkeden-cfpk":
        sprite_ids = Counter()
        action_count = frame_count = direction_count = 0
        for creature in doc["creatures"]:
            action_count += len(creature["actions"])
            for action in creature["actions"]:
                direction_count += len(action["directions"])
                for direction in action["directions"]:
                    frame_count += len(direction["frames"])
                    sprite_ids.update(str(frame["sprite_id"]) for frame in direction["frames"])
        return {"format": fmt, "creature_count": len(doc["creatures"]), "action_count": action_count,
                "direction_count": direction_count, "frame_count": frame_count,
                "record_offsets": doc["record_offsets"], "sprite_ids": dict(sorted(sprite_ids.items())),
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    if fmt == "darkeden-efpk":
        sprite_ids, frame_count, direction_count, background_count = Counter(), 0, 0, 0
        for effect in doc["effects"]:
            direction_count += len(effect["directions"])
            for direction in effect["directions"]:
                frame_count += len(direction["frames"])
                sprite_ids.update(str(frame["sprite_id"]) for frame in direction["frames"])
                background_count += sum(bool(frame.get("is_background", frame.get("light_byte", 0) & 0x80))
                                        for frame in direction["frames"])
        return {"format": fmt, "effect_count": len(doc["effects"]), "direction_count": direction_count,
                "frame_count": frame_count, "background_frames": background_count,
                "record_offsets": doc["record_offsets"],
                "sprite_ids": dict(sorted(sprite_ids.items())),
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    if fmt == "darkeden-afpk":
        sprite_ids, frame_count = Counter(), 0
        for animation_set in doc["animation_sets"]:
            frame_count += len(animation_set["frames"])
            sprite_ids.update(str(frame["sprite_id"]) for frame in animation_set["frames"])
        return {"format": fmt, "animation_set_count": len(doc["animation_sets"]),
                "frame_count": frame_count, "record_offsets": doc["record_offsets"],
                "sprite_ids": dict(sorted(sprite_ids.items())),
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    if fmt == "darkeden-ppk":
        palettes = doc["palettes"]
        return {"format": fmt, "palette_count": len(palettes),
                "color_count": sum(len(p["colors_rgb565"]) for p in palettes),
                "color_encoding": "RGB565 words; client may project to RGB555 at runtime",
                "indexed_transparency_key": "0xFF in CSpritePal; key applies to indexed sprites, not direct-color palette entries",
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    raise VisualFormatError(f"cannot summarize {fmt}")


def inspect_visual_bytes(data: bytes, suffix: str) -> dict[str, Any]:
    doc = decode_visual_bytes(data, suffix)
    summary = summarize_visual_document(doc)
    rebuilt = encode_visual_document(doc)
    summary.update({"decode_status": "verified", "roundtrip_status": "byte_exact" if rebuilt == data else "mismatch",
                    "codec_sha256": hashlib.sha256(rebuilt).hexdigest()})
    if rebuilt != data:
        summary["decode_status"] = "unresolved"
    return summary


def _verify_path(path: Path) -> tuple[str, dict[str, Any] | None, str | None]:
    try:
        return str(path), verify_visual_file(path), None
    except (OSError, VisualFormatError) as exc:
        return str(path), None, str(exc)


def _parse_mem_available(text: str) -> int | None:
    """Read Linux MemAvailable (which includes reclaimable cache) from meminfo."""
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() == "MemAvailable":
            fields = value.split()
            if not fields:
                return None
            try:
                kib = int(fields[0])
            except ValueError:
                return None
            return kib * 1024 if len(fields) > 1 and fields[1].casefold() == "kb" else kib
    return None


def _finite_cgroup_limit(limit_text: str) -> int | None:
    try:
        value = int(limit_text.strip())
    except ValueError:
        return None
    # cgroup v1 represents unlimited memory with a very large sentinel value.
    return value if 0 < value < (1 << 60) else None


def _cgroup_available_memory_bytes(proc_cgroup_path: Path = Path("/proc/self/cgroup"),
                                  v2_root: Path = Path("/sys/fs/cgroup"),
                                  v1_root: Path = Path("/sys/fs/cgroup/memory")) -> int | None:
    """Return the tightest remaining limit across the current cgroup hierarchy."""
    candidates: list[tuple[Path, Path]] = []
    try:
        memberships = proc_cgroup_path.read_text().splitlines()
    except OSError:
        memberships = []
    for line in memberships:
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        _hierarchy, controllers, relative = parts
        relative_path = relative.lstrip("/")
        if not controllers:  # cgroup v2
            directory = v2_root / relative_path
            root = v2_root
            while True:
                candidates.append((directory / "memory.current", directory / "memory.max"))
                if directory == root or root not in directory.parents:
                    break
                directory = directory.parent
        elif "memory" in controllers.split(","):  # common cgroup v1 mount
            directory = v1_root / relative_path
            root = v1_root
            while True:
                candidates.append((directory / "memory.usage_in_bytes", directory / "memory.limit_in_bytes"))
                if directory == root or root not in directory.parents:
                    break
                directory = directory.parent
    # Common mount-root fallbacks also cover hosts whose cgroup namespace hides
    # the original membership path.
    candidates.extend((
        (v2_root / "memory.current", v2_root / "memory.max"),
        (v1_root / "memory.usage_in_bytes", v1_root / "memory.limit_in_bytes"),
    ))
    headrooms = []
    seen = set()
    for current_path, limit_path in candidates:
        key = (current_path, limit_path)
        if key in seen:
            continue
        seen.add(key)
        try:
            limit = _finite_cgroup_limit(limit_path.read_text())
            if limit is not None:
                current = int(current_path.read_text().strip())
                headrooms.append(max(0, limit - current))
        except (OSError, ValueError):
            continue
    return min(headrooms) if headrooms else None


def _available_memory_bytes() -> int | None:
    available = None
    if os.name == "posix":
        try:
            available = _parse_mem_available(Path("/proc/meminfo").read_text())
        except OSError:
            pass
    if available is None:
        # psutil is optional. Its available estimate is portable and preferable
        # to a free-page estimate where present.
        try:
            import psutil
            available = int(psutil.virtual_memory().available)
        except ImportError:
            pass
    if available is None:
        try:
            pages = os.sysconf("SC_AVPHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            available = int(pages * page_size)
        except (AttributeError, OSError, ValueError):
            pass
    cgroup_available = _cgroup_available_memory_bytes()
    if cgroup_available is not None:
        available = cgroup_available if available is None else min(available, cgroup_available)
    return available


def verify_visual_tree(root: Path, *, workers: int = 1, memory_budget_gib: float = 16,
                       memory_per_worker_gib: float = 6, progress=None) -> dict[str, Any]:
    """Verify known packed visual formats under an installed Data tree."""
    root = Path(root)
    candidates = [root, root / "Data", root / "DARKEDEN" / "Data", root / "DARKEDEN" / "DARKEDEN" / "Data"]
    data_root = next((p for p in candidates if p.is_dir() and (p.name.casefold() == "data" or (p / "Map").is_dir())), None)
    if data_root is None:
        raise VisualFormatError(f"no installed client Data directory found below {root}")
    extensions = {".spk", ".spki", ".ispk", ".ispki", ".aspk", ".aspki", ".sspk", ".sspki",
                  ".cfpk", ".cfpki", ".efpk", ".efpki", ".ppk"}
    unparsed_extensions = {".rpk", ".pal", ".col"}
    files = sorted(p for p in data_root.rglob("*") if p.is_file() and p.suffix.casefold() in extensions)
    if not files:
        raise VisualFormatError(f"no supported packed visual resources found below {data_root}")
    started = time.monotonic()
    total_bytes = sum(p.stat().st_size for p in files)
    if workers < 1:
        raise VisualFormatError("worker count must be at least 1")
    if memory_budget_gib <= 0 or memory_per_worker_gib <= 0:
        raise VisualFormatError("memory budget and per-worker estimate must be positive")
    budget_cap = max(1, int(memory_budget_gib / memory_per_worker_gib))
    available_cap = None
    available = _available_memory_bytes()
    if available is not None:
        available_cap = max(1, int(available / (memory_per_worker_gib * (1024 ** 3))))
    memory_cap = min(budget_cap, available_cap) if available_cap is not None else budget_cap
    actual_workers = min(workers, memory_cap, len(files))
    results, failures = {}, []
    for completed, (filename, summary, error) in enumerate(
            map(_verify_path, files) if actual_workers == 1 else _parallel_verify(files, actual_workers), 1):
        path = Path(filename)
        relative = path.relative_to(data_root).as_posix()
        if summary is not None:
            results[path] = summary
        else:
            classification = "empty_resource_candidate" if path.stat().st_size == 0 else "decode_failure"
            failures.append({"path": relative, "classification": classification, "message": error})
        if progress:
            progress(completed, len(files), time.monotonic() - started)
    # Verify sidecars from their pack's authoritative offsets too.
    for path, summary in results.items():
        if summary.get("index_status") in {"invalid_relationship", "invalid_index"}:
            failures.append({"path": path.relative_to(data_root).as_posix(),
                             "classification": summary["index_status"], "message": summary.get("index_issue")})
        if path.suffix.casefold() in {".spki", ".ispki", ".aspki", ".sspki", ".cfpki", ".efpki"}:
            pack_suffix = {".spki": ".spk", ".ispki": ".ispk", ".aspki": ".aspk", ".sspki": ".sspk",
                           ".cfpki": ".cfpk", ".efpki": ".efpk"}[path.suffix.casefold()]
            pack_path, ambiguous = _casefold_sibling(path, pack_suffix)
            if ambiguous:
                failures.append({"path": path.relative_to(data_root).as_posix(),
                                 "classification": "ambiguous_pair",
                                 "message": f"multiple case-insensitive {pack_suffix} packs match this index"})
            elif pack_path is None:
                failures.append({"path": path.relative_to(data_root).as_posix(),
                                 "classification": "invalid_relationship",
                                 "message": f"paired {path.with_suffix(pack_suffix).name} pack is absent"})
    # Zero-byte resources are never silently accepted as valid codecs. When a
    # peer exists, distinguish an impossible pair from an unclassified empty
    # placeholder candidate; require a source reference before calling one intentional.
    paired_suffixes = {".spk": ".spki", ".ispk": ".ispki", ".aspk": ".aspki", ".sspk": ".sspki",
                       ".cfpk": ".cfpki", ".efpk": ".efpki", ".spki": ".spk", ".ispki": ".ispk",
                       ".aspki": ".aspk", ".sspki": ".sspk", ".cfpki": ".cfpk", ".efpki": ".efpk"}
    for failure in failures:
        if failure["classification"] != "empty_resource_candidate":
            continue
        empty_path = data_root / failure["path"]
        peer_suffix = paired_suffixes.get(empty_path.suffix.casefold())
        if not peer_suffix:
            continue
        peer, ambiguous_peer = _casefold_sibling(empty_path, peer_suffix)
        if ambiguous_peer:
            failure["classification"] = "ambiguous_pair"
            failure["message"] = f"multiple case-insensitive {peer_suffix} peers exist for an empty resource"
        elif peer and peer.stat().st_size:
            failure["classification"] = "invalid_relationship"
            failure["message"] = f"empty {empty_path.suffix} cannot pair with non-empty {peer.name}; empty files are not valid index/pack encodings"
        elif peer:
            failure["classification"] = "empty_pair_candidate"
            failure["message"] = f"both {empty_path.name} and {peer.name} are empty; possible placeholder, not validated as intentional"
    failures.sort(key=lambda failure: (failure["path"], failure["classification"], failure["message"]))
    unparsed = sorted(p.relative_to(data_root).as_posix() for p in data_root.rglob("*")
                      if p.is_file() and p.suffix.casefold() in unparsed_extensions)
    cpu_count = os.cpu_count() or 1
    affinity_count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None
    return {"data_root": data_root, "files": len(files), "verified": len(results), "failures": failures,
            "bytes": total_bytes, "by_format": dict(sorted(Counter(v["format"] for v in results.values()).items())),
            "sprites": sum(v.get("sprite_count", 0) for v in results.values()),
            "frames": sum(v.get("frame_count", 0) for v in results.values()),
            "unresolved_rle_records": sum(v.get("rle_status") == "unresolved" for v in results.values()),
            "unparsed_packed_files": unparsed, "workers": actual_workers, "requested_workers": workers,
            "cpu_count": cpu_count, "cpu_affinity_count": affinity_count,
            "available_memory_gib": None if available is None else round(available / (1024 ** 3), 3),
            "worker_caps": {"memory_budget": budget_cap,
                            "available_memory": available_cap,
                            "file_count": len(files), "cpu_count_reported": cpu_count,
                            "cpu_affinity_count": affinity_count,
                            "limiting_factor": ("requested" if actual_workers == workers else
                                                "memory_budget" if actual_workers == budget_cap else
                                                "available_memory" if available_cap is not None and actual_workers == available_cap else
                                                "file_count")},
            "memory_budget_gib": memory_budget_gib, "memory_per_worker_gib": memory_per_worker_gib,
            "elapsed_seconds": time.monotonic() - started}


def _parallel_verify(files: list[Path], workers: int):
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_verify_path, path) for path in files]
        for future in as_completed(futures):
            yield future.result()
