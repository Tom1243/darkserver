"""Resolve and catalog cross-file installed-client resource dependencies.

The legacy client treats an NPCID received in GCAddNPC as a Creature.inf row
index, then resolves that row's sprite types through CreatureSprite.inf. This
module exposes that runtime dependency chain for authoring and validation.
"""
from __future__ import annotations

import re
from pathlib import Path

from .client_creature import (ContentError as CreatureContentError, creature_entry,
                              iter_creature_entries)
from .client_npc import (ContentError as SpriteContentError, creature_sprite_entry,
                         npc_info_entries)
from .client_zone import ClientZoneFormatError, decode_client_zone_table
from .maps import MapFormatError, decode_client_map
from .visual import (VisualFormatError, decode_animation_object_frame_pack,
                     decode_creature_frame_pack)


class ContentError(ValueError):
    pass


def resolve_client_path(client_root: Path, relative: str) -> Path:
    """Resolve a root-relative client path with Windows-style case folding.

    Installed clients are normally on case-insensitive Windows filesystems,
    while catalogs are often generated on Linux from extracted archives whose
    first directory happens to be named ``data`` instead of ``Data``. Walk
    components case-insensitively only when the exact spelling is absent.
    """
    normalized = relative.replace("\\", "/").lstrip("/")
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        return client_root / normalized
    current = client_root
    for part in parts:
        exact = current / part
        if exact.exists():
            current = exact
            continue
        if not current.is_dir():
            return exact
        match = next((child for child in current.iterdir() if child.name.casefold() == part.casefold()), None)
        if match is None:
            return exact
        current = match
    return current


def parse_file_def(data: bytes) -> dict[str, str]:
    """Parse the client's Properties-style FileDef.inf as key/path pairs.

    This deliberately returns declarations only. Whether a property is used
    by a particular runtime path must be established from its consumer.
    Commented declarations are ignored.
    """
    result: dict[str, str] = {}
    for line_number, raw_line in enumerate(data.decode("latin1").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        match = re.match(r"^([^:=]+?)\s*:\s*(.*?)\s*$", line)
        if not match:
            continue
        key, value = match.group(1).strip(), match.group(2).strip()
        if key in result:
            raise ContentError(f"duplicate FileDef.inf property {key!r} at line {line_number}")
        if value:
            result[key] = value.replace("\\\\", "\\")
    return result


def add_installed_client_dependencies(
    client_root: Path,
    entities: dict[str, dict[str, object]],
    edges: list[dict[str, str]],
    unresolved: list[dict[str, str]],
    server_zone_ids: set[str],
) -> dict[str, int]:
    """Index explicit installed-client path and zone/map relationships.

    Catalog nodes for individual Zone.inf records carry only identity and
    provenance. Decoded fields remain available from ``client_zone`` codecs.
    """
    def edge(source: str, target: str, relation: str, status: str = "verified",
             evidence: str | None = None) -> None:
        row = {"from": source, "to": target, "relation": relation, "status": status}
        if evidence:
            row["evidence"] = evidence
        edges.append(row)

    map_links = 0

    def result(file_def_paths: int = 0, zone_records: int | None = None) -> dict[str, int]:
        return {"file_def_paths": file_def_paths,
                "client_zone_records": (sum(key.startswith("client-zone-record:") for key in entities)
                                         if zone_records is None else zone_records),
                "client_zone_map_links": map_links,
                "client_creature_records": sum(key.startswith("client-creature-record:") for key in entities),
                "client_npc_records": sum(key.startswith("client-npc-record:") for key in entities)}

    file_entities = {str(value.get("source", "")).replace("\\", "/").casefold(): key
                     for key, value in entities.items()
                     if key.startswith("file:client-install:")}
    info_rel = "Data/Info/FileDef.inf"
    file_def_id = file_entities.get(info_rel.casefold())
    if not file_def_id:
        return result()
    file_def_path = resolve_client_path(client_root, info_rel)
    if not file_def_path.is_file():
        unresolved.append({"source": file_def_id, "reference": info_rel,
                           "field": "FileDef.inf", "reason": "catalog asset path is absent from installed client root"})
        return result()
    try:
        properties = parse_file_def(file_def_path.read_bytes())
    except (OSError, ContentError) as exc:
        unresolved.append({"source": file_def_id, "reference": info_rel,
                           "field": "FileDef.inf", "reason": f"cannot parse client path declarations: {exc}"})
        return result()

    resolved_paths = 0
    for key, value in properties.items():
        # Keep resource lookup exact and client-root-relative after slash
        # normalization. Do not infer an active filename from same-stem data.
        relative = value.replace("\\", "/").lstrip("/")
        if not relative.casefold().startswith("data/"):
            continue
        target = file_entities.get(relative.casefold())
        if target:
            edge(file_def_id, target, "configures_client_resource",
                 evidence=f"FileDef.inf property {key} names this exact path")
            resolved_paths += 1
        else:
            unresolved.append({"source": file_def_id, "reference": value,
                               "field": key, "reason": "declared client resource path is absent from the installed Data tree"})

    def configured_asset(property_name: str) -> tuple[str, dict[str, object]] | None:
        value = properties.get(property_name)
        if not value:
            return None
        relative = value.replace("\\", "/").lstrip("/")
        target = file_entities.get(relative.casefold())
        if not target:
            return None
        return target, entities[target]

    def add_record(record_id: str, source_path: str, identity: int, target_file: str) -> None:
        entities[record_id] = {"kind": "client_definition_record", "source": source_path,
                               "logical_root": "client-install", "record_id": str(identity)}
        edge(record_id, target_file, "record_in_client_resource",
             evidence="record identity and fields decoded by the matching client table parser")

    creature_rel = "Data/Info/Creature.inf"
    creature_file = file_entities.get(creature_rel.casefold())
    creature_sprite_rel = "Data/Info/CreatureSprite.inf"
    creature_sprite_file = file_entities.get(creature_sprite_rel.casefold())
    if creature_file and creature_sprite_file:
        try:
            creature_rows = list(iter_creature_entries(resolve_client_path(client_root, creature_rel).read_bytes()))
            sprite_table = resolve_client_path(client_root, creature_sprite_rel).read_bytes()
            sprite_pack = configured_asset("FILE_ISPRITE_CREATURE")
            frame_pack = configured_asset("FILE_CFRAME_CREATURE")
            for creature in creature_rows:
                creature_id = int(creature["id"])
                record_id = f"client-creature-record:{creature_rel}:{creature_id}"
                add_record(record_id, creature_rel, creature_id, creature_file)
                for sprite_type in creature["sprite_types"]:
                    sprite_type = int(sprite_type)
                    sprite_record = f"client-creature-sprite-record:{creature_sprite_rel}:{sprite_type}"
                    if sprite_record not in entities:
                        add_record(sprite_record, creature_sprite_rel, sprite_type, creature_sprite_file)
                        sprite_entry = creature_sprite_entry(sprite_table, sprite_type)
                        frame_id = int(sprite_entry["frame_id"])
                        if frame_id != 0xFFFF and frame_pack:
                            frame_file_id, frame_file = frame_pack
                            frame_model = frame_file.get("visual_model", {})
                            frame_count = int(frame_model.get("creature_count", 0))
                            if frame_model.get("decode_status") == "verified" and frame_id < frame_count:
                                frame_record = f"client-creature-frame-record:{frame_file.get('source')}:{frame_id}"
                                entities.setdefault(frame_record, {"kind": "client_definition_record",
                                                                    "source": str(frame_file.get("source")),
                                                                    "logical_root": "client-install",
                                                                    "record_id": str(frame_id)})
                                edge(sprite_record, frame_record, "uses_creature_frame",
                                     evidence="CreatureSprite.inf FrameID indexes the configured Creature.cfpk")
                                edge(frame_record, frame_file_id, "record_in_client_resource",
                                     evidence="frame record decoded by the active Creature.cfpk codec")
                            elif frame_model.get("decode_status") == "verified":
                                unresolved.append({"source": sprite_record, "reference": str(frame_id),
                                                   "field": "FrameID", "reason": f"frame id is outside configured Creature.cfpk ({frame_count} records)"})
                        elif frame_id != 0xFFFF:
                            unresolved.append({"source": sprite_record, "reference": "FILE_CFRAME_CREATURE",
                                               "field": "FrameID", "reason": "active Creature.cfpk is not declared or present in FileDef.inf"})
                    edge(record_id, sprite_record, "uses_creature_sprite_type",
                         evidence="Creature.inf sprite type selects the same row index in CreatureSprite.inf")
                    if sprite_pack:
                        pack_file_id, pack_file = sprite_pack
                        sprite_info = creature_sprite_entry(sprite_table, sprite_type)
                        last = int(sprite_info["last_sprite_id"])
                        sprite_model = pack_file.get("visual_model", {})
                        sprite_count = int(sprite_model.get("sprite_count", 0))
                        if sprite_model.get("decode_status") == "verified" and last >= sprite_count:
                            unresolved.append({"source": sprite_record, "reference": str(last),
                                               "field": "last_sprite_id", "reason": f"sprite range exceeds configured Creature.ispk ({sprite_count} records)"})
                        else:
                            edge(sprite_record, pack_file_id, "uses_configured_creature_sprite_pack",
                                 evidence="FileDef.inf selects the pack and CreatureSprite.inf declares the sprite range")
        except (OSError, CreatureContentError, SpriteContentError) as exc:
            unresolved.append({"source": creature_file, "reference": creature_rel,
                               "field": "Creature.inf dependencies", "reason": f"client identity chain could not be decoded: {exc}"})

    npc_rel = "Data/Info/NPC.inf"
    npc_file = file_entities.get(npc_rel.casefold())
    face_pack = configured_asset("FILE_SPRITE_NPCFACE")
    if npc_file:
        try:
            for npc in npc_info_entries(resolve_client_path(client_root, npc_rel).read_bytes()):
                npc_id = int(npc["id"])
                npc_record = f"client-npc-record:{npc_rel}:{npc_id}"
                add_record(npc_record, npc_rel, npc_id, npc_file)
                creature_record = f"client-creature-record:{creature_rel}:{npc_id}"
                if creature_record in entities:
                    edge(npc_record, creature_record, "shares_npcid_creature_identity",
                         evidence="client NPC table metadata and world creature table are both indexed by NPCID")
                else:
                    unresolved.append({"source": npc_record, "reference": str(npc_id),
                                       "field": "NPCID/Creature.inf", "reason": "NPC metadata ID has no Creature.inf world-model row"})
                if face_pack:
                    face_file_id, face_file = face_pack
                    sprite_id = int(npc["sprite_id"])
                    visual_model = face_file.get("visual_model", {})
                    sprite_count = int(visual_model.get("sprite_count", 0))
                    if sprite_id < 0 or (visual_model.get("decode_status") == "verified" and sprite_id >= sprite_count):
                        unresolved.append({"source": npc_record, "reference": str(sprite_id),
                                           "field": "NPC.inf SpriteID", "reason": "portrait sprite ID is outside the configured NPCFace.spk"})
                    else:
                        edge(npc_record, face_file_id, "uses_npc_portrait_pack",
                             evidence="NPC.inf SpriteID indexes the configured FileDef.inf NPC-face sprite pack")
        except (OSError, SpriteContentError) as exc:
            unresolved.append({"source": npc_file, "reference": npc_rel,
                               "field": "NPC.inf dependencies", "reason": f"NPC metadata could not be decoded: {exc}"})

    zone_file = properties.get("FILE_INFO_ZONE")
    if not zone_file:
        return result(resolved_paths)
    zone_rel = zone_file.replace("\\", "/").lstrip("/")
    zone_asset_id = file_entities.get(zone_rel.casefold())
    zone_path = resolve_client_path(client_root, zone_rel)
    if not zone_path.is_file():
        unresolved.append({"source": file_def_id, "reference": zone_file,
                           "field": "FILE_INFO_ZONE", "reason": "configured Zone.inf is absent from the installed client"})
        return result(resolved_paths)
    try:
        zone_doc = decode_client_zone_table(zone_path.read_bytes())
    except (OSError, ClientZoneFormatError) as exc:
        unresolved.append({"source": zone_asset_id or file_def_id, "reference": zone_file,
                           "field": "Zone.inf", "reason": f"client zone table could not be decoded: {exc}"})
        return result(resolved_paths)

    records = 0
    for entry in zone_doc["entries"]:
        zone_id = str(entry["id"])
        record_id = f"client-zone-record:{zone_rel}:{zone_id}"
        entities[record_id] = {"kind": "client_definition_record", "source": zone_rel,
                               "logical_root": "client-install", "record_id": zone_id}
        records += 1
        if zone_asset_id:
            edge(record_id, zone_asset_id, "record_in_client_resource",
                 evidence="record decoded from the FILE_INFO_ZONE target")
        if zone_id in server_zone_ids:
            edge(record_id, f"db:ZoneInfo:{zone_id}", "client_zone_id_matches_server_zone",
                 status="inferred", evidence="numeric client Zone.inf ID matches server ZoneInfo.ZoneID; runtime parity was confirmed for Project Mang zone 8002")
        else:
            unresolved.append({"source": record_id, "reference": zone_id,
                               "field": "Zone.inf ID", "reason": "no server ZoneInfo row has this numeric ID"})
        for field, relation in (("filename", "selects_client_zone_map"),
                                ("info_filename", "selects_client_zone_minimap")):
            raw = entry[field]
            if not raw:
                continue
            try:
                declared = raw.decode("ascii").replace("\\", "/").lstrip("/")
            except UnicodeDecodeError:
                unresolved.append({"source": record_id, "reference": raw.hex(), "field": field,
                                   "reason": "non-ASCII client resource path cannot be resolved by exact path"})
                continue
            target = file_entities.get(declared.casefold())
            if target:
                edge(record_id, target, relation,
                     evidence=f"Zone.inf {field} names this exact relative path")
                map_links += 1
                if field == "filename":
                    map_model = entities[target].get("map_model", {})
                    if map_model.get("format") == "darkeden-client-map" and map_model.get("decode_status") == "verified":
                        if str(map_model.get("zone_id")) != zone_id:
                            unresolved.append({"source": record_id, "reference": target,
                                               "field": "Zone.inf filename/MAP ZoneID",
                                               "reason": f"Zone.inf record {zone_id} selects a MAP whose header declares zone {map_model.get('zone_id')}"})
                        else:
                            edge(record_id, target, "map_header_matches_client_zone_record",
                                 evidence="Zone.inf filename resolves to a MAP with the same embedded ZoneID")
            else:
                unresolved.append({"source": record_id, "reference": declared,
                                   "field": field, "reason": "Zone.inf resource path is absent from the installed Data tree"})

    for map_id, map_entity in list(entities.items()):
        map_model = map_entity.get("map_model", {})
        if not map_id.startswith("file:client-install:") or map_model.get("format") != "darkeden-client-map":
            continue
        relative = str(map_entity.get("source", "")).replace("\\", "/")
        map_path = resolve_client_path(client_root, relative)
        try:
            map_doc = decode_client_map(map_path.read_bytes())
        except (OSError, MapFormatError) as exc:
            unresolved.append({"source": map_id, "reference": relative, "field": "client_map_sprite_dependencies",
                               "reason": f"cannot inspect MAP sprite references: {exc}"})
            continue
        link_map_visuals(map_id, map_doc, relative, "client-install", configured_asset,
                         lambda rid, entity: resolve_client_path(client_root, entity["source"]),
                         entities, edge, unresolved)
    return result(resolved_paths, records)


def authored_map_visual_graph(catalog, doc, owner, relative, layers, disk):
    """Build a session-local graph for the authored document against its selected client layers.

    Each project layer supplies a native client tree and its logical root. The
    prepared foundation catalog supplies inherited entities at native paths.
    """
    map_id = f"file:{owner}:{relative}"
    entities = {map_id: {"logical_root": owner, "source": relative, "kind": "project_resource"}}
    edges, issues = [], []
    graph = {"entities": entities, "dependencies": edges, "unresolved_references": issues}
    installed = {e["source"].casefold(): rid for rid, e in catalog["entities"].items()
                 if rid.startswith("file:client-install:") and e.get("source")}

    def asset(relative_path):
        relative_path = relative_path.replace("\\", "/")
        if not relative_path.lower().startswith("data/") or ".." in Path(relative_path).parts:
            return None
        for root_id, client_tree, logical_base in layers:
            target = resolve_client_path(client_tree, relative_path).resolve()
            if target.is_relative_to(client_tree) and target.is_file():
                rel = target.relative_to(logical_base).as_posix()
                rid = f"file:{root_id}:{rel}"
                entities[rid] = {"source": rel, "logical_root": root_id,
                                 "kind": "generated_artifact" if root_id.startswith("generated/") else "project_resource"}
                return rid, entities[rid]
        rid = installed.get(relative_path.casefold())
        if rid:
            entities[rid] = catalog["entities"][rid]
            return rid, entities[rid]

    def edge(source, target, relation, evidence):
        edges.append({"from": source, "to": target, "relation": relation,
                      "status": "verified", "evidence": evidence})

    declaration = asset("Data/Info/FileDef.inf")
    try:
        if not declaration:
            raise ValueError("Prepare the foundation catalog to resolve active client packs.")
        properties = parse_file_def(disk(*declaration).read_bytes())
        link_map_visuals(map_id, doc, relative, owner, lambda key: asset(properties.get(key, "")),
                         disk, entities, edge, issues)
    except (ValueError, OSError) as exc:
        issues.append({"source": map_id, "reference": "FileDef.inf", "field": "map visual resources",
                       "reason": str(exc)})
    return graph


def link_map_visuals(map_id, map_doc, relative, logical_root, configured_asset, asset_path,
                     entities, edge, unresolved):
    """Link a decoded installed or authored MAP against its effective FileDef assets."""
    record_scope = relative if logical_root == "client-install" else map_id
    # A MAP's sprite IDs are resolved by the active FileDef paths, not by
    # filenames guessed from the map basename. The client viewer uses the
    # configured Tile pack for tile.sprite_id and the configured ImageObject
    # pack for renderable non-creature/non-effect object.sprite_id values.
    tile_pack = configured_asset("FILE_SPRITE_TILE")
    tile_index = configured_asset("FILE_SPRITEINDEX_TILE")
    object_pack = configured_asset("FILE_SPRITE_IMAGEOBJECT")
    object_index = configured_asset("FILE_SPRITEINDEX_IMAGEOBJECT")
    shadow_pack = configured_asset("FILE_SSPRITE_IMAGEOBJECT")
    shadow_index = configured_asset("FILE_SSPRITEINDEX_IMAGEOBJECT")
    if not tile_pack and any(int(tile["sprite_id"]) != 0xFFFF for tile in map_doc["tiles"]):
        unresolved.append({"source": map_id, "reference": "FILE_SPRITE_TILE", "field": "map terrain",
                           "reason": "MAP uses terrain sprites but its configured tile pack is absent"})
    if tile_pack:
        pack_id, pack_entity = tile_pack
        used = sorted({int(tile["sprite_id"]) for tile in map_doc["tiles"] if int(tile["sprite_id"]) != 0xFFFF})
        if used:
            edge(map_id, pack_id, "renders_map_tiles_with_active_pack",
                 evidence="MAP tile sprite_id indexes the active FileDef.inf FILE_SPRITE_TILE pack")
            if tile_index:
                index_id, index_entity = tile_index
                edge(map_id, index_id, "indexes_map_tile_sprite_ids",
                     evidence="FileDef.inf FILE_SPRITEINDEX_TILE is the active offset index for FILE_SPRITE_TILE")
                pack_count = int(pack_entity.get("visual_model", {}).get("sprite_count", 0))
                index_count = int(index_entity.get("visual_model", {}).get("offset_count", 0))
                if pack_count and index_count and pack_count != index_count:
                    unresolved.append({"source": map_id, "reference": index_id, "field": "FILE_SPRITEINDEX_TILE",
                                       "reason": f"active Tile pack has {pack_count} records but its index has {index_count} offsets"})
            else:
                unresolved.append({"source": map_id, "reference": "FILE_SPRITEINDEX_TILE", "field": "map terrain",
                                   "reason": "The configured tile index is absent"})
            count = int(pack_entity.get("visual_model", {}).get("sprite_count", 0))
            invalid = [sprite for sprite in used if sprite >= count]
            if count and invalid:
                unresolved.append({"source": map_id, "reference": pack_id, "field": "tile.sprite_id",
                                   "reason": f"{len(invalid)} referenced tile IDs exceed active Tile pack count {count}; examples {invalid[:8]}"})
    def connect_object_sprites(object_types: set[int], configured_pack: tuple[str, dict[str, object]] | None,
                               configured_index: tuple[str, dict[str, object]] | None,
                               pack_relation: str, index_relation: str,
                               pack_property: str, index_property: str) -> None:
        used = sorted({int(obj["sprite_id"]) for obj in map_doc["objects"]
                       if int(obj["type"]) in object_types and int(obj["sprite_id"]) != 0xFFFF})
        if not used:
            return
        if not configured_pack:
            unresolved.append({"source": map_id, "reference": pack_property,
                               "field": "FileDef.inf active map sprite pack",
                               "reason": "MAP object types require this active pack, but its configured asset is absent"})
            return
        pack_id, pack_entity = configured_pack
        edge(map_id, pack_id, pack_relation,
             evidence=f"MAP object types {sorted(object_types)} use the active FileDef.inf {pack_property} pack")
        if configured_index:
            index_id, index_entity = configured_index
            edge(map_id, index_id, index_relation,
                 evidence=f"FileDef.inf {index_property} is the active offset index for {pack_property}")
            pack_count = int(pack_entity.get("visual_model", {}).get("sprite_count", 0))
            index_count = int(index_entity.get("visual_model", {}).get("offset_count", 0))
            if pack_count and index_count and pack_count != index_count:
                unresolved.append({"source": map_id, "reference": index_id, "field": index_property,
                                   "reason": f"active pack has {pack_count} records but its index has {index_count} offsets"})
        else:
            unresolved.append({"source": map_id, "reference": index_property, "field": "map object sprites",
                               "reason": "The configured sprite index is absent"})
        count = int(pack_entity.get("visual_model", {}).get("sprite_count", 0))
        invalid = [sprite for sprite in used if sprite >= count]
        if count and invalid:
            unresolved.append({"source": map_id, "reference": pack_id, "field": "object.sprite_id",
                               "reason": f"{len(invalid)} referenced sprite IDs exceed active pack count {count}; examples {invalid[:8]}"})

    # MZone.cpp constructs the object subtype from the MAP type byte.
    # MTopView uses ImageObject.spk for normal objects and ImageObject.sspk
    # for static shadows; animations select sprites through their frame sets.
    connect_object_sprites({3}, object_pack, object_index,
                           "renders_map_objects_with_active_pack", "indexes_map_object_sprite_ids",
                           "FILE_SPRITE_IMAGEOBJECT", "FILE_SPRITEINDEX_IMAGEOBJECT")
    connect_object_sprites({4}, shadow_pack, shadow_index,
                           "renders_map_shadows_with_active_pack", "indexes_map_shadow_sprite_ids",
                           "FILE_SSPRITE_IMAGEOBJECT", "FILE_SSPRITEINDEX_IMAGEOBJECT")

    def connect_map_animation(object_types: set[int], frame_property: str, index_property: str,
                              sprite_family: tuple[str, tuple[str, dict[str, object]] | None],
                              pack_relation: str, index_relation: str,
                              set_relation: str, sprite_relation: str) -> None:
        refs = [(number, obj, int(obj.get("extra", {}).get("frame_id", 0xFFFF)))
                for number, obj in enumerate(map_doc["objects"]) if int(obj["type"]) in object_types]
        refs = [ref for ref in refs if ref[2] != 0xFFFF]
        if not refs:
            return
        configured_frame = configured_asset(frame_property)
        configured_frame_index = configured_asset(index_property)
        if not configured_frame:
            unresolved.append({"source": map_id, "reference": frame_property,
                               "field": "MAP object frame_id",
                               "reason": f"MAP object types {sorted(object_types)} reference animation sets but the active frame pack is absent"})
            return
        frame_id, frame_entity = configured_frame
        edge(map_id, frame_id, pack_relation,
             evidence=f"MAP object types {sorted(object_types)} FrameID selects a set in FileDef.inf {frame_property}")
        if configured_frame_index:
            index_id, index_entity = configured_frame_index
            edge(map_id, index_id, index_relation,
                 evidence=f"FileDef.inf {index_property} indexes {frame_property}")
            frame_count = int(frame_entity.get("visual_model", {}).get("animation_set_count", 0))
            index_count = int(index_entity.get("visual_model", {}).get("offset_count", 0))
            if frame_count and index_count and frame_count != index_count:
                unresolved.append({"source": map_id, "reference": index_id, "field": index_property,
                                   "reason": f"active frame pack has {frame_count} sets but its index has {index_count} offsets"})
        frame_path = asset_path(frame_id, frame_entity)
        try:
            frame_doc = decode_animation_object_frame_pack(frame_path.read_bytes())
        except (OSError, VisualFormatError) as exc:
            unresolved.append({"source": map_id, "reference": frame_id, "field": frame_property,
                               "reason": f"active animation frame sets could not be decoded: {exc}"})
            return
        sprite_name, configured_sprite = sprite_family
        if not configured_sprite:
            unresolved.append({"source": map_id, "reference": sprite_name,
                               "field": "animation frame sprite IDs",
                               "reason": "the animation frame pack is present but its active sprite pack is absent"})
            return
        sprite_pack_id, sprite_entity = configured_sprite
        sprite_count = int(sprite_entity.get("visual_model", {}).get("sprite_count", 0))
        for object_number, obj, animation_set_id in refs:
            if animation_set_id >= len(frame_doc["animation_sets"]):
                unresolved.append({"source": map_id, "reference": str(animation_set_id),
                                   "field": "MAP object FrameID",
                                   "reason": f"object #{object_number} FrameID is outside {frame_property} ({len(frame_doc['animation_sets'])} sets)"})
                continue
            record_id = f"client-map-animation-set-record:{record_scope}:{frame_property}:{animation_set_id}"
            entities.setdefault(record_id, {"kind": "client_definition_record", "source": relative,
                                              "logical_root": logical_root,
                                              "record_id": str(animation_set_id)})
            edge(map_id, record_id, set_relation,
                 evidence=f"MAP object #{object_number} FrameID selects this decoded animation set")
            edge(record_id, frame_id, "record_in_client_resource",
                 evidence="animation set decoded by the shared .afpk codec")
            frame_sprites = sorted({int(frame["sprite_id"]) for frame in
                                    frame_doc["animation_sets"][animation_set_id]["frames"]
                                    if int(frame["sprite_id"]) != 0xFFFF})
            edge(record_id, sprite_pack_id, sprite_relation,
                 evidence=f"decoded {frame_property} frame sprite IDs index the active {sprite_name} pack")
            invalid = [sprite for sprite in frame_sprites if sprite >= sprite_count]
            if sprite_count and invalid:
                unresolved.append({"source": record_id, "reference": sprite_pack_id,
                                   "field": "animation frame sprite_id",
                                   "reason": f"{len(invalid)} frame sprite IDs exceed active pack count {sprite_count}; examples {invalid[:8]}"})

    connect_map_animation({5, 7}, "FILE_AFRAME_ANIMATIONOBJECT", "FILE_AFRAMEINDEX_ANIMATIONOBJECT",
                          ("FILE_SPRITE_IMAGEOBJECT", object_pack),
                          "uses_active_map_animation_frames", "indexes_active_map_animation_frames",
                          "uses_map_animation_set", "renders_map_animation_with_active_sprite_pack")
    connect_map_animation({6}, "FILE_AFRAME_ANIMATIONOBJECT_SHADOW", "FILE_AFRAMEINDEX_ANIMATIONOBJECT_SHADOW",
                          ("FILE_SSPRITE_IMAGEOBJECT", shadow_pack),
                          "uses_active_map_shadow_animation_frames", "indexes_active_map_shadow_animation_frames",
                          "uses_map_shadow_animation_set", "renders_map_shadow_animation_with_active_sprite_pack")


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
