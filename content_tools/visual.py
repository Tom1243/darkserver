"""Development-time, lossless codecs and inspectors for Dark Eden visual assets.

The client repository's SpriteLib and tools/engine/sprite are the format
references. These codecs preserve serialized row words, nested counts, index
offsets, flags and trailing bytes. Raster previews are derived views; the raw
models remain the authoritative editable representation.
"""

from __future__ import annotations

import hashlib
import struct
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
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_offset_index(data: bytes, variant: str = "spki") -> dict[str, Any]:
    variant = variant.lower().lstrip(".")
    if variant not in {"spki", "ispki", "cfpki", "efpki"}:
        raise VisualFormatError(f"unsupported visual index variant {variant}")
    r = _Reader(data)
    (count,) = r.unpack("<H")
    if count > (len(data) - 2) // 4:
        raise VisualFormatError(f"index count {count} cannot fit in resource")
    offsets = list(r.unpack("<" + "I" * count)) if count else []
    return {"format": f"darkeden-{variant}", "version": 1, "offsets": offsets,
            "trailing_bytes": data[r.pos:]}


def encode_offset_index(doc: dict[str, Any]) -> bytes:
    fmt = str(doc.get("format", ""))
    if fmt not in {"darkeden-spki", "darkeden-ispki", "darkeden-cfpki", "darkeden-efpki"} or doc.get("version") != 1:
        raise VisualFormatError(f"unsupported index source format {fmt!r}")
    offsets = [int(offset) for offset in doc["offsets"]]
    if len(offsets) > 65535 or any(offset < 0 or offset > 0xFFFFFFFF for offset in offsets):
        raise VisualFormatError("invalid visual index offset list")
    out = bytearray(struct.pack("<H", len(offsets)))
    if offsets:
        out.extend(struct.pack("<" + "I" * len(offsets), *offsets))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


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
            frames = [dict(zip(("sprite_id", "x_offset", "y_offset", "light_byte"), r.unpack("<HhhB")))
                      for _ in range(frame_count)]
            directions.append({"id": direction_id, "frames": frames})
        effects.append({"id": effect_id, "directions": directions})
    return {"format": "darkeden-efpk", "version": 1, "effects": effects,
            "record_offsets": record_offsets,
            "trailing_bytes": data[r.pos:]}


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
                out.extend(struct.pack("<HhhB", int(frame["sprite_id"]), int(frame["x_offset"]),
                                       int(frame["y_offset"]), int(frame["light_byte"])))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_visual_bytes(data: bytes, suffix: str) -> dict[str, Any]:
    suffix = suffix.lower()
    if suffix in {".spk", ".ispk", ".aspk", ".sspk"}:
        return decode_sprite_pack(data, suffix[1:])
    if suffix in {".spki", ".ispki", ".cfpki", ".efpki"}:
        return decode_offset_index(data, suffix[1:])
    if suffix == ".cfpk":
        return decode_creature_frame_pack(data)
    if suffix == ".efpk":
        return decode_effect_frame_pack(data)
    raise VisualFormatError(f"no visual codec for {suffix}")


def encode_visual_document(doc: dict[str, Any]) -> bytes:
    fmt = str(doc.get("format", ""))
    if fmt.startswith("darkeden-") and fmt.removeprefix("darkeden-") in {"spk", "ispk", "aspk", "sspk"}:
        return encode_sprite_pack(doc)
    if fmt in {"darkeden-spki", "darkeden-ispki", "darkeden-cfpki", "darkeden-efpki"}:
        return encode_offset_index(doc)
    if fmt == "darkeden-cfpk":
        return encode_creature_frame_pack(doc)
    if fmt == "darkeden-efpk":
        return encode_effect_frame_pack(doc)
    raise VisualFormatError(f"unknown visual document format {fmt!r}")


def _index_variant_for_pack(suffix: str) -> str | None:
    return {".spk": ".spki", ".ispk": ".ispki", ".cfpk": ".cfpki", ".efpk": ".efpki"}.get(suffix.lower())


def verify_visual_file(path: Path) -> dict[str, Any]:
    """Decode and re-encode one supported visual file; check its sidecar when present."""
    path = Path(path)
    raw = path.read_bytes()
    doc = decode_visual_bytes(raw, path.suffix)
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
        index_path = path.with_suffix(index_suffix)
        if index_path.is_file():
            index_raw = index_path.read_bytes()
            index_doc = decode_offset_index(index_raw, index_suffix[1:])
            index_rebuilt = encode_offset_index(index_doc)
            if index_rebuilt != index_raw:
                raise VisualFormatError(f"paired {index_path.name} index does not round-trip byte-for-byte")
            starts = [int(item.get("offset", -1)) for item in doc.get("sprites", [])]
            if not starts:
                starts = list(doc.get("record_offsets", []))
            offsets = index_doc["offsets"]
            if len(offsets) != len(starts):
                result["index_status"] = "unresolved"
                result["index_issue"] = f"index has {len(offsets)} offsets but pack has {len(starts)} records"
            elif all(offset == start for offset, start in zip(offsets, starts)):
                result["index_status"] = "verified"
            else:
                result["index_status"] = "unresolved"
                result["index_issue"] = "index offsets do not match decoded pack record starts"
        else:
            result["index_status"] = "not_present"
    return result


def summarize_visual_document(doc: dict[str, Any]) -> dict[str, Any]:
    fmt = doc["format"]
    if fmt in {"darkeden-spk", "darkeden-ispk", "darkeden-aspk", "darkeden-sspk"}:
        sprites = doc["sprites"]
        dimensions = Counter(f"{s['width']}x{s['height']}" for s in sprites)
        return {"format": fmt, "sprite_count": len(sprites), "dimensions": dict(sorted(dimensions.items())),
                "pixel_encoding": doc["pixel_encoding"],
                "rle_status": "verified" if all(s["row_parse_status"] == "verified" for s in sprites) else "unresolved",
                "record_offsets": [s["offset"] for s in sprites],
                "trailing_bytes": len(doc.get("trailing_bytes", b"")),
                "sprite_details": [{k: s[k] for k in ("id", "width", "height", "segment_count", "opaque_pixels", "row_parse_status")}
                                   for s in sprites]}
    if fmt in {"darkeden-spki", "darkeden-ispki", "darkeden-cfpki", "darkeden-efpki"}:
        return {"format": fmt, "offset_count": len(doc["offsets"]), "offsets": doc["offsets"],
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    if fmt == "darkeden-cfpk":
        sprite_ids = []
        action_count = frame_count = direction_count = 0
        for creature in doc["creatures"]:
            action_count += len(creature["actions"])
            for action in creature["actions"]:
                direction_count += len(action["directions"])
                for direction in action["directions"]:
                    frame_count += len(direction["frames"])
                    sprite_ids.extend(frame["sprite_id"] for frame in direction["frames"])
        return {"format": fmt, "creature_count": len(doc["creatures"]), "action_count": action_count,
                "direction_count": direction_count, "frame_count": frame_count,
                "record_offsets": doc["record_offsets"],
                "sprite_ids": dict(sorted(Counter(str(x) for x in sprite_ids).items())),
                "trailing_bytes": len(doc.get("trailing_bytes", b""))}
    if fmt == "darkeden-efpk":
        sprite_ids, frame_count, direction_count = [], 0, 0
        for effect in doc["effects"]:
            direction_count += len(effect["directions"])
            for direction in effect["directions"]:
                frame_count += len(direction["frames"])
                sprite_ids.extend(frame["sprite_id"] for frame in direction["frames"])
        return {"format": fmt, "effect_count": len(doc["effects"]), "direction_count": direction_count,
                "frame_count": frame_count, "record_offsets": doc["record_offsets"],
                "sprite_ids": dict(sorted(Counter(str(x) for x in sprite_ids).items())),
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


def verify_visual_tree(root: Path) -> dict[str, Any]:
    """Verify known packed visual formats under an installed Data tree."""
    root = Path(root)
    candidates = [root, root / "Data", root / "DARKEDEN" / "Data", root / "DARKEDEN" / "DARKEDEN" / "Data"]
    data_root = next((p for p in candidates if p.is_dir() and (p.name.casefold() == "data" or (p / "Map").is_dir())), None)
    if data_root is None:
        raise VisualFormatError(f"no installed client Data directory found below {root}")
    extensions = {".spk", ".spki", ".ispk", ".ispki", ".aspk", ".sspk", ".cfpk", ".cfpki", ".efpk", ".efpki"}
    unparsed_extensions = {".ppk", ".rpk", ".pal", ".col"}
    files = sorted(p for p in data_root.rglob("*") if p.is_file() and p.suffix.casefold() in extensions)
    if not files:
        raise VisualFormatError(f"no supported packed visual resources found below {data_root}")
    results, failures, total_bytes = {}, [], 0
    for path in files:
        total_bytes += path.stat().st_size
        try:
            results[path] = verify_visual_file(path)
        except (OSError, VisualFormatError) as exc:
            failures.append(f"{path.relative_to(data_root).as_posix()}: {exc}")
    # Verify sidecars from their pack's authoritative offsets too.
    for path, summary in results.items():
        if summary.get("index_status") == "unresolved":
            failures.append(f"{path.relative_to(data_root).as_posix()}: {summary.get('index_issue')}")
    unparsed = sorted(p.relative_to(data_root).as_posix() for p in data_root.rglob("*")
                      if p.is_file() and p.suffix.casefold() in unparsed_extensions)
    return {"data_root": data_root, "files": len(files), "verified": len(results), "failures": failures,
            "bytes": total_bytes, "by_format": dict(sorted(Counter(v["format"] for v in results.values()).items())),
            "sprites": sum(v.get("sprite_count", 0) for v in results.values()),
            "frames": sum(v.get("frame_count", 0) for v in results.values()),
            "unresolved_rle_records": sum(v.get("rle_status") == "unresolved" for v in results.values()),
            "unparsed_packed_files": unparsed}
