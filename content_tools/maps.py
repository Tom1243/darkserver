"""Development-time codecs and inspectors for Dark Eden map resources.

The server's SMP/SSI files and the client's MAP files are different formats.
These codecs intentionally keep all byte-valued fields and unknown trailing
bytes so decode/encode can be used as a lossless editing foundation.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections import Counter
from pathlib import Path
from typing import Any


class MapFormatError(ValueError):
    pass


_MAP_FORMATS = {".smp": "darkeden-server-smp", ".ssi": "darkeden-server-ssi",
                ".map": "darkeden-client-map"}


def _map_document_to_json(doc: dict[str, Any], source_file: str) -> dict[str, Any]:
    """Convert a decoded map to stable, editable JSON (byte fields use hex)."""
    result = dict(doc)
    result["source_file"] = source_file
    if "header" in result:
        header = dict(result["header"])
        for field in ("version", "zone_name", "description"):
            if field in header:
                header[field + "_hex"] = bytes(header.pop(field)).hex()
        result["header"] = header
    if "trailing_bytes" in result:
        result["trailing_bytes_hex"] = bytes(result.pop("trailing_bytes")).hex()
    return result


def _map_document_from_json(value: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Restore a map document exported by :func:`export_map_source`.

    Hex is used only for opaque byte fields. Tile, collision, portal, region,
    and placed-object records remain ordinary editable JSON values.
    """
    source_file = value.get("source_file")
    if not isinstance(source_file, str) or Path(source_file).name != source_file:
        raise MapFormatError("map source_file must be a plain filename")
    suffix = Path(source_file).suffix.lower()
    if suffix not in _MAP_FORMATS or value.get("format") != _MAP_FORMATS[suffix]:
        raise MapFormatError(f"source_file extension {suffix!r} does not match map format {value.get('format')!r}")
    doc = dict(value)
    doc.pop("source_file")
    if "header" in doc:
        header = dict(doc["header"])
        for field in ("version", "zone_name", "description"):
            encoded = header.pop(field + "_hex", None)
            if encoded is not None:
                if not isinstance(encoded, str) or len(encoded) % 2:
                    raise MapFormatError(f"header.{field}_hex must be an even-length hex string")
                try:
                    header[field] = bytes.fromhex(encoded)
                except ValueError as exc:
                    raise MapFormatError(f"header.{field}_hex is not valid hexadecimal") from exc
        doc["header"] = header
    trailing = doc.pop("trailing_bytes_hex", "")
    if not isinstance(trailing, str) or len(trailing) % 2:
        raise MapFormatError("trailing_bytes_hex must be an even-length hex string")
    try:
        doc["trailing_bytes"] = bytes.fromhex(trailing)
    except ValueError as exc:
        raise MapFormatError("trailing_bytes_hex is not valid hexadecimal") from exc
    return source_file, doc


def export_map_source(binary_path: Path, json_path: Path) -> None:
    """Export one server SMP/SSI or client MAP to a readable JSON source."""
    binary_path, json_path = Path(binary_path), Path(json_path)
    suffix = binary_path.suffix.lower()
    if suffix == ".smp":
        doc = decode_smp(binary_path.read_bytes())
    elif suffix == ".ssi":
        doc = decode_ssi(binary_path.read_bytes())
    elif suffix == ".map":
        doc = decode_client_map(binary_path.read_bytes())
    else:
        raise MapFormatError(f"unsupported map source extension: {binary_path.suffix}")
    source = _map_document_to_json(doc, binary_path.name)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_map_document_source(document: dict[str, Any], json_path: Path,
                             source_file: str | None = None) -> None:
    """Validate and save an edited decoded map as the standard readable source.

    This is the editor-facing inverse of :func:`load_map_resource`; binary
    resources remain untouched and are emitted later by ``map-compile``.
    """
    json_path = Path(json_path)
    suffix = Path(source_file or (json_path.stem + ".map")).suffix.casefold()
    if suffix not in _MAP_FORMATS:
        raise MapFormatError(f"unsupported map source extension: {suffix}")
    codec = {".map": encode_client_map, ".smp": encode_smp, ".ssi": encode_ssi}[suffix]
    try:
        codec(document)
    except (struct.error, KeyError, TypeError) as exc:
        raise MapFormatError(f"edited {suffix} document is invalid: {exc}") from exc
    source = _map_document_to_json(document, Path(source_file or (json_path.stem + suffix)).name)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_map_source(json_path: Path) -> dict[str, Any]:
    """Load editable MAP/SMP/SSI JSON through the authoritative binary codec.

    Editors should use this instead of interpreting the human-readable JSON
    independently.  Encoding and decoding here validates the same field
    constraints used by the compiler while returning the normal decoded map
    document consumed by viewers and validators.
    """
    path = Path(json_path)
    try:
        source = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MapFormatError(f"cannot read map source {path}: {exc}") from exc
    if not isinstance(source, dict):
        raise MapFormatError(f"map JSON source must be an object: {path}")
    source_file, doc = _map_document_from_json(source)
    suffix = Path(source_file).suffix.lower()
    try:
        if suffix == ".map":
            return decode_client_map(encode_client_map(doc))
        if suffix == ".smp":
            return decode_smp(encode_smp(doc))
        if suffix == ".ssi":
            return decode_ssi(encode_ssi(doc))
    except (struct.error, KeyError, TypeError) as exc:
        raise MapFormatError(f"invalid {suffix} source {path}: {exc}") from exc
    raise MapFormatError(f"unsupported map source extension: {suffix}")


def load_map_resource(path: Path) -> dict[str, Any]:
    """Load a client MAP binary or exported MAP/SMP/SSI JSON resource."""
    path = Path(path)
    if path.suffix.casefold() == ".json":
        return load_map_source(path)
    if path.suffix.casefold() == ".map":
        try:
            return decode_client_map(path.read_bytes())
        except OSError as exc:
            raise MapFormatError(f"cannot read client MAP resource {path}: {exc}") from exc
    raise MapFormatError(f"unsupported Studio map resource: {path.suffix}")


def compile_map_sources(source_dir: Path, output_dir: Path) -> list[str]:
    """Compile all exported map JSON sources to a separate staging directory."""
    source_dir, output_dir = Path(source_dir).resolve(), Path(output_dir).resolve()
    if source_dir == output_dir or source_dir in output_dir.parents:
        raise MapFormatError("map output directory cannot be inside the JSON source directory")
    paths = sorted(source_dir.rglob("*.json"), key=lambda path: path.relative_to(source_dir).as_posix())
    if not paths:
        raise MapFormatError(f"no map JSON source files found in {source_dir}")
    compiled: list[str] = []
    destinations: set[Path] = set()
    for path in paths:
        try:
            source = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MapFormatError(f"cannot read map JSON source {path}: {exc}") from exc
        if not isinstance(source, dict):
            raise MapFormatError(f"map JSON source must be an object: {path}")
        source_file, doc = _map_document_from_json(source)
        suffix = Path(source_file).suffix.lower()
        try:
            if suffix == ".smp":
                raw = encode_smp(doc)
            elif suffix == ".ssi":
                raw = encode_ssi(doc)
            else:
                raw = encode_client_map(doc)
        except (struct.error, KeyError, TypeError) as exc:
            raise MapFormatError(f"invalid {suffix} source {path}: {exc}") from exc
        relative = path.relative_to(source_dir).with_name(source_file)
        destination = output_dir / relative
        if destination in destinations:
            raise MapFormatError(f"multiple map sources generate the same output: {relative.as_posix()}")
        destinations.add(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        compiled.append(relative.as_posix())
    return compiled


def verify_client_server_collision_pair(client_map: bytes, server_smp: bytes) -> dict[str, Any]:
    """Strictly compare the client movement-property grid with server SMP flags.

    The original installed devt pair uses identical per-cell bytes. Project
    maps can use this check before deployment to ensure client prediction and
    server movement restrictions agree at every coordinate.
    """
    client = decode_client_map(client_map)
    server = decode_smp(server_smp)
    if (client["width"], client["height"]) != (server["width"], server["height"]):
        raise MapFormatError(f"client/server map dimensions differ: {client['width']}x{client['height']} vs "
                             f"{server['width']}x{server['height']}")
    if client["header"]["zone_id"] != server["header"]["zone_id"]:
        raise MapFormatError(f"client/server ZoneID differs: {client['header']['zone_id']} vs "
                             f"{server['header']['zone_id']}")
    mismatches = [(cell["x"], cell["y"], tile["properties"], cell["flags"])
                  for tile, cell in zip(client["tiles"], server["cells"])
                  if tile["properties"] != cell["flags"]]
    if mismatches:
        sample = ", ".join(f"({x},{y}) client=0x{client_flag:02x}/server=0x{server_flag:02x}"
                            for x, y, client_flag, server_flag in mismatches[:10])
        raise MapFormatError(f"client/server collision grids differ at {len(mismatches)} cell(s): {sample}")
    return {"zone_id": client["header"]["zone_id"], "width": client["width"], "height": client["height"],
            "cells": len(client["tiles"]), "matching_cells": len(client["tiles"]), "mismatches": 0}


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise MapFormatError(f"truncated map at byte {self.pos}: need {size} bytes")
        out = self.data[self.pos:self.pos + size]
        self.pos += size
        return out

    def unpack(self, fmt: str) -> tuple[Any, ...]:
        size = struct.calcsize(fmt)
        try:
            out = struct.unpack(fmt, self.take(size))
        except struct.error as exc:
            raise MapFormatError(f"invalid map structure at byte {self.pos}: {exc}") from exc
        return out

    def mstring(self) -> bytes:
        (size,) = self.unpack("<I")
        return self.take(size)


def _mstring(raw: bytes) -> bytes:
    return struct.pack("<I", len(raw)) + raw


def _header(reader: _Reader, client: bool) -> dict[str, Any]:
    version = reader.mstring()
    (zone_id, group_id) = reader.unpack("<HH")
    name = reader.mstring()
    if client:
        # Client ZoneFileHeader supports older files with WORD type/level.
        after_name = reader.pos
        byte_len = int.from_bytes(reader.data[after_name + 2:after_name + 6], "little") if after_name + 6 <= len(reader.data) else 0xFFFFFFFF
        word_len = int.from_bytes(reader.data[after_name + 4:after_name + 8], "little") if after_name + 8 <= len(reader.data) else 0xFFFFFFFF
        byte_ok, word_ok = byte_len <= 65536, word_len <= 65536
        type_width = 1 if byte_ok or not word_ok else 2
        if type_width == 1:
            (zone_type, zone_level) = reader.unpack("<BB")
        else:
            (zone_type, zone_level) = reader.unpack("<HH")
            zone_type, zone_level = zone_type & 0xFF, zone_level & 0xFF
    else:
        (zone_type, zone_level) = reader.unpack("<BB")
        type_width = 1
    description = reader.mstring()
    return {"version": version, "zone_id": zone_id, "zone_group_id": group_id,
            "zone_name": name, "zone_type": zone_type, "zone_level": zone_level,
            "description": description, "type_width": type_width}


def _encode_header(header: dict[str, Any], client: bool) -> bytes:
    type_width = int(header.get("type_width", 1)) if client else 1
    fields = [_mstring(bytes(header["version"])), struct.pack("<HH", int(header["zone_id"]), int(header["zone_group_id"])),
              _mstring(bytes(header["zone_name"]))]
    if type_width == 1:
        fields.append(struct.pack("<BB", int(header["zone_type"]), int(header["zone_level"])))
    elif type_width == 2:
        fields.append(struct.pack("<HH", int(header["zone_type"]), int(header["zone_level"])))
    else:
        raise MapFormatError(f"unsupported zone type field width: {type_width}")
    fields.append(_mstring(bytes(header["description"])))
    return b"".join(fields)


_PORTAL_NAMES = {0: "normal", 1: "slayer", 2: "vampire", 3: "multi_target", 5: "guild", 6: "battle", 7: "ousters"}


def decode_smp(data: bytes) -> dict[str, Any]:
    """Decode server SMP collision/portal grids, retaining unknown tail bytes."""
    r = _Reader(data)
    header = _header(r, client=False)
    (width, height) = r.unpack("<HH")
    if not width or not height or width * height > 16_777_216:
        raise MapFormatError(f"invalid SMP dimensions {width}x{height}")
    cells = []
    for y in range(height):
        for x in range(width):
            (flags,) = r.unpack("<B")
            cell: dict[str, Any] = {"x": x, "y": y, "flags": flags}
            if flags & 0x80:
                (portal_type,) = r.unpack("<B")
                portal: dict[str, Any] = {"type": portal_type,
                                          "type_name": _PORTAL_NAMES.get(portal_type, "unknown")}
                if portal_type in (0, 1, 2, 5, 6, 7):
                    (target_zone, target_x, target_y) = r.unpack("<HBB")
                    portal["targets"] = [{"zone_id": target_zone, "x": target_x, "y": target_y}]
                elif portal_type == 3:
                    (count,) = r.unpack("<B")
                    portal["targets"] = [dict(zip(("zone_id", "x", "y"), r.unpack("<HBB"))) for _ in range(count)]
                else:
                    # Zone::reload consumes only the portal type byte for enum
                    # values it does not handle, sets bAddPortal=false, and
                    # continues at the next cell. Preserve the marker with no
                    # invented payload so later cell boundaries stay exact.
                    portal["targets"] = []
                    portal["engine_behavior"] = "unknown_type_ignored_without_payload"
                cell["portal"] = portal
            cells.append(cell)
    return {"format": "darkeden-server-smp", "version": 1, "header": header,
            "width": width, "height": height, "cells": cells,
            "trailing_bytes": r.take(len(data) - r.pos)}


def encode_smp(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-server-smp" or doc.get("version") != 1:
        raise MapFormatError("unsupported SMP source format")
    width, height = int(doc["width"]), int(doc["height"])
    if len(doc["cells"]) != width * height:
        raise MapFormatError("SMP cell count does not match dimensions")
    out = bytearray(_encode_header(doc["header"], client=False))
    out.extend(struct.pack("<HH", width, height))
    for index, cell in enumerate(doc["cells"]):
        x, y = index % width, index // width
        if (int(cell.get("x", x)), int(cell.get("y", y))) != (x, y):
            raise MapFormatError(f"SMP cells must remain row-major; unexpected cell at index {index}")
        flags = int(cell["flags"])
        out.extend(struct.pack("<B", flags))
        portal = cell.get("portal")
        if flags & 0x80:
            if not portal:
                raise MapFormatError(f"portal flag set without portal data at ({x},{y})")
            portal_type = int(portal["type"])
            out.extend(struct.pack("<B", portal_type))
            targets = portal.get("targets", [])
            if portal_type in (0, 1, 2, 5, 6, 7):
                if len(targets) != 1:
                    raise MapFormatError(f"portal type {portal_type} needs exactly one target")
            elif portal_type == 3:
                if len(targets) > 255:
                    raise MapFormatError("multi-target portal has more than 255 targets")
                out.extend(struct.pack("<B", len(targets)))
            elif targets:
                raise MapFormatError(f"unknown portal type {portal_type} has no engine payload contract")
            for target in targets:
                out.extend(struct.pack("<HBB", int(target["zone_id"]), int(target["x"]), int(target["y"])))
        elif portal:
            raise MapFormatError(f"portal data present without portal flag at ({x},{y})")
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_ssi(data: bytes) -> dict[str, Any]:
    r = _Reader(data)
    (count,) = r.unpack("<i")
    if count < 0 or count > (len(data) - 4) // 5:
        raise MapFormatError(f"invalid SSI rectangle count {count}")
    regions = []
    for _ in range(count):
        (level, left, top, right, bottom) = r.unpack("<BBBBB")
        regions.append({"level": level, "left": left, "top": top, "right": right, "bottom": bottom})
    return {"format": "darkeden-server-ssi", "version": 1, "regions": regions,
            "trailing_bytes": r.take(len(data) - r.pos)}


def encode_ssi(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-server-ssi" or doc.get("version") != 1:
        raise MapFormatError("unsupported SSI source format")
    regions = doc["regions"]
    if len(regions) > 2_147_483_647:
        raise MapFormatError("too many SSI regions")
    out = bytearray(struct.pack("<i", len(regions)))
    for region in regions:
        vals = [int(region[k]) for k in ("level", "left", "top", "right", "bottom")]
        if vals[1] > vals[3] or vals[2] > vals[4]:
            raise MapFormatError("SSI region has inverted bounds")
        out.extend(struct.pack("<BBBBB", *vals))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def decode_client_map(data: bytes) -> dict[str, Any]:
    """Decode client MAP tiles and image objects using the client zone parser layout."""
    r = _Reader(data)
    header = _header(r, client=True)
    (tile_fp, object_fp) = r.unpack("<II")
    (width, height) = r.unpack("<HH")
    if not width or not height or width * height > 16_777_216:
        raise MapFormatError(f"invalid client MAP dimensions {width}x{height}")
    tiles = []
    for y in range(height):
        for x in range(width):
            (sprite_id, properties, light) = r.unpack("<HBB")
            tiles.append({"x": x, "y": y, "sprite_id": sprite_id, "properties": properties, "light": light})
    (object_count,) = r.unpack("<i")
    if object_count < 0 or object_count > (len(data) - r.pos) // 30:
        raise MapFormatError(f"invalid client MAP object count {object_count}")
    objects = []
    for _ in range(object_count):
        (outer_type, inner_type, instance_id, sector_x, sector_y, image_object_id, sprite_id,
         pixel_x, pixel_y, viewpoint, is_animation, trans_flags) = r.unpack("<BBIHHIHiiHBB")
        if outer_type not in (3, 4, 5, 6, 7):
            raise MapFormatError(f"unsupported client MAP image object type {outer_type}")
        extra: dict[str, Any] = {}
        if outer_type in (5, 6, 7):
            (frame_id, max_frame, blt_type, direction, sound_frame, sound_id, loop,
             min_delay, max_delay, start_hour, end_hour) = r.unpack("<HBBBBHBIIBB")
            extra.update(frame_id=frame_id, max_frame=max_frame, blt_type=blt_type,
                         direction=direction, sound_frame=sound_frame, sound_id=sound_id,
                         loop=loop, min_delay=min_delay, max_delay=max_delay,
                         start_hour=start_hour, end_hour=end_hour)
            if outer_type == 7:
                (extra["interaction_type"],) = r.unpack("<H")
        (position_count,) = r.unpack("<H")
        positions = [dict(zip(("x", "y"), r.unpack("<HH"))) for _ in range(position_count)]
        objects.append({"type": outer_type, "inner_type": inner_type, "instance_id": instance_id,
                        "sector_x": sector_x, "sector_y": sector_y, "image_object_id": image_object_id,
                        "sprite_id": sprite_id, "pixel_x": pixel_x, "pixel_y": pixel_y,
                        "viewpoint": viewpoint, "is_animation": is_animation, "trans_flags": trans_flags,
                        "extra": extra, "positions": positions})
    trailing = r.take(len(data) - r.pos)
    return {"format": "darkeden-client-map", "version": 1, "header": header,
            "tile_file_position": tile_fp, "object_file_position": object_fp,
            "width": width, "height": height, "tiles": tiles, "objects": objects,
            "trailing_bytes": trailing}


def encode_client_map(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-client-map" or doc.get("version") != 1:
        raise MapFormatError("unsupported client MAP source format")
    width, height = int(doc["width"]), int(doc["height"])
    if len(doc["tiles"]) != width * height:
        raise MapFormatError("client MAP tile count does not match dimensions")
    out = bytearray(_encode_header(doc["header"], client=True))
    out.extend(struct.pack("<IIHH", int(doc["tile_file_position"]), int(doc["object_file_position"]), width, height))
    for index, tile in enumerate(doc["tiles"]):
        x, y = index % width, index // width
        if (int(tile.get("x", x)), int(tile.get("y", y))) != (x, y):
            raise MapFormatError(f"client MAP tiles must remain row-major; unexpected tile at index {index}")
        out.extend(struct.pack("<HBB", int(tile["sprite_id"]), int(tile["properties"]), int(tile["light"])))
    objects = doc["objects"]
    out.extend(struct.pack("<i", len(objects)))
    for obj in objects:
        out.extend(struct.pack("<BBIHHIHiiHBB", int(obj["type"]), int(obj["inner_type"]),
                               int(obj["instance_id"]), int(obj["sector_x"]), int(obj["sector_y"]),
                               int(obj["image_object_id"]), int(obj["sprite_id"]), int(obj["pixel_x"]),
                               int(obj["pixel_y"]), int(obj["viewpoint"]), int(obj["is_animation"]),
                               int(obj["trans_flags"])))
        extra = obj.get("extra", {})
        if int(obj["type"]) in (5, 6, 7):
            out.extend(struct.pack("<HBBBBHBIIBB", int(extra["frame_id"]), int(extra["max_frame"]),
                                   int(extra["blt_type"]), int(extra["direction"]), int(extra["sound_frame"]),
                                   int(extra["sound_id"]), int(extra["loop"]), int(extra["min_delay"]),
                                   int(extra["max_delay"]), int(extra["start_hour"]), int(extra["end_hour"])))
            if int(obj["type"]) == 7:
                out.extend(struct.pack("<H", int(extra["interaction_type"])))
        positions = obj["positions"]
        if len(positions) > 65535:
            raise MapFormatError("client MAP object has more than 65535 occupied positions")
        out.extend(struct.pack("<H", len(positions)))
        for position in positions:
            out.extend(struct.pack("<HH", int(position["x"]), int(position["y"])))
    out.extend(bytes(doc.get("trailing_bytes", b"")))
    return bytes(out)


def verify_client_map_roundtrips(root: Path) -> tuple[int, int]:
    """Losslessly decode/re-encode every client MAP below an install or Data root.

    Returns the number of maps checked and total input bytes. A malformed map,
    unsupported variant, or byte mismatch fails the verification with its path.
    """
    root = Path(root)
    candidates = [root, root / "Data", root / "DARKEDEN" / "Data",
                  root / "DARKEDEN" / "DARKEDEN" / "Data"]
    data_root = next((candidate for candidate in candidates
                      if candidate.is_dir() and (candidate.name.casefold() == "data"
                                                  or (candidate / "Map").is_dir())), None)
    if data_root is None:
        raise MapFormatError(f"no installed client Data directory found below {root}")
    map_files = sorted(path for path in data_root.rglob("*")
                       if path.is_file() and path.suffix.casefold() == ".map")
    if not map_files:
        raise MapFormatError(f"no client .map files found below {data_root}")
    total_bytes = 0
    failures = []
    for path in map_files:
        raw = path.read_bytes()
        total_bytes += len(raw)
        try:
            rebuilt = encode_client_map(decode_client_map(raw))
        except MapFormatError as exc:
            failures.append(f"{path.relative_to(data_root).as_posix()}: decode/encode failed: {exc}")
            continue
        if rebuilt != raw:
            mismatch = next((index for index, (a, b) in enumerate(zip(raw, rebuilt)) if a != b), None)
            failures.append(f"{path.relative_to(data_root).as_posix()}: byte mismatch at offset {mismatch}; "
                            f"input={len(raw)} bytes rebuilt={len(rebuilt)} bytes")
    if failures:
        preview = "; ".join(failures[:10])
        if len(failures) > 10:
            preview += f"; and {len(failures) - 10} more failure(s)"
        raise MapFormatError(f"{len(failures)} of {len(map_files)} client MAP file(s) failed verification: {preview}")
    return len(map_files), total_bytes


def inspect_map_bytes(data: bytes, suffix: str) -> dict[str, Any]:
    """Return compact map facts for the generated catalog."""
    suffix = suffix.lower()
    if suffix == ".smp":
        doc = decode_smp(data)
        cells = doc["cells"]
        portals = [{"x": cell["x"], "y": cell["y"], **cell["portal"]}
                   for cell in cells if cell.get("portal")]
        flags = Counter(cell["flags"] for cell in cells)
        return {"format": doc["format"], "decode_status": "verified", "zone_id": doc["header"]["zone_id"],
                "zone_group_id": doc["header"]["zone_group_id"], "zone_name_bytes": doc["header"]["zone_name"].hex(),
                "version_bytes": doc["header"]["version"].hex(), "zone_type": doc["header"]["zone_type"],
                "zone_level": doc["header"]["zone_level"], "description_bytes": doc["header"]["description"].hex(),
                "width": doc["width"], "height": doc["height"], "cell_count": len(cells),
                "collision_cells": sum(bool(c["flags"] & 0x07) for c in cells),
                "movement_flag_counts": {f"0x{k:02X}": v for k, v in sorted(flags.items())},
                "portal_count": len(portals), "portals": portals, "trailing_bytes": len(doc["trailing_bytes"]),
                "codec_sha256": hashlib.sha256(encode_smp(doc)).hexdigest()}
    if suffix == ".ssi":
        doc = decode_ssi(data)
        return {"format": doc["format"], "decode_status": "verified", "region_count": len(doc["regions"]),
                "regions": doc["regions"], "trailing_bytes": len(doc["trailing_bytes"]),
                "codec_sha256": hashlib.sha256(encode_ssi(doc)).hexdigest()}
    if suffix == ".map":
        doc = decode_client_map(data)
        sprites = Counter(str(tile["sprite_id"]) for tile in doc["tiles"])
        properties = Counter(str(tile["properties"]) for tile in doc["tiles"])
        lights = Counter(str(tile["light"]) for tile in doc["tiles"])
        objects = Counter(str(obj["sprite_id"]) for obj in doc["objects"])
        return {"format": doc["format"], "decode_status": "verified", "zone_id": doc["header"]["zone_id"],
                "zone_group_id": doc["header"]["zone_group_id"], "zone_type": doc["header"]["zone_type"],
                "zone_level": doc["header"]["zone_level"], "width": doc["width"], "height": doc["height"],
                "tile_count": len(doc["tiles"]), "placed_object_count": len(doc["objects"]),
                "tile_sprite_ids": dict(sprites), "tile_property_values": dict(properties),
                "tile_light_values": dict(lights), "object_sprite_ids": dict(objects),
                "object_types": dict(Counter(str(obj["type"]) for obj in doc["objects"])),
                "object_instances": [{"type": obj["type"], "instance_id": obj["instance_id"],
                                      "image_object_id": obj["image_object_id"], "sprite_id": obj["sprite_id"],
                                      "sector_x": obj["sector_x"], "sector_y": obj["sector_y"],
                                      "pixel_x": obj["pixel_x"], "pixel_y": obj["pixel_y"],
                                      "viewpoint": obj["viewpoint"], "is_animation": obj["is_animation"],
                                      "trans_flags": obj["trans_flags"], "extra": obj["extra"],
                                      "positions": obj["positions"]} for obj in doc["objects"]],
                "trailing_bytes": len(doc["trailing_bytes"]),
                "codec_sha256": hashlib.sha256(encode_client_map(doc)).hexdigest()}
    raise MapFormatError(f"no map codec for {suffix}")
