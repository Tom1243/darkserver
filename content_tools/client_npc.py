"""Read and extend the client's NPC.inf metadata table losslessly."""
from __future__ import annotations

import struct


class ContentError(ValueError):
    pass


def _read_string(data: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(data):
        raise ContentError(f"truncated NPC.inf string length at {offset}")
    (size,) = struct.unpack_from("<i", data, offset)
    offset += 4
    if size < 0 or size > 65536 or offset + size > len(data):
        raise ContentError(f"invalid NPC.inf string length {size} at {offset - 4}")
    return data[offset:offset + size], offset + size


def _read_table(data: bytes) -> tuple[list[dict[str, object]], int]:
    if len(data) < 4:
        raise ContentError("NPC.inf is too short")
    (count,) = struct.unpack_from("<i", data)
    if count < 0 or count > (len(data) - 4) // 16:
        raise ContentError(f"invalid NPC.inf entry count {count}")
    offset = 4
    entries: list[dict[str, object]] = []
    seen: set[int] = set()
    for index in range(count):
        if offset + 8 > len(data):
            raise ContentError(f"truncated NPC.inf record {index}")
        (npc_id,) = struct.unpack_from("<I", data, offset)
        offset += 4
        if npc_id in seen:
            raise ContentError(f"duplicate NPC.inf ID {npc_id}")
        seen.add(npc_id)
        name, offset = _read_string(data, offset)
        if offset + 4 > len(data):
            raise ContentError(f"truncated NPC.inf shop count for ID {npc_id}")
        (shop_count,) = struct.unpack_from("<i", data, offset)
        offset += 4
        if shop_count < 0 or shop_count > (len(data) - offset) // 4:
            raise ContentError(f"invalid NPC.inf shop count {shop_count} for ID {npc_id}")
        shops = list(struct.unpack_from("<" + "I" * shop_count, data, offset)) if shop_count else []
        offset += shop_count * 4
        description, offset = _read_string(data, offset)
        if offset + 4 > len(data):
            raise ContentError(f"truncated NPC.inf SpriteID for ID {npc_id}")
        (sprite_id,) = struct.unpack_from("<i", data, offset)
        offset += 4
        entries.append({"id": npc_id, "name": name, "shops": shops,
                        "description": description, "sprite_id": sprite_id})
    return entries, offset


def npc_info_entry(data: bytes, npc_id: int) -> dict[str, object]:
    """Return the MNPCTable record keyed by NPCID."""
    entries, offset = _read_table(data)
    if offset != len(data):
        raise ContentError(f"unexpected NPC.inf tail ({len(data) - offset} bytes)")
    for entry in entries:
        if entry["id"] == npc_id:
            return entry
    raise ContentError(f"NPC.inf ID {npc_id} is unavailable")


def npc_info_entries(data: bytes) -> list[dict[str, object]]:
    """Decode all metadata identities for shared dependency indexing."""
    entries, offset = _read_table(data)
    if offset != len(data):
        raise ContentError(f"unexpected NPC.inf tail ({len(data) - offset} bytes)")
    return entries


def append_npc_info(data: bytes, npc_id: int, name: str,
                    template_id: int, description: str) -> bytes:
    """Append an NPC metadata row using a known same-sprite portrait mapping."""
    entries, offset = _read_table(data)
    if offset != len(data):
        raise ContentError(f"unexpected NPC.inf tail ({len(data) - offset} bytes)")
    by_id = {int(entry["id"]): entry for entry in entries}
    if npc_id in by_id:
        raise ContentError(f"NPC.inf ID {npc_id} already exists")
    if template_id not in by_id:
        raise ContentError(f"NPC.inf template ID {template_id} is unavailable")
    template = by_id[template_id]
    try:
        name_bytes = name.encode("cp949")
        description_bytes = description.encode("cp949")
    except UnicodeEncodeError as exc:
        raise ContentError("NPC.inf strings must be representable in the client's CP949 encoding") from exc
    sprite_id = int(template["sprite_id"])
    if sprite_id < 0:
        raise ContentError(f"NPC.inf template {template_id} has no dialogue portrait")
    row = bytearray(struct.pack("<I", npc_id))
    row.extend(struct.pack("<i", len(name_bytes)))
    row.extend(name_bytes)
    row.extend(struct.pack("<i", 0))  # MangKeeper has no shop templates.
    row.extend(struct.pack("<i", len(description_bytes)))
    row.extend(description_bytes)
    row.extend(struct.pack("<i", sprite_id))
    return struct.pack("<i", len(entries) + 1) + data[4:] + bytes(row)


def creature_sprite_entry(data: bytes, sprite_type: int) -> dict[str, int]:
    """Read the fixed width CreatureSprite.inf row consumed by the client."""
    if len(data) < 4:
        raise ContentError("CreatureSprite.inf is too short")
    (count,) = struct.unpack_from("<i", data)
    stride = struct.calcsize("<HiiHHHHB")
    if count < 0 or count > (len(data) - 4) // stride:
        raise ContentError(f"invalid CreatureSprite.inf entry count {count}")
    if sprite_type < 0 or sprite_type >= count:
        raise ContentError(f"sprite type {sprite_type} outside table size {count}")
    offset = 4 + sprite_type * stride
    frame, sprite_fp, shadow_fp, first, last, shadow_first, shadow_last, flags = struct.unpack_from(
        "<HiiHHHHB", data, offset)
    return {"sprite_type": sprite_type, "frame_id": frame,
            "sprite_file_position": sprite_fp, "shadow_file_position": shadow_fp,
            "first_sprite_id": first, "last_sprite_id": last,
            "first_shadow_sprite_id": shadow_first,
            "last_shadow_sprite_id": shadow_last, "flags": flags}
