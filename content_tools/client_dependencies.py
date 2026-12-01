"""Resolve cross-file client creature visual associations.

The legacy client treats an NPCID received in GCAddNPC as a Creature.inf row
index, then resolves that row's sprite types through CreatureSprite.inf. This
module exposes that runtime dependency chain for authoring and validation.
"""
from __future__ import annotations

from .client_creature import ContentError as CreatureContentError, creature_entry
from .client_npc import ContentError as SpriteContentError, creature_sprite_entry
from .visual import VisualFormatError, decode_creature_frame_pack


class ContentError(ValueError):
    pass


def resolve_creature_visual_dependencies(
    creature_info: bytes,
    creature_sprite_info: bytes,
    creature_id: int,
) -> dict[str, object]:
    """Resolve a creature/NPC identity to all CreatureSprite frame records.

    The returned associations are the table-driven body dependencies. This
    does not claim that the referenced frame or sprite records exist in the
    installed binary packs; callers must verify those pack/index artifacts
    separately.
    """
    try:
        creature = creature_entry(creature_info, creature_id)
        sprites = [creature_sprite_entry(creature_sprite_info, sprite_type)
                   for sprite_type in creature["sprite_types"]]
    except (CreatureContentError, SpriteContentError) as exc:
        raise ContentError(str(exc)) from exc
    if not sprites:
        raise ContentError(f"creature id {creature_id} has no sprite types")
    if any(sprite["frame_id"] == 0xFFFF for sprite in sprites):
        raise ContentError(f"creature id {creature_id} resolves to a null frame")
    return {
        "creature_id": creature_id,
        "name": creature["name"],
        "tribe": creature["tribe"],
        "sprite_types": list(creature["sprite_types"]),
        "frames": sprites,
    }


def validate_creature_facing_direction(
    creature_info: bytes,
    creature_sprite_info: bytes,
    creature_frame_pack: bytes,
    creature_id: int,
    direction: int,
    action: int = 0,
) -> dict[str, object]:
    """Verify the selected action/direction has frames for every body frame.

    The legacy NPC add handler initializes a new NPC in ACTION_STAND (0) and
    copies its packet direction directly into the current render direction.
    Other callers may supply a different action. This validates the binary
    dependencies used to create a clickable screen rectangle, not just table
    identity associations.
    """
    if direction < 0 or direction > 7:
        raise ContentError(f"creature direction {direction} is outside the client range 0..7")
    if action < 0:
        raise ContentError(f"creature action {action} is invalid")
    associations = resolve_creature_visual_dependencies(
        creature_info, creature_sprite_info, creature_id)
    try:
        frame_doc = decode_creature_frame_pack(creature_frame_pack)
    except VisualFormatError as exc:
        raise ContentError(f"invalid Creature.cfpk: {exc}") from exc

    result = dict(associations)
    checked: list[dict[str, int]] = []
    for sprite in associations["frames"]:
        frame_id = int(sprite["frame_id"])
        if frame_id >= len(frame_doc["creatures"]):
            raise ContentError(
                f"creature id {creature_id} sprite type {sprite['sprite_type']} references "
                f"frame id {frame_id}, outside Creature.cfpk size {len(frame_doc['creatures'])}")
        frame_creature = frame_doc["creatures"][frame_id]
        if action >= len(frame_creature["actions"]):
            raise ContentError(
                f"frame id {frame_id} has no action {action} for creature id {creature_id}")
        directions = frame_creature["actions"][action]["directions"]
        if direction >= len(directions):
            raise ContentError(
                f"frame id {frame_id} action {action} has no direction {direction} "
                f"for creature id {creature_id}")
        frame_count = len(directions[direction]["frames"])
        if frame_count == 0:
            raise ContentError(
                f"creature id {creature_id} sprite type {sprite['sprite_type']} resolves to "
                f"frame id {frame_id}, but action {action} direction {direction} has no frames")
        checked.append({"sprite_type": int(sprite["sprite_type"]),
                        "frame_id": frame_id, "frame_count": frame_count})
    result.update({"action": action, "direction": direction,
                   "direction_frames": checked})
    return result
