"""Lossless editor for the installed client's binary Data/Info/Zone.inf table.

The layout mirrors CZoneTable and ZONETABLE_INFO SaveToFile/LoadFromFile in
the client source. Text-like MString fields are emitted as ASCII when safe;
legacy non-ASCII bytes remain explicitly represented as hex.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any


class ClientZoneFormatError(ValueError):
    pass


class _Reader:
    def __init__(self, raw: bytes):
        self.raw = raw
        self.pos = 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.raw):
            raise ClientZoneFormatError(f"truncated Zone.inf at byte {self.pos}; need {size} bytes")
        value = self.raw[self.pos:self.pos + size]
        self.pos += size
        return value

    def unpack(self, fmt: str) -> tuple[Any, ...]:
        try:
            return struct.unpack(fmt, self.take(struct.calcsize(fmt)))
        except struct.error as exc:
            raise ClientZoneFormatError(f"invalid Zone.inf record at byte {self.pos}: {exc}") from exc

    def string(self) -> bytes:
        (size,) = self.unpack("<I")
        if size > 65536:
            raise ClientZoneFormatError(f"unreasonable MString length {size} at byte {self.pos - 4}")
        return self.take(size)


def decode_client_zone_table(raw: bytes) -> dict[str, Any]:
    reader = _Reader(raw)
    (count,) = reader.unpack("<i")
    if count < 0 or count > (len(raw) - 4) // 24:
        raise ClientZoneFormatError(f"invalid Zone.inf entry count {count}")
    entries = []
    seen: set[int] = set()
    for index in range(count):
        zone_id = reader.unpack("<H")[0]
        if zone_id in seen:
            raise ClientZoneFormatError(f"duplicate client zone ID {zone_id} at entry {index}")
        seen.add(zone_id)
        name = reader.string()
        (property_value, music_slayer, music_vampire) = reader.unpack("<BHH")
        filename, info_filename, teen_filename = reader.string(), reader.string(), reader.string()
        (sound_count,) = reader.unpack("<i")
        if sound_count < 0 or sound_count > (len(raw) - reader.pos) // 2:
            raise ClientZoneFormatError(f"invalid sound count {sound_count} for zone {zone_id}")
        sounds = [reader.unpack("<H")[0] for _ in range(sound_count)]
        (safety, creature_color_set, minimap_sprite_id, holy_land, chat_mask_by_race,
         cannot_attack_in_safe, cannot_use_special_item, competence_zone, pk_type) = reader.unpack("<BHHBBBBBB")
        entries.append({"id": zone_id, "name": name, "property": property_value,
                        "music_slayer": music_slayer, "music_vampire": music_vampire,
                        "filename": filename, "info_filename": info_filename,
                        "teen_filename": teen_filename, "sounds": sounds,
                        "safety": safety, "creature_color_set": creature_color_set,
                        "minimap_sprite_id": minimap_sprite_id, "holy_land": holy_land,
                        "chat_mask_by_race": chat_mask_by_race,
                        "cannot_attack_in_safe": cannot_attack_in_safe,
                        "cannot_use_special_item": cannot_use_special_item,
                        "competence_zone": competence_zone, "pk_type": pk_type})
    return {"format": "darkeden-client-zone-table", "version": 1,
            "entries": entries, "trailing_bytes": reader.take(len(raw) - reader.pos)}


def _string_bytes(value: Any, field: str) -> bytes:
    if isinstance(value, str):
        try:
            raw = value.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ClientZoneFormatError(f"{field} must be ASCII text or an explicit {{bytes_hex}} value") from exc
    elif isinstance(value, dict) and set(value) == {"bytes_hex"} and isinstance(value["bytes_hex"], str):
        try:
            raw = bytes.fromhex(value["bytes_hex"])
        except ValueError as exc:
            raise ClientZoneFormatError(f"{field}.bytes_hex is invalid") from exc
    elif isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    else:
        raise ClientZoneFormatError(f"{field} must be ASCII text or an explicit {{bytes_hex}} value")
    if len(raw) > 65536:
        raise ClientZoneFormatError(f"{field} exceeds the client MString limit")
    return raw


def encode_client_zone_table(doc: dict[str, Any]) -> bytes:
    if doc.get("format") != "darkeden-client-zone-table" or doc.get("version") != 1:
        raise ClientZoneFormatError("unsupported client zone table source format")
    entries = doc.get("entries")
    if not isinstance(entries, list) or len(entries) > 1_000_000:
        raise ClientZoneFormatError("client zone table entries must be a bounded list")
    ids = [int(entry["id"]) for entry in entries]
    if len(ids) != len(set(ids)):
        raise ClientZoneFormatError("client zone IDs must be unique")
    out = bytearray(struct.pack("<i", len(entries)))
    for entry in entries:
        try:
            out.extend(struct.pack("<H", int(entry["id"])))
            for field in ("name",):
                value = _string_bytes(entry[field], field)
                out.extend(struct.pack("<I", len(value)))
                out.extend(value)
            out.extend(struct.pack("<BHH", int(entry["property"]), int(entry["music_slayer"]),
                                   int(entry["music_vampire"])))
            for field in ("filename", "info_filename", "teen_filename"):
                value = _string_bytes(entry[field], field)
                out.extend(struct.pack("<I", len(value)))
                out.extend(value)
            sounds = [int(sound) for sound in entry["sounds"]]
            out.extend(struct.pack("<i", len(sounds)))
            if sounds:
                out.extend(struct.pack("<" + "H" * len(sounds), *sounds))
            out.extend(struct.pack("<BHHBBBBBB", int(entry["safety"]), int(entry["creature_color_set"]),
                                   int(entry["minimap_sprite_id"]), int(entry["holy_land"]),
                                   int(entry["chat_mask_by_race"]), int(entry["cannot_attack_in_safe"]),
                                   int(entry["cannot_use_special_item"]), int(entry["competence_zone"]),
                                   int(entry["pk_type"])))
        except (KeyError, TypeError, struct.error) as exc:
            raise ClientZoneFormatError(f"invalid client zone entry {entry.get('id', '?')}: {exc}") from exc
    trailing = doc.get("trailing_bytes", b"")
    if isinstance(trailing, str):
        try:
            trailing = bytes.fromhex(trailing)
        except ValueError as exc:
            raise ClientZoneFormatError("trailing_bytes must be bytes or hex") from exc
    out.extend(bytes(trailing))
    return bytes(out)


def export_client_zone_source(binary_path: Path, json_path: Path) -> None:
    """Export installed Zone.inf with editable ASCII fields and raw-byte fallback."""
    doc = decode_client_zone_table(Path(binary_path).read_bytes())
    for entry in doc["entries"]:
        for field in ("name", "filename", "info_filename", "teen_filename"):
            raw = entry[field]
            try:
                entry[field] = raw.decode("ascii")
            except UnicodeDecodeError:
                entry[field] = {"bytes_hex": raw.hex()}
    doc["trailing_bytes"] = doc["trailing_bytes"].hex()
    output = Path(json_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def compile_client_zone_source(json_path: Path, binary_path: Path) -> None:
    source = Path(json_path)
    doc = json.loads(source.read_text(encoding="utf-8"))
    out = Path(binary_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(encode_client_zone_table(doc))
