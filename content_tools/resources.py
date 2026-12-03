"""Build a read-only, cross-resource catalog for Dark Eden development tools.

The catalog is generated from the seed database, shipped server resources, and
optionally the client source tree. It is build-time metadata only; runtime code
does not read it.
"""

from __future__ import annotations

import hashlib
import gzip
import json
import re
import os
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from .catalog import TREASURE_ITEM_TABLES, _rows, _table_columns, make_catalog_from_records
from .maps import MapFormatError, inspect_map_bytes
from .quests import parse_quest_documents
from .treasure import ContentError, decode_binary, encode_binary, load_json
from .visual import VisualFormatError, inspect_visual_bytes
from .sql_content import DEFAULT_SCHEMA as SQL_CONTENT_SCHEMA, validate_sources
from .client_dependencies import add_installed_client_dependencies, resolve_client_path
from .localization import load_english_translation_records


CATALOG_FORMAT = "darkeden-resource-catalog"
CATALOG_VERSION = 1
MAP_MODEL_CACHE_VERSION = 2
VISUAL_SUFFIXES = {".spk", ".spki", ".ispk", ".ispki", ".aspk", ".sspk", ".cfpk", ".cfpki", ".efpk", ".efpki", ".afpk", ".afpki", ".ppk"}
UNPARSED_PACK_SUFFIXES = {".rpk", ".pal", ".col"}
CLIENT_INVENTORY_FORMAT = "darkeden-client-resource-inventory"
CLIENT_INVENTORY_VERSION = 1
RESOURCE_TOOLING = [
    {"id": "legacy-game-text", "applies_to": {"roots": ["server", "client-install", "client-source"],
         "tables": ["NPC", "MonsterInfo", "ZoneInfo", "Triggers", "Script"],
         "paths": ["Data/Info/NPC.inf", "English/Data/Info/NPC.inf"]},
     "parser": "content_tools.text_encoding.decode_legacy_text; content_tools.client_npc.npc_info_entries",
     "validators": [], "commands": ["resource-catalog"],
     "documentation": ["content/RESOURCE_CATALOG.md", "content/CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md"],
     "status": "display decoding supports UTF-8, CP949 and known Latin-1 mojibake layers; English NPC labels resolve from identity-linked translations or client NPC.inf",
     "evidence": "The seed dump encoding, client NPC.inf codec, and exact NPCID shared key; English display labels are catalog-linked and do not replace authored source strings."},
    {"id": "english-localization", "applies_to": {"roots": ["localization"],
         "paths": ["English/NPC.json", "English/NPC dialogue in progress.json", "English/NPC choices.json"]},
     "parser": "content_tools.localization.load_english_translation_records",
     "validators": ["content_tools.resources.validate_resource_catalog"],
     "commands": ["resource-catalog", "verify-resource-catalog"],
     "documentation": ["content/RESOURCE_CATALOG.md"],
     "status": "NPC variants join by verified NPCID; script-level dialogue and choice records retain inferred links until text identity is validated",
     "evidence": "Structured English checkpoint records carry NPC ID or ScriptID plus record indexes; no filename-only item or skill joins are asserted."},
    {"id": "client-map", "applies_to": {"roots": ["client-install", "client-source", "project/*", "generated/*"], "suffixes": [".map"]},
     "parser": "content_tools.maps.decode_client_map", "compiler": "content_tools.maps.encode_client_map",
     "validators": ["content_tools.maps.verify_client_map_roundtrips", "content_tools.maps.verify_client_server_collision_pair"],
     "commands": ["map-export", "map-compile", "verify-client-maps"],
     "documentation": ["content/MAP_ZONE_FOUNDATION.md"], "status": "available",
     "evidence": "Shared codec and round-trip/collision tests; active client loader relationships are indexed from FileDef.inf and Zone.inf."},
    {"id": "server-map", "applies_to": {"roots": ["server", "project/*", "generated/*"], "suffixes": [".smp", ".ssi"]},
     "parser": "content_tools.maps.decode_smp / decode_ssi", "compiler": "content_tools.maps.encode_smp / encode_ssi",
     "validators": ["content_tools.maps.verify_client_server_collision_pair"],
     "commands": ["map-export", "map-compile"],
     "documentation": ["content/MAP_ZONE_FOUNDATION.md"], "status": "available",
     "evidence": "Shared lossless codecs and installed map collision-pair verification."},
    {"id": "treasure-table", "applies_to": {"roots": ["server", "project/*", "generated/*"], "suffixes": [".bin"]},
     "parser": "content_tools.treasure.decode_binary", "compiler": "content_tools.treasure.encode_binary",
     "validators": ["content_tools.treasure.validate_document"], "commands": ["compile", "verify"],
     "documentation": ["content/RESOURCE_CATALOG.md"], "status": "available",
     "evidence": "The server data catalog classifies these BIN tables as treasure resources and checks source/fixture byte equality."},
    {"id": "visual-pack", "applies_to": {"roots": ["client-install", "client-source", "project/*", "generated/*"],
                                           "suffixes": sorted(VISUAL_SUFFIXES)},
     "parser": "content_tools.visual.decode_visual_bytes / decode_sprite_record",
     "compiler": "content_tools.visual.encode_visual_document", "validators": ["content_tools.visual.verify_visual_tree", "content_tools.client_dependencies.validate_creature_facing_direction"],
     "commands": ["visual-export", "visual-compile", "verify-visual-resources"],
     "documentation": ["content/VISUAL_RESOURCE_FOUNDATION.md", "content/CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md"],
     "status": "available; indexed sprite access is lazy; full pack decoding is optional during catalog generation",
     "evidence": "Shared binary codecs; renderer-facing frame and direction checks are source-backed and tested."},
    {"id": "client-resource-definitions", "applies_to": {"roots": ["client-install", "client-source"],
         "paths": ["Data/Info/FileDef.inf", "Data/Info/Zone.inf", "Data/Info/Creature.inf", "Data/Info/CreatureSprite.inf", "Data/Info/NPC.inf",
                   "English/Data/Info/FileDef.inf", "English/Data/Info/Zone.inf", "English/Data/Info/Creature.inf", "English/Data/Info/CreatureSprite.inf", "English/Data/Info/NPC.inf",
                   "DarkEden/Data/Info/FileDef.inf", "DarkEden/Data/Info/Zone.inf", "DarkEden/Data/Info/Creature.inf", "DarkEden/Data/Info/CreatureSprite.inf", "DarkEden/Data/Info/NPC.inf"]},
     "parser": "content_tools.client_dependencies.parse_file_def; content_tools.client_zone.decode_client_zone_table; content_tools.client_creature.iter_creature_entries; content_tools.client_npc.npc_info_entries / creature_sprite_entry",
     "compiler": "content_tools.client_zone.encode_client_zone_table; per-format source compilers where available",
     "validators": ["content_tools.client_dependencies.add_installed_client_dependencies", "content_tools.client_dependencies.validate_creature_facing_direction"],
     "commands": ["resource-catalog", "verify-resource-catalog"],
     "documentation": ["content/CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md"], "status": "available for listed tables",
     "evidence": "Active FileDef.inf/Zone.inf client loader associations and identity tables are parsed by shared modules."},
    {"id": "client-quest-info", "applies_to": {"roots": ["client-install", "client-source"],
         "paths": ["Data/Info/QuestInfo.inf"]},
     "validators": [], "commands": ["resource-catalog"],
     "documentation": ["content/QUEST_EDITOR_FOUNDATION.md"],
     "status": "inventory-only; no lossless QuestInfo.inf parser is implemented",
     "evidence": "The complete installed resource is cataloged by root-relative identity and hash; the current shared codec set has no QuestInfo.inf reader."},
    {"id": "client-npc-script-info", "applies_to": {"roots": ["client-install", "client-source"],
         "paths": ["Data/Info/NPCScript.inf"]},
     "validators": [], "commands": ["resource-catalog"],
     "documentation": ["content/CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md"],
     "status": "inventory-only; string-by-string NPCScript.inf comparison is unsupported",
     "evidence": "Server dialogue relationships are cataloged, but this installed client table lacks a shared parser for text comparison."},
    {"id": "quest-and-dialogue", "applies_to": {"entity_prefixes": ["xml-quest:", "db:Script:"]},
     "parser": "content_tools.quests.parse_quest_documents / content_tools.resources._database_script_dialogue_model",
     "compiler": "content_tools.dialogue_text.compile_legacy_dialogue",
     "validators": ["content_tools.resources.validate_resource_catalog"], "commands": ["resource-catalog", "verify-resource-catalog"],
     "documentation": ["content/QUEST_EDITOR_FOUNDATION.md", "content/CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md"],
     "status": "available; dynamic dialogue formatting is legacy-client constrained",
     "evidence": "Server quest/XML and dialogue parsers plus the client-verified 137-byte dynamic dialogue alignment compiler."},
    {"id": "rpk-archive", "applies_to": {"roots": ["client-install", "client-source"], "suffixes": [".rpk"]},
     "parser": "content_tools.rpk.extract_rpk", "validators": [],
     "commands": ["extract-rpk"], "documentation": ["content/VISUAL_RESOURCE_FOUNDATION.md"],
     "status": "extract-only; archive reconstruction is unsupported",
     "evidence": "The legacy client reads loose sibling members through CRarFile; extracted files are inventoried as ordinary resources."},
    {"id": "legacy-color-sidecars", "applies_to": {"roots": ["client-install", "client-source"], "suffixes": [".pal", ".col"]},
     "validators": [], "commands": ["resource-catalog"],
     "documentation": ["content/VISUAL_RESOURCE_FOUNDATION.md"],
     "status": "inventory-only; no lossless palette/color-sidecar codec is implemented",
     "evidence": "Paths, sizes, and hashes are cataloged; semantic interpretation remains explicitly unsupported."},
    {"id": "audio-resource", "applies_to": {"roots": ["client-install", "client-source"], "suffixes": [".mid", ".ogg", ".wav", ".mp3"]},
     "validators": [], "commands": ["resource-catalog"],
     "documentation": ["content/RESOURCE_CATALOG.md"],
     "status": "inventory-only; no audio codec or editor is part of content_tools",
     "evidence": "Audio files are inventoried by root-relative identity and fingerprint; no semantic/audio editing support is claimed."}
]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _iter_files_sorted(root: Path):
    """Yield files in deterministic order without materializing an entire tree."""
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            entries = sorted(directory.iterdir(), key=lambda item: (item.name.casefold(), item.name))
        except OSError:
            continue
        directories = [entry for entry in entries if entry.is_dir()]
        for entry in entries:
            if entry.is_file():
                yield entry
        pending.extend(reversed(directories))


def _client_relative_path(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).parts)
    if parts and parts[0].casefold() == "data":
        # FileDef.inf and client loader declarations use the canonical Data/
        # spelling. Preserve that stable identity even when an extracted root
        # was lowercased on a case-sensitive host.
        parts[0] = "Data"
    return Path(*parts).as_posix()


def _client_family_hint(relative: str) -> str:
    """Coarse inventory grouping only; it does not assert semantic use."""
    path = Path(relative)
    suffix = path.suffix.casefold()
    first = path.parts[0].casefold() if path.parts else ""
    if first in {"map", "maps"} or suffix in {".map", ".mip", ".smp", ".ssi"}:
        return "maps_world"
    if suffix in {".cfpk", ".cfpki", ".efpk", ".efpki", ".afpk", ".afpki", ".spk", ".spki",
                  ".ispk", ".ispki", ".aspk", ".aspki", ".sspk", ".sspki", ".ppk", ".pal", ".col"}:
        return "visual"
    if suffix in {".mid", ".ogg", ".wav", ".mp3"} or first in {"music", "sound", "audio"}:
        return "audio"
    if suffix in {".inf", ".txt", ".xml", ".ifr"} or first in {"info", "ui"}:
        return "definitions_interface_dialogue"
    if suffix == ".rpk":
        return "packed_text_archive"
    return "other"


def inventory_client_resources(client_roots: list[Path], checkpoint: Path,
                               batch_size: int = 128,
                               progress_callback: Callable[[dict[str, Any]], None] | None = None
                               ) -> tuple[dict[tuple[int, str], dict[str, Any]], dict[str, Any]]:
    """Stream file identities and hashes to a JSONL checkpoint before decoding.

    The checkpoint is an inventory aid for the unified catalog, not a second
    dependency graph. Relationship construction still happens against the
    complete entity inventory in ``build_resource_catalog``.
    """
    if batch_size < 1:
        raise ContentError("client inventory batch size must be at least 1")
    layouts = [_client_layout(root) for root in client_roots]
    tmp = checkpoint.with_name(checkpoint.name + ".partial")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    indexed: dict[tuple[int, str], dict[str, Any]] = {}
    batch: list[dict[str, Any]] = []
    batch_number = total = 0
    family_counts: dict[str, int] = {}
    root_rows = [{"input_index": i, "layout": layout["layout"],
                  "root_fingerprint": hashlib.sha256(
                      str(Path(layout["root"]).resolve()).encode("utf-8")).hexdigest()}
                 for i, layout in enumerate(layouts, 1)]

    # Reuse prior hashes when a resource's path, size, and modification time
    # are unchanged. Content hashes remain the stored identity; stat data is
    # only a fast invalidation hint in this local preparation checkpoint.
    previous: dict[tuple[int, str], dict[str, Any]] = {}
    if checkpoint.is_file():
        try:
            with checkpoint.open("r", encoding="utf-8") as prior_stream:
                header = json.loads(next(prior_stream))
                if (header.get("record_type") == "header" and
                        header.get("roots") == root_rows):
                    for line in prior_stream:
                        record = json.loads(line)
                        for row in record.get("entities", []):
                            previous[(int(row["root_index"]), row["path"].casefold())] = row
        except (OSError, ValueError, KeyError, StopIteration):
            previous.clear()
    if progress_callback:
        progress_callback({"phase": "inventory", "files": 0, "reused_hashes": 0,
                           "batch": 0, "message": "Scanning configured client roots"})
    reused_hashes = 0

    with tmp.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps({"record_type": "header", "format": CLIENT_INVENTORY_FORMAT,
                                 "version": CLIENT_INVENTORY_VERSION, "roots": root_rows,
                                 "batch_size": batch_size}, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())

        def flush_batch() -> None:
            nonlocal batch, batch_number
            if not batch:
                return
            batch_number += 1
            stream.write(json.dumps({"record_type": "batch", "sequence": batch_number,
                                     "count": len(batch), "entities": batch},
                                    sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            if progress_callback:
                progress_callback({"phase": "inventory", "files": total,
                                   "reused_hashes": reused_hashes, "batch": batch_number,
                                   "message": f"Indexed {total:,} client resources"})
            batch = []

        for root_index, layout in enumerate(layouts, 1):
            if layout["layout"] == "installed_client":
                file_roots = [layout["data_root"]]
                logical_root = "client-install"
            elif layout["layout"] == "source_checkout":
                file_roots = [layout["root"] / "English" / "Data",
                              layout["root"] / "DarkEden" / "Data"]
                logical_root = "client-source"
            else:
                continue
            seen: set[str] = set()
            for file_root in file_roots:
                if not file_root.is_dir():
                    continue
                for path in _iter_files_sorted(file_root):
                    relative = _client_relative_path(layout["root"], path)
                    identity = relative.casefold()
                    if identity in seen:
                        continue
                    seen.add(identity)
                    family = _client_family_hint(relative)
                    stat = path.stat()
                    old = previous.get((root_index, identity))
                    if (old and old.get("size") == stat.st_size and
                            old.get("mtime_ns") == stat.st_mtime_ns and old.get("sha256")):
                        fingerprint = old["sha256"]
                        reused_hashes += 1
                    else:
                        fingerprint = _sha256(path)
                    row = {"logical_root": logical_root, "root_index": root_index,
                           "path": relative, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                           "sha256": fingerprint, "family_hint": family,
                           "classification_status": "inferred",
                           "classification_evidence": "coarse directory and extension grouping; no runtime dependency asserted"}
                    indexed[(root_index, identity)] = row
                    batch.append(row)
                    family_counts[family] = family_counts.get(family, 0) + 1
                    total += 1
                    if len(batch) >= batch_size:
                        flush_batch()
        flush_batch()

    tmp.replace(checkpoint)
    if progress_callback:
        progress_callback({"phase": "inventory_complete", "files": total,
                           "reused_hashes": reused_hashes, "batch": batch_number,
                           "message": "Inventory complete; reconciling catalog relationships"})
    return indexed, {"format": CLIENT_INVENTORY_FORMAT, "version": CLIENT_INVENTORY_VERSION,
                     "entities": total, "batches": batch_number, "batch_size": batch_size,
                     "entities_by_family_hint": dict(sorted(family_counts.items())),
                     "manifest_sha256": _sha256(checkpoint)}


def _resource_tables(sql: str) -> list[str]:
    """Return every table declared in the authoritative development SQL dump."""
    names = re.findall(r"CREATE TABLE `([^`]+)`", sql)
    return names


def _is_runtime_table(table: str) -> bool:
    return (table.endswith("Object")
            or table in {"Player", "Slayer", "Vampire", "Ousters", "EffectRestore"}
            or bool(re.search(r"(Log|History|Save|Status|Record|Couple|Block)", table, re.I)))


def _category(table: str, item_tables: dict[str, str], columns: list[str]) -> str:
    if _is_runtime_table(table):
        return "runtime_state"
    if table == "ItemClass":
        return "item_class"
    if table in item_tables.values() or "ItemType" in columns or table in {"OptionInfo", "DefaultOptionSetInfo"}:
        return "item"
    if table == "MonsterInfo":
        return "monster"
    if table == "NPC":
        return "npc"
    if table.startswith("Zone") or table == "WayPointInfo":
        return "zone"
    if "Quest" in table:
        return "quest"
    if table.startswith("Skill"):
        return "skill"
    if table.startswith("Effect"):
        return "effect"
    return "database_resource"


def _database_categories(table: str, resource_kind: str, row_count: int) -> list[dict[str, str]]:
    """Describe why a seed SQL table belongs in the catalog.

    Exact schema and INSERT provenance are verified. Semantic table-family
    classifications carry their evidence and are marked inferred when based
    only on legacy naming conventions.
    """
    categories = [{"name": "database_structure", "status": "verified",
                   "evidence": "CREATE TABLE definition in initdb/DARKEDEN.sql"}]
    if row_count:
        categories.append({"name": "default_seed_data", "status": "verified",
                           "evidence": "rows parsed from INSERT statements in initdb/DARKEDEN.sql"})

    legacy = bool(re.search(r"(_bak|_copy|_old|legacy)$", table, re.I))
    runtime = resource_kind == "runtime_state" or _is_runtime_table(table)
    config = bool(re.search(r"(Config|Version|Balance|EXP|Schedule|Ratio|Setting|ServerGroup)", table, re.I))
    if resource_kind in {"item", "item_class", "monster", "npc", "zone", "quest", "skill", "effect"}:
        categories.append({"name": "static_game_definition", "status": "verified",
                           "evidence": f"recognized resource table family: {resource_kind}"})
    elif table.endswith("Info") and not runtime:
        categories.append({"name": "static_game_definition", "status": "inferred",
                           "evidence": "legacy Info table naming convention; semantic role is not fully mapped"})
    if config:
        categories.append({"name": "configuration_resource", "status": "inferred",
                           "evidence": "table name matches a configuration/balance/version family"})
    if runtime:
        categories.append({"name": "runtime_persistent_state", "status": "inferred",
                           "evidence": "table name matches an object, state, log, or history family"})
    if legacy or (resource_kind == "database_resource" and not table.endswith("Info") and not config):
        categories.append({"name": "legacy_unresolved_resource", "status": "inferred",
                           "evidence": "table name has a backup marker or its semantic resource role is not mapped"})
    return categories


def _table_entity_id(table: str) -> str:
    return f"db-table:{table}"


def _database_quest_model(table: str, row: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize the older SQL-backed mission/event quest families."""
    if table not in {"MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo", "MiniGameQuestInfo"}:
        return None
    if table == "MonsterKillQuestInfo":
        objectives = [{"type": "kill_monster", "target_sprite_type": row.get("TargetSType"),
                       "chief_only": row.get("IsChief"), "count": row.get("Goal")}]
    elif table == "GatherItemQuestInfo":
        objectives = [{"type": "gather_item", "item_class": row.get("TargetIClass"),
                       "item_type": row.get("TargetIType"), "count": row.get("Goal")}]
    elif table == "MeetNPCQuestInfo":
        objectives = [{"type": "meet_npc", "target_npc_id": row.get("TargetNPCID"),
                       "second_npc_id": row.get("SecondNPCID")}]
    else:
        objectives = [{"type": "mini_game", "game_type": row.get("GameType")}]
    return {
        "format": "database_mission_quest",
        "identity": {"id": row.get("QuestID"), "source_table": table},
        "name": row.get("Name"), "description": row.get("Description"),
        "eligibility": {key: row.get(key) for key in ("Race", "MinGrade", "MaxGrade") if key in row},
        "prerequisites": [],
        "starting_npc": {"name": row.get("NPC"), "status": "unresolved",
                         "evidence": "NPC column value awaits an exact NPC.Name join"},
        "objectives": objectives,
        "completion": {"time_limit_seconds": row.get("TimeLimitSec")},
        "rewards": {"reward_class": row.get("RewardClass")},
        "event": {"is_event_quest": row.get("EventQuest"), "quest_level": row.get("QuestLevel")},
        "source_status": "seed_definition",
        "unavailable_fields": [field for field in ("name", "description") if not row.get(field)],
    }


def _database_script_dialogue_model(row: dict[str, Any]) -> dict[str, Any]:
    def segments(value: Any) -> list[str]:
        return [part.strip() for part in str(value or "").split("**") if part.strip()]

    return {
        "script_id": row.get("ScriptID"),
        "owner": row.get("OwnerID"),
        "subject_segments": segments(row.get("Subject")),
        "content_segments": segments(row.get("Content")),
        "separator": "**",
        "separator_evidence": "src/server/gameserver/ScriptManager.cpp",
        "source_status": "development_seed_record",
        "client_script_table_link": {"key": "ScriptID", "verification": "unresolved",
                                     "reason": "client NPCScript.inf asset is unavailable in the source checkout for string-by-string comparison"},
    }


def _zone_development_model(row: dict[str, Any]) -> dict[str, Any]:
    def spawn_records(field: str, event: bool) -> list[dict[str, Any]]:
        output = []
        for match in re.finditer(r"\(([^()]*)\)", str(row.get(field) or "")):
            raw = match.group(1)
            parts = [part.strip() for part in raw.split(",")]
            try:
                values = [int(part) for part in parts]
            except ValueError:
                output.append({"raw": raw, "status": "unresolved", "reason": "spawn tuple contains non-integer fields"})
                continue
            if len(values) < (3 if event else 2):
                output.append({"raw": raw, "status": "unresolved", "reason": "spawn tuple has fewer fields than runtime parser expects"})
                continue
            record = {"monster_type": values[0], "maximum_count": values[1],
                      "source_status": "verified", "evidence": "MonsterManager::parseEventMonsterList" if event else "MonsterManager::parseMonsterList"}
            if event:
                record["regen_delay"] = values[2]
                if len(values) >= 5:
                    record["fixed_position"] = {"x": values[-2], "y": values[-1]}
                if len(values) > 5:
                    record["extra_fields"] = values[3:-2]
            elif len(values) > 2:
                record["extra_fields"] = values[2:]
            output.append(record)
        return output

    return {
        "format": "zone_definition",
        "map_files": {"smp": row.get("SmpFileName"), "ssi": row.get("SsiFileName")},
        "restrictions": {key: row.get(key) for key in (
            "Type", "Level", "AccessMode", "PayPlayZone", "PremiumZone", "PKZone",
            "NoPortalZone", "HolyLand", "Available", "OpenLevel")},
        "resurrection_points": {
            race: {"zone_id": row.get(f"{prefix}ResurrectZoneID"), "x": row.get(f"{prefix}ResurrectX"),
                   "y": row.get(f"{prefix}ResurrectY")}
            for race, prefix in (("slayer", "S"), ("vampire", "V"), ("ousters", "O"))
        },
        "monster_spawn_definitions": {
            "regular_raw": row.get("MonsterList"), "event_raw": row.get("EventMonsterList"),
            "regular": spawn_records("MonsterList", False), "event": spawn_records("EventMonsterList", True),
        },
    }


def _trigger_development_model(row: dict[str, Any]) -> dict[str, Any]:
    """Decode verified SetPosition actions from a Triggers row for Studio."""
    actions = str(row.get("Actions") or "")
    positions = []
    blocks = re.split(r"(?=^\s*ActionType\s*:)", actions, flags=re.MULTILINE | re.IGNORECASE)
    for block in blocks:
        kind = re.search(r"^\s*ActionType\s*:\s*(\w+)", block, re.MULTILINE | re.IGNORECASE)
        if not kind or kind.group(1).casefold() != "setposition":
            continue
        fields = {key.casefold(): value for key, value in re.findall(
            r"^\s*(ZoneID|X|Y|Dir)\s*:\s*(\d+)\s*$", block, re.MULTILINE | re.IGNORECASE)}
        if "zoneid" in fields and "x" in fields and "y" in fields:
            positions.append({"zone_id": int(fields["zoneid"]), "x": int(fields["x"]),
                              "y": int(fields["y"]), "direction": int(fields.get("dir", "0")),
                              "status": "verified",
                              "evidence": "Triggers.Actions SetPosition fields decoded from seed SQL"})
    return {"set_positions": positions,
            "source_status": "verified" if positions else "no decoded SetPosition action"}


def _table_records(sql: str, table: str) -> tuple[list[str], list[dict[str, str | None]]]:
    columns = _table_columns(sql, table)
    rows = []
    for row_number, row in enumerate(_rows(sql, table), 1):
        if len(row) != len(columns):
            raise ContentError(f"{table} row {row_number} has {len(row)} fields; expected {len(columns)}")
        rows.append(dict(zip(columns, row)))
    return columns, rows


def _primary_key_columns(sql: str, table: str) -> tuple[str, ...]:
    match = re.search(rf"CREATE TABLE `{re.escape(table)}` \((.*?)\) ENGINE=", sql, re.DOTALL)
    if not match:
        return ()
    key = re.search(r"PRIMARY KEY\s*\(([^)]+)\)", match.group(1), re.I)
    return tuple(re.findall(r"`([^`]+)`", key.group(1))) if key else ()


def _item_tables_from_records(records: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    """Resolve ItemClass names to SQL item tables by their shared names/shapes.

    Existing treasure-specific exceptions come from the treasure catalog's
    mapping; additional item classes are discovered from ItemClass rows and
    ItemType-bearing SQL tables, avoiding another maintained class map.
    """
    table_shapes = {table: rows[0].keys() for table, rows in records.items() if rows}
    candidates = {re.sub(r"[^a-z0-9]", "", table[:-4].lower()): table
                  for table, columns in table_shapes.items()
                  if table.endswith("Info") and "ItemType" in columns}
    result = {str(class_id): table for class_id, table in TREASURE_ITEM_TABLES.items()}
    for row in records.get("ItemClass", []):
        class_id = str(row.get("ItemClass") or "")
        normalized = re.sub(r"[^a-z0-9]", "", str(row.get("Name") or "").lower())
        if normalized in candidates:
            result[class_id] = candidates[normalized]
    return result


def _add_edge(edges: list[dict[str, str]], source: str, target: str, relation: str,
              status: str = "verified", evidence: str | None = None,
              condition: str | None = None) -> None:
    edge: dict[str, str] = {"from": source, "to": target, "relation": relation, "status": status}
    if evidence:
        edge["evidence"] = evidence
    if condition:
        edge["condition"] = condition
    edges.append(edge)


def _add_db_entities(server_root: Path, sql: str, entities: dict[str, dict[str, Any]],
                     edges: list[dict[str, str]], unresolved: list[dict[str, str]],
                     authored_records: dict[str, list[dict[str, Any]]] | None = None) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    records_by_table: dict[str, list[dict[str, Any]]] = {}
    id_columns = {
        "MonsterInfo": ("MType",), "NPC": ("NPCID", "ZoneID", "Name"), "ZoneInfo": ("ZoneID",),
        "ZoneGroupInfo": ("ZoneGroupID",), "ZoneTriggers": ("TriggerID",),
        "WayPointInfo": (), "OptionInfo": ("OptionType",), "SkillBalance": ("Type", "Level"),
        "SkillTreeInfo": ("SkillType",), "SkillDomainInfo": ("Type", "DomainType", "Level"),
        "Script": ("ScriptID",),
    }
    for table in ("MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo"):
        id_columns[table] = ("QuestID",)
    for table in ("EventQuestRewardInfo",):
        id_columns[table] = ("RewardID",)
    id_columns["ItemRewardInfo"] = ("RewardClass", "RewardID")

    for table in _resource_tables(sql):
        columns, rows = _table_records(sql, table)
        records_by_table[table] = rows
    for table, rows in (authored_records or {}).items():
        if table not in records_by_table:
            raise ContentError(f"authored SQL table {table} is missing from the DARKEDEN seed")
        columns = _table_columns(sql, table)
        if any(set(row) != set(columns) for row in rows):
            raise ContentError(f"authored SQL table {table} columns differ from the seed schema")
        records_by_table[table] = rows
    item_tables = _item_tables_from_records(records_by_table)
    for class_id, table in item_tables.items():
        id_columns[table] = ("ItemType",)

    for table in _resource_tables(sql):
        columns = _table_columns(sql, table)
        rows = records_by_table[table]
        primary_key = _primary_key_columns(sql, table)
        keys = primary_key or id_columns.get(table) or ()
        table_id = _table_entity_id(table)
        row_source = f"server:content/src/sql/{table}.json" if table in (authored_records or {}) else "server:initdb/DARKEDEN.sql"
        entities[table_id] = {
            "kind": "database_table", "source": row_source,
            "table": table, "categories": _database_categories(table, _category(table, item_tables, columns), len(rows)),
            "columns": columns, "primary_key": list(primary_key),
            "record_key_fields": list(keys),
            "record_key_strategy": "primary_key" if primary_key else "resource_identifier" if keys else "seed_row_index",
            "seed_row_count": len(rows),
            "record_key_prefix": f"db:{table}:",
        }
        used_keys: set[str] = set()
        for row_index, row in enumerate(rows):
            key_parts = [str(row.get(key) or "") for key in keys]
            key = ":".join(key_parts) if key_parts else str(row_index)
            if not key or key in used_keys:
                key = f"{key or 'row'}:seed-row:{row_index}"
            used_keys.add(key)
            entity_id = f"db:{table}:{key}"
            entities[entity_id] = {
                "kind": _category(table, item_tables, columns), "source": row_source,
                "table": table, "table_entity": table_id, "key": key, "data": row,
            }
            quest_model = _database_quest_model(table, row)
            if quest_model is not None:
                entities[entity_id]["quest_model"] = quest_model
            if table == "Script":
                entities[entity_id]["dialogue_model"] = _database_script_dialogue_model(row)
            if table == "ZoneInfo":
                entities[entity_id]["zone_model"] = _zone_development_model(row)
            if table == "Triggers":
                entities[entity_id]["trigger_model"] = _trigger_development_model(row)

    # Concrete, semantics-backed links. Anything that fails resolution is
    # retained as unresolved instead of silently becoming an asserted edge.
    zones = {str(r.get("ZoneID")): r for r in records_by_table.get("ZoneInfo", [])}
    groups = {str(r.get("ZoneGroupID")): r for r in records_by_table.get("ZoneGroupInfo", [])}
    npcs_by_id: dict[str, list[dict[str, Any]]] = {}
    npc_names: dict[str, list[dict[str, Any]]] = {}
    for row in records_by_table.get("NPC", []):
        npcs_by_id.setdefault(str(row.get("NPCID")), []).append(row)
        npc_names.setdefault(str(row.get("Name") or ""), []).append(row)
    server_data = server_root / "data"
    data_by_name = {p.name.casefold(): p for p in server_data.rglob("*") if p.is_file()}
    monsters_by_stype: dict[str, list[dict[str, Any]]] = {}
    monsters_by_mtype = {str(r.get("MType")): r for r in records_by_table.get("MonsterInfo", [])}
    for monster in records_by_table.get("MonsterInfo", []):
        monsters_by_stype.setdefault(str(monster.get("SType")), []).append(monster)
    item_type_sets = {class_id: {str(r.get("ItemType")) for r in records_by_table.get(table, [])}
                      for class_id, table in item_tables.items()}
    options_by_nickname: dict[str, list[str]] = {}
    for row in records_by_table.get("OptionInfo", []):
        options_by_nickname.setdefault(str(row.get("Nickname") or ""), []).append(str(row.get("OptionType")))

    # ZoneInfo embeds weighted MType/count pairs; the server's parser confirms
    # that the first integer is MonsterType (MonsterInfo.MType).
    for row in records_by_table.get("ZoneInfo", []):
        src = f"db:ZoneInfo:{row.get('ZoneID')}"
        for field in ("MonsterList", "EventMonsterList"):
            for monster_id, _count in re.findall(r"\((\d+)\s*,\s*(\d+)\)", str(row.get(field) or "")):
                if monster_id in monsters_by_mtype:
                    _add_edge(edges, src, f"db:MonsterInfo:{monster_id}", "spawns_monster", evidence=f"{field} pair parsed per MonsterManager::parseMonsterList")
                else:
                    unresolved.append({"source": src, "reference": monster_id, "field": field, "reason": "MType from zone spawn list missing in MonsterInfo"})

    for row in records_by_table.get("ItemRewardInfo", []):
        src = f"db:ItemRewardInfo:{row.get('RewardID')}"
        class_id, type_id = str(row.get("IClass") or ""), str(row.get("IType") or "")
        table = item_tables.get(class_id)
        if table and type_id in item_type_sets.get(class_id, set()):
            _add_edge(edges, src, f"db:{table}:{type_id}", "reward_item")
        else:
            unresolved.append({"source": src, "reference": f"{class_id}:{type_id}", "field": "IClass/IType", "reason": "reward item class/type did not resolve"})
        option_value = str(row.get("OptionType") or "")
        for nickname in (part.strip() for part in option_value.split(",") if part.strip()):
            matches = options_by_nickname.get(nickname, [])
            if len(matches) == 1:
                _add_edge(edges, src, f"db:OptionInfo:{matches[0]}", "reward_option", evidence="ItemRewardInfo.OptionType matches OptionInfo.Nickname")
            else:
                unresolved.append({"source": src, "reference": nickname, "field": "OptionType", "reason": "option nickname missing or ambiguous"})

    reward_rows: dict[str, list[dict[str, Any]]] = {}
    for reward in records_by_table.get("ItemRewardInfo", []):
        reward_rows.setdefault(str(reward.get("RewardClass")), []).append(reward)
    for table in ("MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo"):
        for row in records_by_table.get(table, []):
            reward_class = str(row.get("RewardClass") or "")
            for reward in reward_rows.get(reward_class, []):
                _add_edge(edges, f"db:{table}:{row.get('QuestID')}", f"db:ItemRewardInfo:{reward.get('RewardID')}", "reward_class_includes")
            matches = npc_names.get(str(row.get("NPC") or ""), [])
            quest_id = f"db:{table}:{row.get('QuestID')}"
            for npc in matches:
                target_id = f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}"
                _add_edge(edges, quest_id, target_id, "quest_assigned_at_npc", evidence="NPC name exact match")
            quest_entity = entities.get(quest_id)
            if quest_entity and quest_entity.get("quest_model"):
                starting_npc = quest_entity["quest_model"]["starting_npc"]
                if len(matches) == 1:
                    starting_npc.update({"status": "verified", "entity_id": f"db:NPC:{matches[0].get('NPCID')}:{matches[0].get('ZoneID')}:{matches[0].get('Name')}"})
                elif matches:
                    starting_npc.update({"status": "unresolved", "reason": "NPC name matches multiple NPC rows"})
            if row.get("NPC") and not matches:
                unresolved.append({"source": f"db:{table}:{row.get('QuestID')}", "reference": str(row.get("NPC")), "field": "NPC", "reason": "quest NPC name does not exactly match NPC.Name"})

    for row in records_by_table.get("EventQuestLootingInfo", []):
        src = f"db:EventQuestLootingInfo:{row.get('ID')}"
        zone = str(row.get("LootingZone") or "")
        if zone != "0":
            if zone in zones:
                _add_edge(edges, src, f"db:ZoneInfo:{zone}", "loots_in_zone", evidence="LootingZone")
            else:
                unresolved.append({"source": src, "reference": zone, "field": "LootingZone", "reason": "looting zone absent from ZoneInfo"})
        monster_id = str(row.get("LootingMType") or "")
        if monster_id != "0":
            if monster_id in monsters_by_mtype:
                _add_edge(edges, src, f"db:MonsterInfo:{monster_id}", "loots_from_monster", evidence="LootingMType")
            else:
                unresolved.append({"source": src, "reference": monster_id, "field": "LootingMType", "reason": "MType absent from MonsterInfo"})
        class_id = str(row.get("LootingIClass") or "")
        table_name = item_tables.get(class_id)
        if table_name:
            low, high = str(row.get("LootingITypeMin") or ""), str(row.get("LootingITypeMax") or "")
            for item_type in range(int(low or 0), int(high or 0) + 1):
                if str(item_type) in item_type_sets.get(class_id, set()):
                    _add_edge(edges, src, f"db:{table_name}:{item_type}", "may_loot_item")
                else:
                    unresolved.append({"source": src, "reference": f"{class_id}:{item_type}", "field": "LootingIClass/ITypeMin/ITypeMax", "reason": "loot item is absent from item definition table"})

    for row in records_by_table.get("ZoneInfo", []):
        zid = str(row.get("ZoneID"))
        src = f"db:ZoneInfo:{zid}"
        group_id = str(row.get("ZoneGroupID"))
        if group_id in groups:
            _add_edge(edges, src, f"db:ZoneGroupInfo:{group_id}", "belongs_to_zone_group")
        else:
            unresolved.append({"source": src, "reference": group_id, "field": "ZoneGroupID", "reason": "target row missing"})
        for field in ("SResurrectZoneID", "VResurrectZoneID", "OResurrectZoneID"):
            ref = str(row.get(field) or "")
            if ref and ref != "0":
                if ref in zones:
                    _add_edge(edges, src, f"db:ZoneInfo:{ref}", "resurrects_at", evidence=field)
                else:
                    unresolved.append({"source": src, "reference": ref, "field": field, "reason": "zone target missing"})
        for field, suffix in (("SmpFileName", ".smp"), ("SsiFileName", ".ssi")):
            ref = str(row.get(field) or "").strip()
            if not ref:
                continue
            filename = ref if Path(ref).suffix else ref + suffix
            actual = data_by_name.get(Path(filename).name.casefold())
            if actual:
                target = f"file:server:{actual.relative_to(server_root).as_posix()}"
                _add_edge(edges, src, target, "uses_map_asset", evidence=field)
            else:
                unresolved.append({"source": src, "reference": ref, "field": field, "reason": "map asset not present in server data checkout"})

    for row in records_by_table.get("NPC", []):
        src = f"db:NPC:{row.get('NPCID')}:{row.get('ZoneID')}:{row.get('Name')}"
        zone = str(row.get("ZoneID") or "")
        if zone in zones:
            _add_edge(edges, src, f"db:ZoneInfo:{zone}", "located_in")
        else:
            unresolved.append({"source": src, "reference": zone, "field": "ZoneID", "reason": "zone target missing"})

    for row in records_by_table.get("Triggers", []):
        trigger_id = f"db:Triggers:{row.get('TriggerID')}"
        matches = npc_names.get(str(row.get("NPC") or ""), [])
        if len(matches) != 1:
            continue
        npc = matches[0]
        npc_id = f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}"
        model = _trigger_development_model(row)
        for position in model["set_positions"]:
            zone_id = str(position["zone_id"])
            if zone_id not in zones:
                unresolved.append({"source": trigger_id, "reference": zone_id,
                                   "field": "Actions.SetPosition.ZoneID",
                                   "reason": "NPC placement target zone is not in ZoneInfo"})
                continue
            evidence = (f"Trigger {row.get('TriggerID')} SetPosition coordinates "
                        f"({position['x']},{position['y']},dir={position['direction']})")
            _add_edge(edges, trigger_id, npc_id, "sets_npc_spawn_position", evidence=evidence)
            _add_edge(edges, trigger_id, f"db:ZoneInfo:{zone_id}", "sets_npc_spawn_zone",
                      evidence="Triggers.Actions SetPosition.ZoneID")

    for row in records_by_table.get("Script", []):
        owner = str(row.get("OwnerID") or "")
        matches = npc_names.get(owner, [])
        if len(matches) == 1:
            npc = matches[0]
            _add_edge(edges, f"db:Script:{row.get('ScriptID')}", f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}", "dialogue_for_npc", evidence="Script.OwnerID exactly matches NPC.Name")

    for row in records_by_table.get("ZoneTriggers", []):
        src = f"db:ZoneTriggers:{row.get('TriggerID')}"
        zone = str(row.get("ZoneID") or "")
        if zone in zones:
            _add_edge(edges, src, f"db:ZoneInfo:{zone}", "trigger_in_zone")
        else:
            unresolved.append({"source": src, "reference": zone, "field": "ZoneID", "reason": "zone target missing"})

    for row in records_by_table.get("WayPointInfo", []):
        # The seed schema has no stable waypoint identifier. Retain coordinates
        # as its key, while the ZoneID foreign key itself is still verifiable.
        key = ":".join(str(row.get(k) or "") for k in ("ZoneID", "X", "Y"))
        src = f"db:WayPointInfo:{key}"
        zone = str(row.get("ZoneID") or "")
        if zone in zones:
            _add_edge(edges, src, f"db:ZoneInfo:{zone}", "waypoint_in_zone")

    for table in ("MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo"):
        for row in records_by_table.get(table, []):
            src = f"db:{table}:{row.get('QuestID', row.get('RewardID', ''))}"
            if table == "MonsterKillQuestInfo":
                target = str(row.get("TargetSType") or "")
                matches = monsters_by_stype.get(target, [])
                for monster in matches:
                    _add_edge(edges, src, f"db:MonsterInfo:{monster.get('MType')}", "targets_monster", evidence="TargetSType matches MonsterInfo.SType; multiple rows may share a sprite subtype")
                if target and not matches:
                    unresolved.append({"source": src, "reference": target, "field": "TargetSType", "reason": "monster subtype is missing or ambiguous"})
            if table == "GatherItemQuestInfo":
                class_id, type_id = str(row.get("TargetIClass") or ""), str(row.get("TargetIType") or "")
                item_table = item_tables.get(class_id)
                if item_table and type_id in {str(i.get("ItemType")) for i in records_by_table.get(item_table, [])}:
                    _add_edge(edges, src, f"db:{item_table}:{type_id}", "collects_item", evidence="TargetIClass/TargetIType")
                else:
                    unresolved.append({"source": src, "reference": f"{class_id}:{type_id}", "field": "TargetIClass/TargetIType", "reason": "item target missing or item class is not catalogued"})
            if table == "MeetNPCQuestInfo":
                target = str(row.get("TargetNPCID") or "")
                matches = npcs_by_id.get(target, [])
                for npc in matches:
                    _add_edge(edges, src, f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}", "meets_npc", evidence="TargetNPCID")
                if target and not matches:
                    unresolved.append({"source": src, "reference": target, "field": "TargetNPCID", "reason": "NPC target missing"})

    return records_by_table, item_tables


def _add_english_localization(localization_root: Path | None,
                             records: dict[str, list[dict[str, Any]]],
                             entities: dict[str, dict[str, Any]],
                             edges: list[dict[str, str]],
                             unresolved: list[dict[str, str]]) -> dict[str, Any] | None:
    """Add supported English records and exact native identity relationships."""
    if localization_root is None or not Path(localization_root).is_dir():
        return None
    root = Path(localization_root)
    direct_dir = root / "English"
    archive = None
    for candidate in sorted(root.glob("*.zip")):
        try:
            with zipfile.ZipFile(candidate) as zip_file:
                if "English/NPC.json" in zip_file.namelist():
                    archive = candidate
                    break
        except (OSError, zipfile.BadZipFile):
            continue
    source_path = direct_dir if (direct_dir / "NPC.json").is_file() else archive
    if source_path is None:
        return None
    try:
        localized, member_paths = load_english_translation_records(source_path)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        unresolved.append({"source": f"file:localization:{source_path.name}",
                           "reference": str(source_path), "field": "English localization",
                           "reason": f"translation resource could not be parsed: {exc}"})
        return None
    if not localized:
        return None
    entities.setdefault("resource-root:localization", {"kind": "resource_root", "source": "",
                    "logical_root": "localization", "evidence": "configured English localization input root"})
    localization_resources: dict[str, str] = {}
    archive_digest = None
    if source_path.is_file():
        archive_id = f"file:localization:{source_path.relative_to(root).as_posix()}"
        archive_digest = _sha256(source_path)
        entities[archive_id] = {"kind": "localization_archive", "source": source_path.relative_to(root).as_posix(),
                                "logical_root": "localization", "sha256": archive_digest,
                                "size": source_path.stat().st_size, "locale": "English"}
        localization_resources = {kind: archive_id for kind in localized}
    else:
        for kind, relative_member in member_paths.items():
            member_path = source_path / relative_member
            if not member_path.is_file():
                continue
            root_relative = (source_path.relative_to(root) / relative_member).as_posix()
            resource_id = f"file:localization:{root_relative}"
            entities[resource_id] = {"kind": "localization_resource", "source": root_relative,
                                     "logical_root": "localization", "sha256": _sha256(member_path),
                                     "size": member_path.stat().st_size, "locale": "English"}
            localization_resources[kind] = resource_id
    npc_rows = records.get("NPC", [])
    scripts = {str(row.get("ScriptID")): row for row in records.get("Script", [])}
    counts = {"npc": 0, "dialogue": 0, "choices": 0, "verified_npc_links": 0,
              "inferred_script_links": 0}
    for kind, rows in localized.items():
        for row in rows:
            if kind == "npc":
                key = str(row.get("id", ""))
                record_kind = "NPC"
            else:
                key = f"{row.get('script_id', '')}:{row.get('dialogue_index', row.get('choice_index', ''))}"
                record_kind = "NPCDialogue" if kind == "dialogue" else "NPCChoice"
            if not key:
                continue
            record_id = f"localized:English:{record_kind}:{key}"
            relative_member = member_paths.get(kind, "")
            if source_path.is_file():
                provenance = f"{source_path.relative_to(root).as_posix()}!/{relative_member}"
            else:
                provenance = (source_path.relative_to(root) / relative_member).as_posix()
            entities[record_id] = {"kind": "localized_resource_record", "locale": "English",
                                   "record_kind": record_kind, "key": key,
                                   "source": provenance, "logical_root": "localization",
                                   "data": dict(row), "evidence": "identity key declared by English translation dataset"}
            if kind in localization_resources:
                _add_edge(edges, record_id, localization_resources[kind], "record_in_localization_resource",
                          evidence=f"English translation checkpoint member {relative_member}")
            if kind == "npc":
                matched = False
                for npc in npc_rows:
                    if str(npc.get("NPCID")) == key:
                        matched = True
                        native_id = f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}"
                        _add_edge(edges, native_id, record_id, "has_locale_variant", evidence="NPC.json record id equals NPC.NPCID")
                        counts["verified_npc_links"] += 1
                if not matched:
                    unresolved.append({"source": record_id, "reference": key, "field": "NPC.json id",
                                       "reason": "English NPC identity has no server NPC.NPCID match"})
            else:
                native = scripts.get(str(row.get("script_id", "")))
                if native:
                    _add_edge(edges, f"db:Script:{row.get('script_id')}", record_id,
                              "has_script_translation_candidate", status="inferred",
                              evidence="English dataset ScriptID equals server Script.ScriptID; exact segment mapping is pending NPCScript codec")
                    counts["inferred_script_links"] += 1
                else:
                    unresolved.append({"source": record_id, "reference": str(row.get("script_id", "")),
                                       "field": "translation ScriptID",
                                       "reason": "English dialogue/choice ScriptID has no server Script record"})
            counts[kind] += 1
    return {"source": source_path.relative_to(root).as_posix(), "sha256": archive_digest,
            "locale": "English", "counts": counts}


def _add_xml_quest_dependencies(server_root: Path, records: dict[str, list[dict[str, Any]]], item_tables: dict[str, str],
                                entities: dict[str, dict[str, Any]], edges: list[dict[str, str]],
                                unresolved: list[dict[str, str]], client_root: Path | None = None) -> dict[str, Any]:
    data_dir = server_root / "data"
    zones = {str(row.get("ZoneID")) for row in records.get("ZoneInfo", [])}
    npcs: dict[str, list[dict[str, Any]]] = {}
    for row in records.get("NPC", []):
        npcs.setdefault(str(row.get("NPCID")), []).append(row)
    item_class_by_name = {str(row.get("Name")): str(row.get("ItemClass")) for row in records.get("ItemClass", [])}
    option_by_nickname: dict[str, list[str]] = {}
    for row in records.get("OptionInfo", []):
        option_by_nickname.setdefault(str(row.get("Nickname") or ""), []).append(str(row.get("OptionType")))
    item_types = {class_id: {str(r.get("ItemType")) for r in records.get(table, [])}
                  for class_id, table in item_tables.items()}
    documents, quest_models, supported_tags, registry_source = parse_quest_documents(server_root)
    targets_by_id: dict[str, list[dict[str, Any]]] = {}
    for document in documents:
        document_id = document["entity_id"]
        entities[document_id] = {"kind": "quest_source", "source": document["path"], **document}
        if document.get("parse_status") == "unresolved":
            unresolved.append({"source": document_id, "reference": document["path"], "field": "quest_xml_parse",
                               "reason": document.get("parse_error", "quest/event XML could not be parsed")})
        for event_record in document.get("event_records", []):
            attrs = event_record["attributes"]
            stable_id = attrs.get("id", event_record["source_order"])
            event_id = f"xml-event:{document['path']}:{stable_id}"
            entities[event_id] = {"kind": "quest_event_trigger", "source": document["path"],
                                  "event_record": event_record,
                                  "source_status": document["status"],
                                  "runtime_evidence": document["status_evidence"]}
            _add_edge(edges, document_id, event_id, "defines_event_trigger", evidence="top-level event XML record")
            if attrs.get("zoneid"):
                zone_id = str(attrs["zoneid"])
                if zone_id in zones:
                    _add_edge(edges, event_id, f"db:ZoneInfo:{zone_id}", "event_trigger_in_zone",
                              evidence="event XML zoneid matches ZoneInfo.ZoneID")
                else:
                    unresolved.append({"source": event_id, "reference": zone_id, "field": "zoneid",
                                       "reason": "event trigger zone is not present in static ZoneInfo"})
    for model in quest_models:
        entity_id = model["entity_id"]
        model["source_entity"] = f"quest-source:{model['source']}"
        entities[entity_id] = {"kind": "quest_definition", "source": model["source"],
                               "id": model["id"], "title": model["name"], "name": model["name"],
                               "description": model["description"], "attributes": model["attributes"],
                               "quest_model": model}
        if model.get("id") is not None:
            targets_by_id.setdefault(str(model["id"]), []).append(model)

    for model in quest_models:
        source_id = model["entity_id"]
        for prerequisite in model["prerequisites"]:
            quest_id = str(prerequisite["quest_id"])
            candidates = targets_by_id.get(quest_id, [])
            same_document = [target for target in candidates if target["source"] == model["source"]]
            if len(same_document) == 1:
                target = same_document[0]
            else:
                active_candidates = [target for target in candidates if target["source_status"] == "runtime_active"]
                target = active_candidates[0] if model["source_status"] == "runtime_active" and len(active_candidates) == 1 else None
            if target:
                prerequisite.update({"entity_id": target["entity_id"], "status": "verified"})
                _add_edge(edges, source_id, target["entity_id"], "requires_quest", evidence="Happen/CompleteQuest/@id")
            else:
                prerequisite["status"] = "unresolved"
                unresolved.append({"source": source_id, "reference": quest_id, "field": "Happen/CompleteQuest/@id",
                                   "reason": "prerequisite ID is missing or ambiguous across source variants"})

        for action in model["event_actions"]:
            tag = action["type"]
            attrs = action["attributes"]
            if action["server_support"] == "unresolved":
                unresolved.append({"source": source_id, "reference": tag, "field": f"{action['phase']}/{tag}",
                                   "reason": f"tag is not registered by server GQuestElementFactory ({registry_source})"})
            if tag in {"SayNPC", "Script", "CompleteMessage", "FailMessage"} and attrs.get("target"):
                target_id = attrs["target"]
                matches = npcs.get(target_id, [])
                for npc in matches:
                    _add_edge(edges, source_id, f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}",
                              "talks_to_npc", evidence=f"{tag}/@target equals NPC.NPCID")
                if not matches:
                    unresolved.append({"source": source_id, "reference": target_id, "field": f"{tag}/@target",
                                       "reason": "target does not resolve to NPC.NPCID"})
            if tag in {"Warp", "SetDynamicZone", "EnterDynamicZone", "ClearDynamicZone"} and attrs.get("zoneid"):
                target_id = attrs["zoneid"]
                if target_id in zones:
                    _add_edge(edges, source_id, f"db:ZoneInfo:{target_id}", "uses_zone", evidence=f"{tag}/@zoneid")
                else:
                    unresolved.append({"source": source_id, "reference": target_id, "field": f"{tag}/@zoneid",
                                       "reason": "zone is dynamic or absent from static ZoneInfo"})
            if tag in {"GiveQuestItem", "LoseQuestItem"} and attrs.get("id"):
                item_id = attrs["id"]
                item_ids = {str(row.get("ItemType")) for row in records.get("GQuestItemInfo", [])}
                if item_id in item_ids:
                    relation = "rewards_quest_item" if tag == "GiveQuestItem" else "consumes_quest_item"
                    _add_edge(edges, source_id, f"db:GQuestItemInfo:{item_id}", relation, evidence=f"{tag}/@id")
                else:
                    unresolved.append({"source": source_id, "reference": item_id, "field": f"{tag}/@id",
                                       "reason": "quest item target missing from GQuestItemInfo"})
            if tag == "GiveItem":
                class_name, type_id = attrs.get("class", ""), attrs.get("type", "")
                class_id = item_class_by_name.get(class_name)
                if class_id in item_tables and type_id in item_types.get(class_id, set()):
                    target_table = item_tables[class_id]
                    _add_edge(edges, source_id, f"db:{target_table}:{type_id}", "rewards_item", evidence="GiveItem/@class and @type")
                elif class_name == "GQUEST_ITEM" and type_id in {str(r.get("ItemType")) for r in records.get("GQuestItemInfo", [])}:
                    _add_edge(edges, source_id, f"db:GQuestItemInfo:{type_id}", "rewards_quest_item", evidence="GiveItem/@class and @type")
                else:
                    unresolved.append({"source": source_id, "reference": f"{class_name}:{type_id}",
                                       "field": "GiveItem/@class,type", "reason": "reward item class/type did not resolve"})
                option_name = attrs.get("option", "")
                if option_name:
                    matches = option_by_nickname.get(option_name, [])
                    if len(matches) == 1:
                        _add_edge(edges, source_id, f"db:OptionInfo:{matches[0]}", "rewards_with_option",
                                  evidence="GiveItem/@option matches OptionInfo.Nickname")
                    else:
                        unresolved.append({"source": source_id, "reference": option_name, "field": "GiveItem/@option",
                                           "reason": "option nickname missing or ambiguous"})
            for value in [*attrs.values(), action.get("text", "")]:
                for lua_reference in re.findall(r"[A-Za-z0-9_./-]+\.lua", value, re.I):
                    lua_files = [p for p in (data_dir / "lua").rglob("*.lua") if p.name.casefold() == Path(lua_reference).name.casefold()]
                    if len(lua_files) == 1:
                        target = f"file:server:{lua_files[0].relative_to(server_root).as_posix()}"
                        _add_edge(edges, source_id, target, "references_lua_script", evidence=f"explicit {tag} text/attribute filename")
                    else:
                        unresolved.append({"source": source_id, "reference": lua_reference, "field": f"{tag}/Lua path",
                                           "reason": "Lua filename does not resolve uniquely under data/lua"})

        for role, relation in (("starting_npcs", "may_start_at_npc"), ("ending_npcs", "may_end_at_npc")):
            for role_ref in model[role]:
                for npc in npcs.get(str(role_ref["npc_id"]), []):
                    _add_edge(edges, source_id, f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}",
                              relation, status="inferred", evidence=role_ref["evidence"])

    client_declarations: list[str] = []
    if client_root:
        header = client_root / "VS_UI/src/header/VS_UI_filepath.h"
        if header.is_file():
            for line_no, line in enumerate(header.read_text(encoding="latin1").splitlines(), 1):
                match = re.match(r'\s*#\s*define\s+(QUEST_XML_FILE|QUEST_EVENT_XML_FILE)\s+"([^"]+)"', line)
                if not match:
                    continue
                macro, filename = match.groups()
                declaration_id = f"client-quest-source:{macro}"
                entities[declaration_id] = {"kind": "client_quest_source_declaration",
                                            "source": "client-source:VS_UI/src/header/VS_UI_filepath.h",
                                            "line": line_no, "macro": macro, "path": filename,
                                            "container": "RPK_TUTORIAL_ETC", "asset_present_in_source": False}
                client_declarations.append(declaration_id)
                matching_sources = [doc for doc in documents if Path(doc["path"]).name == Path(filename).name]
                if matching_sources:
                    _add_edge(edges, declaration_id, matching_sources[0]["entity_id"], "uses_matching_quest_source",
                              status="inferred", evidence="matching basename; client source stores the XML in an RPK")
                unresolved.append({"source": declaration_id, "reference": filename, "field": macro,
                                   "reason": "client source declares the packed quest XML, but the packed asset is not present in this checkout"})

    legacy_bins = sorted((data_dir).glob("Quest *.bin"))
    for path in legacy_bins:
        source_id = f"file:server:{path.relative_to(server_root).as_posix()}"
        if source_id in entities:
            entities[source_id]["quest_status"] = "legacy_unparsed"
            entities[source_id]["semantic_parser"] = None
        unresolved.append({"source": source_id, "reference": path.name, "field": "legacy_quest_binary",
                           "reason": "packed race-specific quest format is inventoried but has no decoded schema yet"})

    database_models = sorted(entity_id for entity_id, node in entities.items()
                             if node.get("quest_model", {}).get("format") == "database_mission_quest")
    active_sources = sorted(doc["entity_id"] for doc in documents if doc["status"] == "runtime_active")
    return {
        "format": "darkeden-quest-catalog", "version": 1,
        "source_documents": [doc["entity_id"] for doc in documents],
        "xml_quest_models": [model["entity_id"] for model in quest_models],
        "database_quest_models": database_models,
        "active_server_sources": active_sources,
        "client_source_declarations": client_declarations,
        "registered_server_elements": sorted(supported_tags),
        "dialogue_transport": {
            "quest_xml": {"behavior_source": "server parses SimpleGQuest.xml and EventGQuest.xml",
                          "presentation_source": "client loads QUEST_XML_FILE and QUEST_EVENT_XML_FILE from RPK_TUTORIAL_ETC",
                          "progress_packet": "GCExecuteElement carries quest ID, phase, and step index; client resolves display text from its local XML",
                          "evidence": ["src/server/gameserver/GQuestInfo.cpp", "src/server/gameserver/GQuestExecuteElement.cpp",
                                       "VS_UI/src/vs_ui_gamecommon2.cpp", "VS_UI/src/header/VS_UI_filepath.h"]},
            "legacy_npc_static": {"transport": "script ID and subject/content index",
                                  "client_lookup": "MNPCScriptTable resolves local strings",
                                  "resource_key": "FILE_INFO_NPC_SCRIPT_INFO",
                                  "resource_hint": "Data/Info/NPCScript.inf (commented legacy default in Client/MFileDef.h; runtime path comes from file-def config)"},
            "legacy_npc_dynamic": {"transport": "inline text strings in packet",
                                   "server_sources": ["Script.Subject", "Script.Content"],
                                   "packets": ["GCNPCSayDynamic", "GCNPCAskDynamic"]},
        },
        "counts": {"source_documents": len(documents), "xml_quests": len(quest_models),
                   "active_xml_quests": sum(model["source_status"] == "runtime_active" for model in quest_models),
                   "dormant_or_legacy_xml_quests": sum(model["source_status"] != "runtime_active" for model in quest_models),
                   "database_quests": len(database_models), "client_source_declarations": len(client_declarations)},
    }


def _add_lua_dependencies(server_root: Path, records: dict[str, list[dict[str, Any]]],
                          edges: list[dict[str, str]], unresolved: list[dict[str, str]]) -> None:
    class_ids = {str(row.get("ItemClass")) for row in records.get("ItemClass", [])}
    option_ids = {str(row.get("OptionType")) for row in records.get("OptionInfo", [])}
    lua_root = server_root / "data" / "lua"
    lua_paths = sorted(lua_root.rglob("*.lua"))
    by_relative = {p.relative_to(lua_root).as_posix().casefold(): p for p in lua_paths}
    for path in lua_paths:
        source = f"file:server:{path.relative_to(server_root).as_posix()}"
        text = path.read_text(encoding="latin1")
        class_block = re.search(r"ItemClassInfo\s*=\s*\{(.*?)\}", text, re.S)
        if class_block:
            for match in re.finditer(r'\["([^\"]+)"\]\s*=\s*(\d+)', class_block.group(1)):
                name, class_id = match.groups()
                if class_id in class_ids:
                    _add_edge(edges, source, f"db:ItemClass:{class_id}", "references_item_class", evidence=f"ItemClassInfo.{name}")
                else:
                    unresolved.append({"source": source, "reference": class_id, "field": f"ItemClassInfo.{name}", "reason": "class ID missing from ItemClass"})
        option_block = re.search(r"OptionInfo\s*=\s*\{(.*?)\n\s*\}\s*\n", text, re.S)
        if option_block:
            for match in re.finditer(r'\["([^\"]+)"\]\s*=\s*(\d+)', option_block.group(1)):
                nickname, option_id = match.groups()
                if option_id in option_ids:
                    _add_edge(edges, source, f"db:OptionInfo:{option_id}", "references_option", evidence=f"OptionInfo[{nickname}]")
                else:
                    unresolved.append({"source": source, "reference": option_id, "field": f"OptionInfo[{nickname}]", "reason": "option ID missing from OptionInfo"})
        code = re.sub(r"--\[(=*)\[.*?\]\1\]", "", text, flags=re.S)
        code = re.sub(r"--[^\r\n]*", "", code)
        for call in re.finditer(r"\b(require|dofile|loadfile)\s*\(?\s*['\"]([^'\"]+)['\"]", code):
            loader, reference = call.groups()
            normalized = reference.replace("\\", "/").lstrip("./").casefold()
            candidates = [normalized] if normalized.endswith(".lua") else [normalized.replace(".", "/") + ".lua"]
            target_path = by_relative.get(candidates[0])
            exact = target_path is not None
            if target_path is None:
                basename = Path(candidates[0]).name
                matches = [p for p in lua_paths if p.name.casefold() == basename]
                target_path = matches[0] if len(matches) == 1 else None
            if target_path is not None:
                _add_edge(edges, source, f"file:server:{target_path.relative_to(server_root).as_posix()}",
                          "loads_lua_script", status="verified" if exact else "inferred",
                          evidence=f"literal {loader}({reference!r}) call")
            else:
                unresolved.append({"source": source, "reference": reference, "field": f"{loader}()",
                                   "reason": "Lua import target is missing or ambiguous under data/lua"})
    compile_list = server_root / "data" / "lua" / "luaAllCompile"
    if compile_list.is_file():
        for line in compile_list.read_text(encoding="latin1").splitlines():
            match = re.search(r"\bluac\s+-o\s+([^\s]+\.luc)\s+([^\s]+\.lua)\b", line)
            if not match:
                continue
            output, source_name = match.groups()
            source_path = Path("data/lua") / source_name
            output_path = source_path.with_name(output)
            source_id = f"file:server:{source_path.as_posix()}"
            output_id = f"file:server:{output_path.as_posix()}"
            if (server_root / source_path).is_file() and (server_root / output_path).is_file():
                _add_edge(edges, source_id, output_id, "compiled_lua_counterpart", evidence="luaAllCompile luac -o command")


def _add_effect_definitions(server_root: Path, records: dict[str, list[dict[str, Any]]],
                            entities: dict[str, dict[str, Any]], edges: list[dict[str, str]],
                            unresolved: list[dict[str, str]]) -> str:
    path = server_root / "src" / "server" / "gameserver" / "Effect.h"
    if not path.is_file():
        return ""
    raw = path.read_bytes()
    source_text = raw.decode("latin1")
    match = re.search(r"enum\s+EffectClass\s*\{(.*?)\};", source_text, re.S)
    if not match:
        unresolved.append({"source": "source:Effect.h", "reference": "EffectClass", "field": "enum", "reason": "EffectClass enum not found"})
        return hashlib.sha256(raw).hexdigest()
    body = re.sub(r"/\*.*?\*/|//[^\n]*", "", match.group(1), flags=re.S)
    current_value = -1
    effect_by_id: dict[int, list[str]] = {}
    for part in body.split(","):
        declaration = re.match(r"\s*(EFFECT_CLASS_[A-Z0-9_]+)\s*(?:=\s*(-?\d+))?\s*$", part)
        if not declaration:
            continue
        name, explicit = declaration.groups()
        current_value = int(explicit) if explicit is not None else current_value + 1
        entity_id = f"code-effect:{name}"
        entities[entity_id] = {"kind": "effect", "source": "src/server/gameserver/Effect.h",
                               "name": name, "id": current_value}
        effect_by_id.setdefault(current_value, []).append(entity_id)

    for row in records.get("EffectItemInfo", []):
        source = f"db:EffectItemInfo:{row.get('ItemType')}"
        effect_id = str(row.get("EffectClass") or "")
        try:
            targets = effect_by_id.get(int(effect_id), [])
        except ValueError:
            targets = []
        for target in targets:
            _add_edge(edges, source, target, "applies_effect", evidence="EffectItemInfo.EffectClass matches Effect::EffectClass")
        if effect_id and not targets:
            unresolved.append({"source": source, "reference": effect_id, "field": "EffectClass", "reason": "numeric value does not resolve to Effect::EffectClass"})

    for row in records.get("MonsterInfo", []):
        source = f"db:MonsterInfo:{row.get('MType')}"
        for token in (part.strip() for part in str(row.get("DefaultEffects") or "").split(",") if part.strip()):
            target = f"code-effect:EFFECT_CLASS_{token}"
            if target in entities:
                _add_edge(edges, source, target, "starts_with_effect", evidence="MonsterInfo.DefaultEffects token matches EffectClass enum")
            else:
                unresolved.append({"source": source, "reference": token, "field": "DefaultEffects", "reason": "token has no exact EffectClass enum member"})
    return hashlib.sha256(raw).hexdigest()


def _add_monster_treasure_dependencies(server_root: Path, records: dict[str, list[dict[str, Any]]],
                                       edges: list[dict[str, str]], unresolved: list[dict[str, str]]) -> None:
    files = {p.name.casefold(): p for p in (server_root / "data").rglob("*") if p.is_file()}
    for monster in records.get("MonsterInfo", []):
        if str(monster.get("HasTreasure")) not in {"1", "true", "TRUE"}:
            continue
        if str(monster.get("MonsterClass")) == "0":
            stem = str(monster.get("EName") or "")
        else:
            stem = f"Class{monster.get('MonsterClass')}"
        source = f"db:MonsterInfo:{monster.get('MType')}"
        for race in ("slayer", "vampire", "ousters"):
            filename = f"{stem}.{race}.bin"
            target_file = files.get(filename.casefold())
            if target_file:
                target = f"file:server:{target_file.relative_to(server_root).as_posix()}"
                _add_edge(edges, source, target, "uses_treasure_table",
                          evidence="MonsterInfo filename rule and MonsterManager killer-race selection",
                          condition=f"treasure_owner_race={race}")
            else:
                unresolved.append({"source": source, "reference": filename, "field": "MonsterClass/HasTreasure", "reason": "runtime-required treasure file missing"})


def _client_layout(root: Path) -> dict[str, Any]:
    """Recognize a source checkout or common installed-client directory roots."""
    header = root / "VS_UI" / "src" / "header" / "VS_UI_filepath.h"
    if header.is_file():
        return {"root": root, "layout": "source_checkout", "header": header, "data_root": None}
    if root.name.casefold() == "data" and (root / "Info").is_dir():
        return {"root": root.parent, "layout": "installed_client", "header": None, "data_root": root}
    candidates = ["Data", "DARKEDEN/Data", "DARKEDEN/DARKEDEN/Data"]
    data_root = next((resolve_client_path(root, relative) for relative in candidates
                      if resolve_client_path(root, relative).is_dir()), None)
    if data_root:
        return {"root": root, "layout": "installed_client", "header": None, "data_root": data_root}
    return {"root": root, "layout": "unrecognized", "header": None, "data_root": None}


def _visual_asset_model(path: Path, entity_id: str, unresolved: list[dict[str, str]]) -> dict[str, Any] | None:
    suffix = path.suffix.lower()
    if suffix in VISUAL_SUFFIXES:
        try:
            model = inspect_visual_bytes(path.read_bytes(), suffix)
            model["parser_source"] = "client/Client/SpriteLib and client/tools/engine/sprite format implementations"
            return model
        except (OSError, VisualFormatError) as exc:
            reason = f"visual codec could not establish a lossless parse: {exc}"
            unresolved.append({"source": entity_id, "reference": path.name, "field": "visual_binary", "reason": reason})
            return {"format": f"darkeden-{suffix[1:]}", "decode_status": "unresolved",
                    "roundtrip_status": "unverified", "reason": str(exc)}
    if suffix in UNPARSED_PACK_SUFFIXES:
        return {"format": f"darkeden-{suffix[1:]}", "decode_status": "unresolved",
                "roundtrip_status": "not_implemented", "reason": "packed visual format is inventoried but has no lossless codec yet"}
    return None


def _client_inventory_metadata(path: Path, root_index: int, layout: dict[str, Any],
                               inventory: dict[tuple[int, str], dict[str, Any]] | None) -> dict[str, Any]:
    relative = _client_relative_path(layout["root"], path)
    row = inventory.get((root_index, relative.casefold())) if inventory is not None else None
    if row:
        return row
    return {"path": relative, "size": path.stat().st_size, "sha256": _sha256(path)}


def _add_files(server_root: Path, client_roots: list[Path], item_tables: dict[str, str], item_catalog: dict[str, Any],
               entities: dict[str, dict[str, Any]],
               edges: list[dict[str, str]], unresolved: list[dict[str, str]],
               inspect_client_visuals: bool = True,
               client_inventory: dict[tuple[int, str], dict[str, Any]] | None = None,
               map_model_cache: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    server_data = server_root / "data"
    file_counts: dict[str, int] = {}
    data_files = sorted(p for p in server_data.rglob("*") if p.is_file() and not p.name.startswith("."))
    data_by_name = {p.name.casefold(): p for p in data_files}
    for path in data_files:
        rel = path.relative_to(server_root).as_posix()
        suffix = path.suffix.lower()
        kind = {".bin": "treasure", ".smp": "map_surface", ".ssi": "map_index", ".lua": "lua_script", ".luc": "lua_bytecode", ".xml": "xml_resource"}.get(suffix, "server_resource")
        entity_id = f"file:server:{rel}"
        fingerprint = _sha256(path)
        entities[entity_id] = {"kind": kind, "source": rel, "logical_root": "server",
                               "sha256": fingerprint, "size": path.stat().st_size}
        if suffix in {".smp", ".ssi"}:
            try:
                cached = (map_model_cache or {}).get(entity_id, {})
                map_model = (cached.get("model") if cached.get("sha256") == fingerprint
                             else inspect_map_bytes(path.read_bytes(), suffix))
            except Exception as exc:
                # One unsupported or damaged map must remain a visible catalog
                # entity without preventing unrelated resources from indexing.
                map_model = {"format": f"darkeden-server-{suffix[1:]}", "decode_status": "unresolved",
                             "reason": str(exc)}
                unresolved.append({"source": entity_id, "reference": rel, "field": "map_binary",
                                   "reason": f"map decoder could not establish a lossless parse: {exc}"})
            entities[entity_id]["map_model"] = map_model
        file_counts[kind] = file_counts.get(kind, 0) + 1

    # Treasure BINs are decoded with the existing lossless codec. Link only
    # identifiers that the shared item/option catalog can actually resolve.
    item_classes = item_catalog.get("item_classes", {})
    item_ids = item_catalog.get("items_by_class", {})
    option_ids = {int(i) for i in item_catalog.get("options", [])}
    source_treasures = server_root / "content" / "src" / "treasure"
    for path in sorted(source_treasures.glob("*.json")):
        doc = load_json(path)
        source_id = f"file:server:content/src/treasure/{path.name}"
        entities[source_id] = {"kind": "treasure_source", "source": path.relative_to(server_root).as_posix(),
                               "logical_root": "server",
                               "sha256": _sha256(path), "size": path.stat().st_size}
        for ti, treasure in enumerate(doc["treasures"]):
            for group in treasure["item_classes"]:
                class_id = str(group["id"])
                for item in group["items"]:
                    type_id = str(item["type_id"])
                    item_table = item_tables.get(class_id)
                    if class_id in item_classes and type_id in {str(i) for i in item_ids.get(class_id, [])} and item_table:
                        _add_edge(edges, source_id, f"db:{item_table}:{type_id}", "may_drop_item", evidence=f"treasure[{ti}]")
                    for option in item["options"]:
                        oid = int(option["id"])
                        if oid in option_ids:
                            _add_edge(edges, source_id, f"db:OptionInfo:{oid}", "may_apply_option", evidence=f"treasure[{ti}]")
        fixture = server_root / "content" / "reference" / "treasure" / doc["source_file"]
        if fixture.is_file():
            try:
                decode_binary(fixture.read_bytes(), fixture.name)
                compiled = encode_binary(doc, fixture.name, item_catalog)
            except ContentError as exc:
                unresolved.append({"source": source_id, "reference": fixture.name, "field": "fixture", "reason": f"treasure codec validation failed: {exc}"})
            else:
                if compiled == fixture.read_bytes():
                    target = f"file:server:content/reference/treasure/{fixture.name}"
                    entities.setdefault(target, {"kind": "treasure_fixture", "source": fixture.relative_to(server_root).as_posix(),
                                                  "logical_root": "server",
                                                  "sha256": _sha256(fixture), "size": fixture.stat().st_size})
                    _add_edge(edges, source_id, target, "compiles_byte_for_byte_to")
                else:
                    unresolved.append({"source": source_id, "reference": fixture.name, "field": "fixture", "reason": "compiled source differs from reference BIN"})

    # XML travel definitions are retained as source nodes. IDs are not linked
    # to waypoints because the current WayPointInfo schema has no corresponding
    # ID column; that join remains explicitly unresolved.
    for path in sorted(server_data.glob("*.xml")):
        source_id = f"file:server:data/{path.name}"
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            unresolved.append({"source": source_id, "reference": "XML parse", "field": "document", "reason": str(exc)})
            continue
        if root.tag.lower() == "travelways":
            for node in root.findall(".//Way"):
                wid = node.attrib.get("id")
                if wid:
                    unresolved.append({"source": source_id, "reference": wid, "field": "Way/@id", "reason": "no stable WayID in current WayPointInfo schema"})

    layouts = [_client_layout(root) for root in client_roots]
    source_layouts = [layout for layout in layouts if layout["layout"] == "source_checkout"]
    installed_layouts = [layout for layout in layouts if layout["layout"] == "installed_client"]
    client_summary: dict[str, Any] = {"provided": bool(client_roots), "assets": 0, "declared_resources": 0,
                                      "installed_assets": 0, "source_repositories": 0,
                                      "installed_clients": 0, "tools": [],
                                      "roots": [{"input_index": index + 1, "layout": x["layout"]}
                                                for index, x in enumerate(layouts)]}
    if not client_roots:
        return {"server_file_counts": file_counts, "client": client_summary}
    client_summary["source_repositories"] = len(source_layouts)
    client_summary["installed_clients"] = len(installed_layouts)
    installed_by_basename: dict[str, list[Path]] = {}
    for installed in installed_layouts:
        for asset_path in _iter_files_sorted(installed["data_root"]):
            installed_by_basename.setdefault(asset_path.name.casefold(), []).append(asset_path)
    for index, layout in enumerate(layouts, 1):
        if layout["layout"] == "unrecognized":
            unresolved.append({"source": f"client:root:{index}", "reference": f"client_root_{index}", "field": "client_root",
                               "reason": "client root is neither a source checkout nor a recognized installed Data tree"})
    for layout in source_layouts:
        client_root = layout["root"]
        header = layout["header"]
        raw = header.read_bytes()
        header_text = raw.decode("latin1")
        # Macro spellings and literal asset paths come from the maintained
        # client header. Macro concatenation stays symbolic unless a single
        # path literal can be recovered; no parser guesses at expanded paths.
        for line_no, line in enumerate(header_text.splitlines(), 1):
            match = re.match(r"\s*#\s*define\s+(\w+)\s+(.*)", line)
            if not match:
                continue
            macro, expression = match.groups()
            if not macro.startswith(("SPK_", "ISPK_", "ASPK_", "SSPK_", "CFPK_", "EFPK_", "RPK_", "FILE_INFO_", "TXT_")):
                continue
            literals = re.findall(r'"([^\"]+\.(?:spk|spki|ispk|ispki|aspk|sspk|cfpk|cfpki|efpk|efpki|afpk|afpki|ppk|rpk|inf|txt))"', expression, re.I)
            refs = []
            for literal in literals:
                refs.append(literal.replace("\\", "/"))
            entity_id = f"client-macro:{macro}"
            entities[entity_id] = {"kind": "client_asset_declaration", "source": "VS_UI/src/header/VS_UI_filepath.h",
                                   "logical_root": "client-source", "line": line_no,
                                   "expression": expression.strip(), "paths": refs}
            client_summary["declared_resources"] += 1
            if refs:
                for literal in refs:
                    normalized = Path(literal.replace("\\", "/"))
                    possible = [client_root / "DarkEden" / normalized, client_root / "English" / normalized]
                    possible.extend(base / normalized for installed in installed_layouts
                                    for base in (installed["root"], installed["data_root"]))
                    existing = next((p for p in possible if p.is_file()), None)
                    asset_status, evidence = "verified", "macro literal path resolves exactly"
                    if existing is None:
                        basename_matches = installed_by_basename.get(normalized.name.casefold(), [])
                        if len(basename_matches) == 1:
                            existing = basename_matches[0]
                            asset_status, evidence = "inferred", "only installed asset with this basename; directory path was not declared"
                        elif basename_matches:
                            unresolved.append({"source": entity_id, "reference": literal, "field": "macro_path",
                                               "reason": "basename matches multiple installed assets; exact path is unresolved"})
                            continue
                    if existing:
                        owner = next((candidate for candidate in layouts if candidate["root"] in existing.parents or candidate["root"] == existing), layout)
                        owner_index = next((i for i, candidate in enumerate(layouts, 1)
                                            if candidate is owner), 0)
                        metadata = _client_inventory_metadata(existing, owner_index, owner, client_inventory)
                        rel = metadata["path"]
                        target = (f"file:client-install:{rel}" if owner["layout"] == "installed_client"
                                  else f"file:client-source:{rel}")
                        asset_entity = {"kind": "client_asset", "source": rel,
                                        "logical_root": ("client-install" if owner["layout"] == "installed_client" else "client-source"),
                                        "sha256": metadata["sha256"], "size": metadata["size"],
                                        "layout": owner["layout"]}
                        if existing.suffix.lower() in {".map", ".smp", ".ssi"}:
                            try:
                                cached = (map_model_cache or {}).get(target, {})
                                asset_entity["map_model"] = (cached.get("model") if cached.get("sha256") == metadata["sha256"]
                                                             else inspect_map_bytes(existing.read_bytes(), existing.suffix))
                            except Exception as exc:
                                asset_entity["map_model"] = {"format": "darkeden-client-map" if existing.suffix.lower() == ".map" else f"darkeden-server-{existing.suffix[1:].lower()}",
                                                             "decode_status": "unresolved", "reason": str(exc)}
                                unresolved.append({"source": target, "reference": rel, "field": "map_binary",
                                                   "reason": f"map decoder could not establish a lossless parse: {exc}"})
                        visual_model = (_visual_asset_model(existing, target, unresolved)
                                        if inspect_client_visuals else None)
                        if visual_model:
                            asset_entity["visual_model"] = visual_model
                        is_new_asset = target not in entities
                        entities.setdefault(target, asset_entity)
                        if is_new_asset:
                            client_summary["assets"] += 1
                            if owner["layout"] == "installed_client":
                                client_summary["installed_assets"] += 1
                        _add_edge(edges, entity_id, target, "declares_asset_path", status=asset_status, evidence=evidence)
                    else:
                        unresolved.append({"source": entity_id, "reference": literal, "field": "macro_path", "reason": "declared by client source but asset is not in checkout"})
            else:
                unresolved.append({"source": entity_id, "reference": expression.strip(), "field": "macro_expression", "reason": "macro concatenation or symbolic path was not expanded"})
    for source_index, layout in enumerate(layouts, 1):
        if layout["layout"] != "source_checkout":
            continue
        client_root = layout["root"]
        for rel in ("tools/viewers/item_viewer", "tools/viewers/creature_viewer", "tools/viewers/effect_viewer", "tools/viewers/map_viewer", "tools/viewers/sprite_viewer", "tools/viewers/zone_parser", "tools/resource_management"):
            if (client_root / rel).is_dir() and rel not in client_summary["tools"]:
                client_summary["tools"].append(rel)
        source_asset_roots = [client_root / "English" / "Data", client_root / "DarkEden" / "Data"]
        for asset_root in source_asset_roots:
            for path in sorted(asset_root.rglob("*")) if asset_root.is_dir() else []:
                if path.is_file():
                    metadata = _client_inventory_metadata(path, source_index, layout, client_inventory)
                    rel = metadata["path"]
                    target = f"file:client-source:{rel}"
                    if target not in entities:
                        asset_entity = {"kind": "client_asset", "source": rel, "logical_root": "client-source",
                                        "sha256": metadata["sha256"], "size": metadata["size"],
                                        "layout": "source_checkout"}
                        if path.suffix.lower() in {".map", ".smp", ".ssi"}:
                            try:
                                cached = (map_model_cache or {}).get(target, {})
                                asset_entity["map_model"] = (cached.get("model") if cached.get("sha256") == metadata["sha256"]
                                                             else inspect_map_bytes(path.read_bytes(), path.suffix))
                            except Exception as exc:
                                asset_entity["map_model"] = {"format": "darkeden-client-map" if path.suffix.lower() == ".map" else f"darkeden-server-{path.suffix[1:].lower()}",
                                                              "decode_status": "unresolved", "reason": str(exc)}
                                unresolved.append({"source": target, "reference": rel, "field": "map_binary",
                                                   "reason": f"map decoder could not establish a lossless parse: {exc}"})
                        visual_model = (_visual_asset_model(path, target, unresolved)
                                        if inspect_client_visuals else None)
                        if visual_model:
                            asset_entity["visual_model"] = visual_model
                        entities[target] = asset_entity
                        client_summary["assets"] += 1
    for root_index, layout in enumerate(layouts, 1):
        if layout["layout"] != "installed_client":
            continue
        client_root, data_root = layout["root"], layout["data_root"]
        for path in _iter_files_sorted(data_root):
            metadata = _client_inventory_metadata(path, root_index, layout, client_inventory)
            rel = metadata["path"]
            target = f"file:client-install:{rel}"
            entity = {"kind": "client_asset", "source": rel, "logical_root": "client-install",
                      "sha256": metadata["sha256"], "size": metadata["size"],
                      "layout": "installed_client"}
            suffix = path.suffix.lower()
            if suffix in {".map", ".smp", ".ssi"}:
                try:
                    cached = (map_model_cache or {}).get(target, {})
                    entity["map_model"] = (cached.get("model") if cached.get("sha256") == metadata["sha256"]
                                            else inspect_map_bytes(path.read_bytes(), suffix))
                except Exception as exc:
                    entity["map_model"] = {"format": "darkeden-client-map" if suffix == ".map" else f"darkeden-server-{suffix[1:]}",
                                            "decode_status": "unresolved", "reason": str(exc),
                                            "parser_source": "client/tools/engine/sprite/src/zone.c" if suffix == ".map" else "server/src/server/gameserver/Zone.cpp"}
                    unresolved.append({"source": target, "reference": rel, "field": "map_binary",
                                       "reason": f"map decoder could not establish a lossless parse: {exc}"})
            visual_model = (_visual_asset_model(path, target, unresolved)
                            if inspect_client_visuals else None)
            if visual_model:
                entity["visual_model"] = visual_model
            is_new_asset = target not in entities
            if is_new_asset:
                entities[target] = entity
                client_summary["assets"] += 1
                client_summary["installed_assets"] += 1
            elif "map_model" in entity:
                entities[target].setdefault("map_model", entity["map_model"])
    client_dependency_counts = {"file_def_paths": 0, "client_zone_records": 0,
                                "client_zone_map_links": 0,
                                "client_creature_records": 0, "client_npc_records": 0}
    for layout in installed_layouts:
        counts = add_installed_client_dependencies(
            layout["root"], entities, edges, unresolved,
            {key.rsplit(":", 1)[-1] for key in entities if key.startswith("db:ZoneInfo:")}
        )
        for key, value in counts.items():
            client_dependency_counts[key] += value
    # The current CRarFile implementation strips an .rpk suffix and opens
    # members from the resulting sibling directory. Index only members that
    # actually exist there, and keep this convention-based relation inferred.
    assets = {key: value for key, value in entities.items() if value.get("kind") == "client_asset"}
    for archive_id, archive in assets.items():
        archive_path = Path(str(archive.get("source", "")))
        if archive_path.suffix.casefold() != ".rpk":
            continue
        prefix = archive_id.split(":", 2)[:2]
        namespace = ":".join(prefix) + ":"
        loose_root = archive_path.with_suffix("").as_posix().rstrip("/").casefold() + "/"
        for member_key, member in assets.items():
            member_path = str(member.get("source", "")).casefold()
            if member_key.startswith(namespace) and member_path.startswith(loose_root):
                _add_edge(edges, archive_id, member_key, "rpk_loose_member_available", status="inferred",
                          evidence="client CRarFile::SetRAR maps .rpk to a same-stem directory; Open reads its member files")
    client_summary.update(client_dependency_counts)
    return {"server_file_counts": file_counts, "client": client_summary}


def _add_project_resources(server_root: Path, entities: dict[str, dict[str, Any]],
                           edges: list[dict[str, str]], unresolved: list[dict[str, str]],
                           available_roots: set[str]) -> dict[str, Any]:
    """Index registered project inputs and manifest-declared generated outputs.

    This extends the existing unified graph with project and generated roots.
    Project-owned files retain project-relative paths; artifact files retain
    paths relative to each declared output directory. No decoded resource
    properties are copied into the project nodes.
    """
    projects_root = server_root / "content" / "projects"
    manifests = sorted(projects_root.rglob("studio-project.json")) if projects_root.is_dir() else []
    parsed: list[tuple[Path, Path, dict[str, Any]]] = []
    for manifest in manifests:
        try:
            document = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            unresolved.append({"source": f"file:server:{manifest.relative_to(server_root).as_posix()}",
                               "reference": manifest.name, "field": "project_manifest",
                               "reason": f"project manifest could not be decoded: {exc}",
                               "target_kind": "project"})
            continue
        project_id = str(document.get("project_id", ""))
        if document.get("format") != "darkeden-content-project" or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", project_id):
            unresolved.append({"source": f"file:server:{manifest.relative_to(server_root).as_posix()}",
                               "reference": project_id or manifest.name, "field": "project_id",
                               "reason": "manifest does not declare a supported content project identity",
                               "target_kind": "project"})
            continue
        project_root = manifest.parent.resolve()
        parsed.append((manifest, project_root, document))

    registered = {str(document["project_id"]) for _, _, document in parsed}
    projects = []
    generated_files = 0
    owned_files = 0
    installed_assets_by_path = {str(value.get("source", "")).casefold(): key
                                for key, value in entities.items()
                                if key.startswith("file:client-install:")}
    server_files_by_path = {str(value.get("source", "")).casefold(): key
                            for key, value in entities.items()
                            if key.startswith("file:server:")}
    for manifest, project_root, document in parsed:
        project_id = str(document["project_id"])
        project_root_key = f"project/{project_id}"
        project_entity = f"project:{project_id}"
        manifest_id = f"file:{project_root_key}:studio-project.json"
        manifest_rel = "studio-project.json"
        manifest_entity = {"kind": "project_manifest", "source": manifest_rel,
                           "logical_root": project_root_key, "sha256": _sha256(manifest),
                           "size": manifest.stat().st_size}
        entities[manifest_id] = manifest_entity
        entities[project_entity] = {"kind": "content_project", "source": manifest_rel,
                                    "logical_root": project_root_key, "name": document.get("name", project_id),
                                    "project_version": document.get("project_version", ""),
                                    "manifest": manifest_id}
        _add_edge(edges, project_entity, manifest_id, "defined_by_project_manifest",
                  evidence="project_id and manifest format are read from studio-project.json")
        projects.append({"project_id": project_id, "manifest": manifest.relative_to(server_root).as_posix(),
                         "manifest_sha256": _sha256(manifest), "project_root": project_root_key})

        project_root_resolved = project_root.resolve()
        project_output_prefixes: list[Path] = []
        for declaration in document.get("artifacts", []):
            if not isinstance(declaration, dict) or not isinstance(declaration.get("output"), str):
                continue
            candidate = (project_root / declaration["output"]).resolve()
            if candidate == project_root_resolved or project_root_resolved in candidate.parents:
                project_output_prefixes.append(candidate)

        def register_file(path: Path, logical_root: str, relative: str, kind: str) -> str | None:
            resource_id = f"file:{logical_root}:{relative}"
            digest = _sha256(path)
            entity = {"kind": kind, "source": relative, "logical_root": logical_root,
                      "sha256": digest, "size": path.stat().st_size}
            previous = entities.get(resource_id)
            if previous:
                if previous.get("sha256") != digest:
                    unresolved.append({"source": resource_id, "reference": f"{logical_root}:{relative}",
                                       "logical_root": logical_root,
                                       "field": "resource_identity_collision",
                                       "reason": "the same root-relative identity resolves to different file bytes",
                                       "target_kind": "file"})
                    return None
                return resource_id
            entities[resource_id] = entity
            return resource_id

        # Catalog all durable project-local files outside transient build/ and
        # manifest-declared output directories. Directory/extension hints do
        # not assert which subsystem consumes a file.
        for path in _iter_files_sorted(project_root):
            relative = path.relative_to(project_root).as_posix()
            rel_parts = Path(relative).parts
            if rel_parts and rel_parts[0].casefold() == "build":
                continue
            resolved_path = path.resolve()
            if any(resolved_path == prefix or prefix in resolved_path.parents for prefix in project_output_prefixes):
                continue
            file_id = register_file(path, project_root_key, relative, "project_resource")
            if file_id:
                _add_edge(edges, project_entity, file_id, "contains_project_resource",
                          status="inferred", evidence="file is under the project root and outside transient build/output paths")
                owned_files += 1

        # Resolve the source paths named by each project resource group. A
        # path outside the project root may point into this server checkout;
        # it is represented under the server root only when that containment
        # is exact and safe.
        for resource_name, definition in sorted(document.get("resources", {}).items()):
            if not isinstance(definition, dict) or not isinstance(definition.get("source"), str):
                unresolved.append({"source": project_entity, "reference": str(resource_name),
                                   "field": "resources.source", "reason": "resource group has no source path",
                                   "target_kind": "file"})
                continue
            declared = definition["source"]
            source_path = (project_root / declared).resolve()
            if source_path == project_root_resolved or project_root_resolved in source_path.parents:
                logical_root = project_root_key
                relative_base = project_root_resolved
            elif source_path == server_root.resolve() or server_root.resolve() in source_path.parents:
                logical_root = "server"
                relative_base = server_root.resolve()
            else:
                unresolved.append({"source": project_entity, "reference": declared,
                                   "field": f"resources.{resource_name}.source",
                                   "reason": "project resource path escapes configured project and server roots",
                                   "target_kind": "file"})
                continue
            if not source_path.exists():
                unresolved.append({"source": project_entity, "reference": declared,
                                   "field": f"resources.{resource_name}.source",
                                   "reason": "declared project resource path does not exist",
                                   "target_kind": "file"})
                continue
            group_id = f"project-resource:{project_id}:{resource_name}"
            group_rel = source_path.relative_to(relative_base).as_posix()
            entities[group_id] = {"kind": "project_resource_group", "source": group_rel,
                                  "logical_root": logical_root, "declared_path": declared}
            _add_edge(edges, project_entity, group_id, "owns_project_resource_group",
                      evidence=f"studio-project.json resources.{resource_name}.source")
            members = [source_path] if source_path.is_file() else list(_iter_files_sorted(source_path))
            for path in members:
                relative = path.relative_to(relative_base).as_posix()
                member_id = register_file(path, logical_root, relative, "project_resource" if logical_root.startswith("project/") else "server_source_resource")
                if member_id:
                    _add_edge(edges, group_id, member_id, "contains_project_resource",
                              evidence=f"studio-project.json resources.{resource_name}.source includes this path")

        checksum_entries: dict[Path, str] = {}
        for artifact in document.get("artifacts", []):
            if not isinstance(artifact, dict) or not isinstance(artifact.get("kind"), str) or not isinstance(artifact.get("output"), str):
                unresolved.append({"source": project_entity, "reference": json.dumps(artifact, sort_keys=True),
                                   "field": "artifacts", "reason": "artifact must declare kind and output path",
                                   "target_kind": "generated_file"})
                continue
            artifact_kind = artifact["kind"]
            output_declared = artifact["output"]
            output_root = (project_root / output_declared).resolve()
            if not (output_root == project_root_resolved or project_root_resolved in output_root.parents):
                unresolved.append({"source": project_entity, "reference": output_declared,
                                   "field": f"artifacts.{artifact_kind}.output",
                                   "reason": "generated output path escapes its project root",
                                   "target_kind": "generated_file"})
                continue
            if not output_root.is_dir():
                unresolved.append({"source": project_entity, "reference": output_declared,
                                   "field": f"artifacts.{artifact_kind}.output",
                                   "reason": "manifest-declared generated output directory is absent",
                                   "target_kind": "generated_file"})
                continue
            generated_root = f"generated/{project_id}/{artifact_kind}"
            artifact_group = f"project-artifact:{project_id}:{artifact_kind}"
            entities[artifact_group] = {"kind": "project_artifact_group", "source": output_declared,
                                        "logical_root": project_root_key, "generated_root": generated_root,
                                        "build_info": artifact.get("build_info")}
            _add_edge(edges, project_entity, artifact_group, "declares_generated_artifact",
                      evidence="studio-project.json artifacts entry")
            declared_source = artifact.get("source")
            if isinstance(declared_source, str):
                source_path = (project_root / declared_source).resolve()
                if source_path.exists() and (source_path == project_root_resolved or project_root_resolved in source_path.parents):
                    members = [source_path] if source_path.is_file() else list(_iter_files_sorted(source_path))
                    for source_file in members:
                        source_rel = source_file.relative_to(project_root_resolved).as_posix()
                        source_id = f"file:{project_root_key}:{source_rel}"
                        if source_id in entities:
                            _add_edge(edges, artifact_group, source_id, "uses_declared_project_source",
                                      evidence=f"studio-project.json artifact {artifact_kind}.source")
                else:
                    unresolved.append({"source": artifact_group, "reference": declared_source,
                                       "field": "artifact.source", "reason": "artifact source path is absent or outside project root",
                                       "target_kind": "file"})
            info_name = artifact.get("build_info")
            if isinstance(info_name, str):
                build_info = (project_root / info_name).resolve()
                if build_info.is_file() and (build_info == project_root_resolved or project_root_resolved in build_info.parents):
                    for line in build_info.read_text(encoding="utf-8").splitlines():
                        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
                        if match:
                            checksum_path = (server_root / match.group(2)).resolve()
                            if checksum_path.is_file():
                                checksum_entries[checksum_path] = match.group(1).lower()
                else:
                    unresolved.append({"source": artifact_group, "reference": info_name,
                                       "field": "artifact.build_info", "reason": "build-info file is absent or outside project root",
                                       "target_kind": "file"})
            for path in _iter_files_sorted(output_root):
                relative = path.relative_to(output_root).as_posix()
                generated_id = register_file(path, generated_root, relative, "generated_artifact")
                if not generated_id:
                    continue
                digest = entities[generated_id]["sha256"]
                checksum_path = path.resolve()
                expected = checksum_entries.get(checksum_path)
                if expected is not None and expected == digest:
                    entities[generated_id]["build_info_status"] = "verified"
                    entities[generated_id]["build_info_source"] = (project_root / str(info_name)).relative_to(server_root).as_posix()
                else:
                    entities[generated_id]["build_info_status"] = "unresolved"
                    unresolved.append({"source": generated_id, "reference": str(checksum_path),
                                       "field": "artifact.build_info", "reason": "no matching checksum entry verifies this generated output",
                                       "target_kind": "checksum"})
                _add_edge(edges, artifact_group, generated_id, "produces_generated_artifact",
                          evidence="output file is inside the manifest-declared artifact directory")
                generated_files += 1
                if artifact_kind == "client":
                    target = installed_assets_by_path.get(relative.casefold())
                    if (target and entities[target].get("sha256") == digest
                            and entities[target].get("size") == entities[generated_id].get("size")):
                        _add_edge(edges, generated_id, target, "byte_identical_to_installed_client_asset",
                                  evidence="full SHA-256 and size match between generated artifact and installed client file")
                elif artifact_kind == "server":
                    target = server_files_by_path.get(relative.casefold())
                    if (target and entities[target].get("sha256") == digest
                            and entities[target].get("size") == entities[generated_id].get("size")):
                        _add_edge(edges, generated_id, target, "byte_identical_to_server_resource",
                                  evidence="full SHA-256 and size match between generated artifact and server resource")

        for dependency in document.get("dependencies", []):
            if not isinstance(dependency, dict) or not isinstance(dependency.get("project_id"), str):
                continue
            dependency_id = dependency["project_id"]
            if dependency_id in registered:
                _add_edge(edges, project_entity, f"project:{dependency_id}", "depends_on_project",
                          evidence="studio-project.json dependencies.project_id")
            elif dependency_id == "base-game":
                # "base-game" names the shared server/client substrate, not a
                # separately registered content project. Represent it as a
                # logical root dependency instead of leaving a false unresolved
                # project reference in Project Mang and similar manifests.
                for root in ("server", "client-source", "client-install"):
                    if root not in available_roots:
                        continue
                    root_id = f"resource-root:{root}"
                    label = {"server": "Base game server resources",
                             "client-source": "Base game client source resources",
                             "client-install": "Installed base game client resources"}[root]
                    entities.setdefault(root_id, {"kind": "resource_root", "source": "",
                                                   "logical_root": root, "name": label})
                    _add_edge(edges, project_entity, root_id, "depends_on_resource_root",
                              evidence=f"studio-project.json dependencies.project_id declares base-game; {root} is a supplied logical root")
            else:
                unresolved.append({"source": project_entity, "reference": dependency_id,
                                   "field": "dependencies.project_id",
                                   "reason": "declared dependency has no registered project manifest in content/projects",
                                   "target_kind": "project"})
        for claim in document.get("identity_claims", []):
            if not isinstance(claim, dict) or not isinstance(claim.get("namespace"), str) or "id" not in claim:
                continue
            namespace, identity = claim["namespace"], str(claim["id"])
            claim_id = f"project-identity:{project_id}:{namespace}:{identity}"
            entities[claim_id] = {"kind": "project_identity_claim", "source": manifest_rel,
                                  "logical_root": project_root_key, "namespace": namespace,
                                  "identity": identity}
            _add_edge(edges, project_entity, claim_id, "claims_native_resource_identity",
                      evidence="identity_claims entry in studio-project.json")
    return {"registered_projects": len(projects), "project_owned_files": owned_files,
            "generated_artifact_files": generated_files, "projects": projects}


def _add_map_dependencies(records: dict[str, list[dict[str, Any]]], entities: dict[str, dict[str, Any]],
                          edges: list[dict[str, str]], unresolved: list[dict[str, str]]) -> dict[str, int]:
    """Join map binaries to ZoneInfo and resolve portal target zone references."""
    zones = {str(row.get("ZoneID")): row for row in records.get("ZoneInfo", [])}
    smp_by_zone: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for row in records.get("ZoneInfo", []):
        zid = str(row.get("ZoneID"))
        for field, suffix in (("SmpFileName", ".smp"), ("SsiFileName", ".ssi")):
            value = str(row.get(field) or "").strip()
            if not value:
                continue
            filename = value if Path(value).suffix else value + suffix
            expected_kind = "map_surface" if suffix == ".smp" else "map_index"
            matches = [(entity_id, entity) for entity_id, entity in entities.items()
                       if entity.get("kind") == expected_kind and Path(entity.get("source", "")).name.casefold() == Path(filename).name.casefold()]
            if len(matches) == 1:
                file_id, file_entity = matches[0]
                model = file_entity.get("map_model", {})
                if suffix == ".smp":
                    smp_by_zone.setdefault(zid, []).append((file_id, model))
                    if model.get("decode_status") == "verified" and str(model.get("zone_id")) != zid:
                        unresolved.append({"source": file_id, "reference": zid, "field": "SmpFileName/embedded zone_id",
                                           "reason": f"ZoneInfo points to this filename but SMP header contains zone {model.get('zone_id')}"})
                if suffix == ".ssi" and model.get("decode_status") == "verified":
                    dimensions = smp_by_zone.get(zid, [])
                    if dimensions:
                        width, height = dimensions[0][1].get("width"), dimensions[0][1].get("height")
                        for index, region in enumerate(model.get("regions", [])):
                            if region["right"] >= width or region["bottom"] >= height:
                                unresolved.append({"source": file_id, "reference": str(index), "field": "SSI rectangle bounds",
                                                   "reason": f"region exceeds linked SMP dimensions {width}x{height}"})
            elif value:
                unresolved.append({"source": f"db:ZoneInfo:{zid}", "reference": filename, "field": field,
                                   "reason": "map filename did not resolve uniquely to a server map resource"})

    portal_count = 0
    for source_id, entity in entities.items():
        model = entity.get("map_model", {})
        if model.get("format") != "darkeden-server-smp" or model.get("decode_status") != "verified":
            continue
        for portal in model.get("portals", []):
            for target in portal.get("targets", []):
                portal_count += 1
                target_zone = str(target.get("zone_id"))
                if target_zone in zones:
                    _add_edge(edges, source_id, f"db:ZoneInfo:{target_zone}", "portal_targets_zone",
                              evidence=f"SMP portal type {portal.get('type')} at ({portal.get('x')},{portal.get('y')}) embeds ZoneID")
                    target_maps = smp_by_zone.get(target_zone, [])
                    if len(target_maps) == 1:
                        target_model = target_maps[0][1]
                        if target.get("x", 0) >= target_model.get("width", 0) or target.get("y", 0) >= target_model.get("height", 0):
                            unresolved.append({"source": source_id, "reference": f"{target_zone}:{target.get('x')},{target.get('y')}",
                                               "field": "SMP portal target coordinates", "reason": "target coordinate exceeds destination SMP dimensions"})
                else:
                    unresolved.append({"source": source_id, "reference": target_zone, "field": "SMP portal target ZoneID",
                                       "reason": "target zone is absent from ZoneInfo seed definitions"})

    client_map_count = 0
    for entity_id, entity in entities.items():
        model = entity.get("map_model", {})
        if model.get("format") != "darkeden-client-map" or model.get("decode_status") != "verified":
            continue
        client_map_count += 1
        zid = str(model.get("zone_id"))
        if zid in zones:
            _add_edge(edges, entity_id, f"db:ZoneInfo:{zid}", "map_id_matches_zone_definition", status="inferred",
                      evidence="client MAP header ZoneID matches ZoneInfo.ZoneID; installed association not declared in source")
        # The client map records numeric sprite IDs. Their packed sprite-table
        # mapping is not decoded here, so keep these IDs explicit and unresolved.
        model["sprite_reference_status"] = "unresolved"
        model["sprite_reference_note"] = "sprite IDs are preserved; packed image/resource tables are not decoded by the catalog"
    server_smp_files = {entity_id for entity_id, entity in entities.items() if entity.get("kind") == "map_surface"}
    server_ssi_files = {entity_id for entity_id, entity in entities.items() if entity.get("kind") == "map_index"}
    return {"server_smp_files": len(server_smp_files), "server_ssi_files": len(server_ssi_files),
            "zone_map_links": len(smp_by_zone), "portals": portal_count, "client_maps": client_map_count}


def _add_visual_dependencies(entities: dict[str, dict[str, Any]], edges: list[dict[str, str]],
                             unresolved: list[dict[str, str]]) -> dict[str, int]:
    """Join visual pack indexes and animation-frame sprite identifiers."""
    visual = {key: value for key, value in entities.items() if value.get("visual_model")}
    by_asset_folded = {key.casefold(): (key, value) for key, value in visual.items()}
    index_to_pack = {".spki": ".spk", ".ispki": ".ispk", ".aspki": ".aspk", ".sspki": ".sspk",
                     ".cfpki": ".cfpk", ".efpki": ".efpk", ".afpki": ".afpk"}
    indexes_verified = 0
    frame_links = 0
    for source_id, entity in visual.items():
        rel = Path(str(entity.get("source", "")))
        suffix = rel.suffix.casefold()
        namespace = source_id.split(":", 2)[:2]
        prefix = ":".join(namespace) + ":"
        model = entity["visual_model"]
        if suffix in index_to_pack:
            pack_rel = rel.with_suffix(index_to_pack[suffix]).as_posix()
            pack_id = prefix + pack_rel
            resolved = by_asset_folded.get(pack_id.casefold())
            pack = resolved[1] if resolved else None
            if resolved:
                pack_id = resolved[0]
            if not pack:
                unresolved.append({"source": source_id, "reference": pack_rel, "field": "visual_index_pair",
                                   "reason": "indexed visual pack is absent from the scanned resource roots"})
                continue
            pack_model = pack["visual_model"]
            index_offsets = model.get("offsets", [])
            record_offsets = pack_model.get("record_offsets", [])
            expected_count = pack_model.get("sprite_count", pack_model.get("creature_count",
                                  pack_model.get("effect_count", pack_model.get("animation_set_count", 0))))
            if model.get("decode_status") == "verified" and pack_model.get("decode_status") == "verified" \
                    and len(index_offsets) == expected_count and index_offsets == record_offsets:
                _add_edge(edges, source_id, pack_id, "indexes_visual_pack", evidence="sidecar offsets exactly match decoded record boundaries")
                indexes_verified += 1
            else:
                unresolved.append({"source": source_id, "reference": pack_id, "field": "visual_index_offsets",
                                   "reason": "index count or offsets do not match decoded pack records"})
        if suffix not in {".cfpk", ".efpk"}:
            continue
        sprite_suffixes = (".ispk",) if suffix == ".cfpk" else (".spk", ".aspk", ".sspk")
        candidate_ids = [prefix + rel.with_suffix(sprite_suffix).as_posix() for sprite_suffix in sprite_suffixes]
        candidates_resolved = [by_asset_folded[key.casefold()]
                               for key in candidate_ids if key.casefold() in by_asset_folded]
        candidates = [value for _, value in candidates_resolved]
        if len(candidates) == 1:
            sprite_entity = candidates[0]
            sprite_id = candidates_resolved[0][0]
            sprite_count = sprite_entity["visual_model"].get("sprite_count", 0)
            refs = model.get("sprite_ids", {})
            out_of_range = [int(value) for value in refs if int(value) >= sprite_count]
            if out_of_range:
                unresolved.append({"source": source_id, "reference": sprite_id, "field": "frame_sprite_ids",
                                   "reason": f"{len(out_of_range)} unique sprite ID(s) exceed paired pack count {sprite_count}"})
            else:
                _add_edge(edges, source_id, sprite_id, "framepack_uses_sprite_pack", status="inferred",
                          evidence="same relative basename and compatible frame sprite IDs; runtime pairing requires Tower asset validation")
                frame_links += 1
        elif len(candidates) > 1:
            unresolved.append({"source": source_id, "reference": ",".join(candidate_ids), "field": "framepack_sprite_pack",
                               "reason": "multiple same-basename sprite pack variants are present"})
    role_tokens = {"terrain": "terrain", "tile": "terrain", "object": "object", "item": "item",
                   "equip": "equipment", "creature": "creature", "monster": "creature",
                   "npc": "npc", "effect": "effect", "skill": "skill"}
    for entity in visual.values():
        source = str(entity.get("source", "")).casefold()
        roles = sorted({role for token, role in role_tokens.items() if token in source})
        if roles:
            entity["visual_model"]["asset_roles"] = roles
            entity["visual_model"]["asset_roles_status"] = "inferred"
            entity["visual_model"]["asset_roles_evidence"] = "path/name token only; not a confirmed gameplay binding"
    return {"parsed_assets": sum(value["visual_model"].get("decode_status") == "verified" for value in visual.values()),
            "lossless_codecs": sorted({value["visual_model"].get("format", "") for value in visual.values()
                                        if value["visual_model"].get("decode_status") == "verified"}),
            "index_pairs_verified": indexes_verified, "frame_sprite_pack_links_inferred": frame_links,
            "unresolved_visual_assets": sum(value["visual_model"].get("decode_status") != "verified" for value in visual.values())}


def _load_authored_sql_rows(source_dir: Path, tables: set[str] | None = None) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    try:
        validate_sources(source_dir, SQL_CONTENT_SCHEMA, tables=tables)
        docs = [(path, json.loads(path.read_text(encoding="utf-8")))
                for path in sorted(source_dir.glob("*.json"))
                if tables is None or path.stem in tables]
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise ContentError(f"cannot validate authored SQL sources in {source_dir}: {exc}") from exc
    records: dict[str, list[dict[str, Any]]] = {}
    digest = hashlib.sha256()
    for path, doc in docs:
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
        table = doc["table"]
        rows = []
        for source_row in doc["rows"]:
            row = {}
            for name in doc["columns"]:
                value = source_row[name]
                if isinstance(value, dict) and set(value) == {"$decimal"}:
                    value = value["$decimal"]
                elif isinstance(value, int) and not isinstance(value, bool):
                    value = str(value)
                row[name] = value
            rows.append(row)
        records[table] = rows
    return records, {"path": source_dir.as_posix(), "sha256": digest.hexdigest(), "tables": len(records)}


def load_authored_sql_records(source_dir: Path, tables: set[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Load validated readable SQL rows, optionally for selected tables only."""
    records, _metadata = _load_authored_sql_rows(Path(source_dir), tables=tables)
    return records


def _load_map_model_cache(checkpoint: Path | None) -> dict[str, dict[str, Any]]:
    if checkpoint is None or not Path(checkpoint).is_file():
        return {}
    result = {}
    try:
        with Path(checkpoint).open("r", encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if (row.get("cache_version") == MAP_MODEL_CACHE_VERSION and
                        isinstance(row.get("resource"), str) and isinstance(row.get("sha256"), str)):
                    result[row["resource"]] = {"sha256": row["sha256"], "model": row.get("model")}
    except (OSError, ValueError):
        return {}
    return result


def _write_map_model_cache(checkpoint: Path | None, entities: dict[str, dict[str, Any]]) -> int:
    if checkpoint is None:
        return 0
    rows = [(resource, entity.get("sha256"), entity["map_model"])
            for resource, entity in entities.items()
            if entity.get("map_model") is not None and entity.get("sha256")]
    checkpoint = Path(checkpoint)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    partial = checkpoint.with_name(checkpoint.name + ".partial")
    with partial.open("w", encoding="utf-8", newline="\n") as stream:
        for resource, digest, model in sorted(rows):
            stream.write(json.dumps({"cache_version": MAP_MODEL_CACHE_VERSION,
                                     "resource": resource, "sha256": digest, "model": model},
                                    ensure_ascii=False, separators=(",", ":")) + "\n")
    partial.replace(checkpoint)
    return len(rows)


def build_resource_catalog(server_root: Path, client_root: Path | list[Path] | None = None,
                           sql_source_dir: Path | None = None,
                           inspect_client_visuals: bool = True,
                           inventory_checkpoint: Path | None = None,
                           inventory_batch_size: int = 128,
                           progress_callback: Callable[[dict[str, Any]], None] | None = None,
                           map_model_checkpoint: Path | None = None,
                           localization_root: Path | None = None) -> dict[str, Any]:
    sql_path = server_root / "initdb" / "DARKEDEN.sql"
    sql_bytes = sql_path.read_bytes()
    # The checked-in seed dump is UTF-8 text. Its legacy Korean fields are
    # represented as Latin-1 code points for the original CP949 bytes, but
    # decoding the entire UTF-8 file as Latin-1 added a second mojibake layer
    # and broke exact joins such as Triggers.NPC -> NPC.Name.
    try:
        sql = sql_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        sql = sql_bytes.decode("latin1")
    entities: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []
    unresolved: list[dict[str, str]] = []
    map_model_cache = _load_map_model_cache(map_model_checkpoint)
    authored_records, sql_sources = _load_authored_sql_rows(sql_source_dir) if sql_source_dir else ({}, None)
    records, item_tables = _add_db_entities(server_root, sql, entities, edges, unresolved, authored_records)
    localization_summary = _add_english_localization(
        Path(localization_root) if localization_root is not None else server_root / "localization",
        records, entities, edges, unresolved)
    item_catalog = make_catalog_from_records(records, f"{sql_path.name}; sha256={hashlib.sha256(sql_bytes).hexdigest()}" +
                                             (f"; authored_sources_sha256={sql_sources['sha256']}" if sql_sources else ""))
    client_roots = [] if client_root is None else [client_root] if isinstance(client_root, Path) else list(client_root)
    client_inventory = None
    client_inventory_summary = None
    if inventory_checkpoint is not None:
        client_inventory, client_inventory_summary = inventory_client_resources(
            client_roots, inventory_checkpoint, inventory_batch_size, progress_callback)
    elif progress_callback:
        progress_callback({"phase": "catalog", "message": "Scanning server and project resources"})
    files = _add_files(server_root, client_roots, item_tables, item_catalog, entities, edges, unresolved,
                       inspect_client_visuals=inspect_client_visuals,
                       client_inventory=client_inventory, map_model_cache=map_model_cache)
    available_roots = {"server"}
    for root in client_roots:
        layout = _client_layout(root)
        if layout["layout"] == "source_checkout":
            available_roots.add("client-source")
        elif layout["layout"] == "installed_client":
            available_roots.add("client-install")
    project_counts = _add_project_resources(server_root, entities, edges, unresolved, available_roots)
    map_counts = _add_map_dependencies(records, entities, edges, unresolved)
    visual_counts = _add_visual_dependencies(entities, edges, unresolved)
    _add_monster_treasure_dependencies(server_root, records, edges, unresolved)
    client_source_root = next((layout["root"] for layout in (_client_layout(root) for root in client_roots)
                               if layout["layout"] == "source_checkout"), None)
    quest_catalog = _add_xml_quest_dependencies(server_root, records, item_tables, entities, edges, unresolved, client_source_root)
    _add_lua_dependencies(server_root, records, edges, unresolved)
    effect_header_sha256 = _add_effect_definitions(server_root, records, entities, edges, unresolved)
    map_model_entries = _write_map_model_cache(map_model_checkpoint, entities)

    # An explicitly unresolved portal join documents the current schema gap.
    for trigger in records.get("ZoneTriggers", []):
        actions = str(trigger.get("Actions") or "")
        if re.search(r"\b(Warp|Portal|Teleport)\w*", actions, re.I):
            unresolved.append({"source": f"db:ZoneTriggers:{trigger.get('TriggerID')}", "reference": actions[:180], "field": "Actions", "reason": "trigger action grammar is only partially understood; no dependency edge asserted"})

    sources = {
        "server_sql": {"path": "initdb/DARKEDEN.sql", "sha256": hashlib.sha256(sql_bytes).hexdigest()},
        "treasure_codec": "content_tools.treasure.decode_binary / source JSON",
        "server_data": "data/",
        "effect_enum": {"path": "src/server/gameserver/Effect.h", "sha256": effect_header_sha256},
        "quest_runtime": ["src/server/gameserver/GQuestInfo.cpp", "src/server/gameserver/GQuestElement.cpp",
                          "src/server/gameserver/GQuestExecuteElement.cpp"],
    }
    if sql_sources:
        sources["authored_sql_sources"] = sql_sources
    if localization_summary:
        sources["localization"] = localization_summary
    if client_roots:
        client_sources = []
        for index, layout in enumerate((_client_layout(root) for root in client_roots), 1):
            commit, dirty = _git_state(layout["root"])
            client_source = {"path": f"client_root_{index}", "layout": layout["layout"],
                             "commit": commit, "working_tree_dirty": dirty}
            client_source["visual_inspection"] = ("verified" if inspect_client_visuals else
                                                   "deferred; accessed assets validated on demand by their codecs")
            if layout["header"] is not None:
                client_source["filepath_header_sha256"] = _sha256(layout["header"])
            client_sources.append(client_source)
        sources["client_resources"] = client_sources
    if client_inventory_summary:
        sources["client_inventory"] = client_inventory_summary
    if map_model_checkpoint is not None:
        sources["map_model_checkpoint"] = {"path": Path(map_model_checkpoint).name,
                                           "entities": map_model_entries}
    sources["project_registration"] = {"format": "studio-project.json manifests",
                                        "projects": project_counts["projects"]}
    compact_edges: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for edge in edges:
        key = (edge["from"], edge["to"], edge["relation"], edge["status"], edge.get("condition", ""))
        if key not in compact_edges:
            compact_edges[key] = dict(edge)
            compact_edges[key]["occurrences"] = 1
        else:
            compact_edges[key]["occurrences"] += 1
    edges = sorted(compact_edges.values(), key=lambda e: (e["from"], e["relation"], e["to"]))
    counts_by_kind: dict[str, int] = {}
    for node in entities.values():
        kind = node["kind"]
        counts_by_kind[kind] = counts_by_kind.get(kind, 0) + 1
    database_category_counts: dict[str, int] = {}
    for node in entities.values():
        if node.get("kind") != "database_table":
            continue
        for category in node.get("categories", []):
            name = category["name"]
            database_category_counts[name] = database_category_counts.get(name, 0) + 1
    return {
        "$schema": "../schema/resource-catalog.schema.json",
        "format": CATALOG_FORMAT, "version": CATALOG_VERSION,
        "generated_from": sources,
        "summary": {"entities": len(entities), "entities_by_kind": dict(sorted(counts_by_kind.items())),
                    "database_tables": counts_by_kind.get("database_table", 0),
                    "database_seed_rows": sum(node.get("seed_row_count", 0) for node in entities.values()
                                               if node.get("kind") == "database_table"),
                    "database_seed_records": sum(1 for node in entities.values() if "table_entity" in node),
                    "database_tables_by_category": dict(sorted(database_category_counts.items())),
                    "quest_sources": quest_catalog["counts"]["source_documents"],
                    "xml_quest_models": quest_catalog["counts"]["xml_quests"],
                    "active_xml_quests": quest_catalog["counts"]["active_xml_quests"],
                    "dormant_or_legacy_xml_quests": quest_catalog["counts"]["dormant_or_legacy_xml_quests"],
                    "database_quest_models": quest_catalog["counts"]["database_quests"],
                    "verified_dependencies": sum(e["status"] == "verified" for e in edges),
                    "inferred_dependencies": sum(e["status"] == "inferred" for e in edges),
                    "unresolved_references": len(unresolved), "maps": map_counts,
                    "visual_resources": visual_counts, "projects": project_counts, **files},
        "tooling": RESOURCE_TOOLING,
        "entities": entities, "dependencies": edges, "unresolved_references": unresolved,
        "quest_catalog": quest_catalog,
    }


def _git_state(root: Path) -> tuple[str | None, bool | None]:
    import subprocess
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                                capture_output=True, text=True).stdout.strip()
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], check=True,
                                capture_output=True, text=True).stdout
        return commit, bool(status.strip())
    except (OSError, subprocess.CalledProcessError):
        return None, None


def write_resource_catalog(server_root: Path, output: Path, client_root: Path | list[Path] | None = None,
                           sql_source_dir: Path | None = None,
                           inspect_client_visuals: bool = True,
                           inventory_checkpoint: Path | None = None,
                           inventory_batch_size: int = 128,
                           progress_callback: Callable[[dict[str, Any]], None] | None = None,
                           map_model_checkpoint: Path | None = None,
                           localization_root: Path | None = None) -> dict[str, Any]:
    catalog = build_resource_catalog(server_root, client_root, sql_source_dir,
                                     inspect_client_visuals=inspect_client_visuals,
                                     inventory_checkpoint=inventory_checkpoint,
                                     inventory_batch_size=inventory_batch_size,
                                     progress_callback=progress_callback,
                                     map_model_checkpoint=map_model_checkpoint,
                                     localization_root=localization_root)
    if inventory_checkpoint is not None:
        validate_resource_catalog(catalog)
        relation_path = inventory_checkpoint.with_name(
            inventory_checkpoint.stem + ".relationships.jsonl")
        relation_summary = _write_relationship_checkpoint(
            relation_path, catalog, inventory_batch_size)
        catalog["generated_from"]["client_inventory"]["relationship_checkpoint"] = relation_summary
    output.parent.mkdir(parents=True, exist_ok=True)
    # The generated graph can contain tens of thousands of relationships. Keep
    # the checked-in artifact deterministic and small enough for GitHub's blob
    # API while leaving the schema and generator source fully readable.
    payload = (json.dumps(catalog, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if output.name.endswith(".json.gz"):
        # A deterministic compressed snapshot keeps the complete seed catalog
        # practical to store and push; --output path.json remains available to
        # editors that want an uncompressed working copy.
        with output.open("wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as compressed:
                compressed.write(payload)
    else:
        output.write_bytes(payload)
    return catalog


def _write_relationship_checkpoint(path: Path, catalog: dict[str, Any], batch_size: int) -> dict[str, Any]:
    """Persist the fully reconciled edge set in bounded, durable JSONL batches."""
    tmp = path.with_name(path.name + ".partial")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    entities = catalog.get("entities", {})
    identity_digest = hashlib.sha256()
    for resource_id in sorted(entities):
        identity_digest.update(resource_id.encode("utf-8"))
        identity_digest.update(b"\n")
    dependencies = catalog.get("dependencies", [])
    unresolved = catalog.get("unresolved_references", [])
    batches = 0
    with tmp.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps({"record_type": "header", "format": "darkeden-resource-reconciliation",
                                 "version": 1, "entity_count": len(entities),
                                 "entity_identity_sha256": identity_digest.hexdigest(),
                                 "dependency_count": len(dependencies),
                                 "unresolved_reference_count": len(unresolved),
                                 "note": "Dependency endpoints refer to the final unified catalog; this journal is a checkpoint, not a second catalog."},
                                sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
        for phase, records in (("dependencies", dependencies), ("unresolved_references", unresolved)):
            for start in range(0, len(records), batch_size):
                group = records[start:start + batch_size]
                batches += 1
                stream.write(json.dumps({"record_type": "batch", "phase": phase,
                                         "sequence": batches, "count": len(group),
                                         "records": group}, sort_keys=True,
                                        ensure_ascii=False, separators=(",", ":")) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    tmp.replace(path)
    return {"file": path.name, "sha256": _sha256(path), "batches": batches,
            "dependency_records": len(dependencies), "unresolved_records": len(unresolved),
            "entity_identity_sha256": identity_digest.hexdigest()}


def load_resource_catalog(path: Path) -> dict[str, Any]:
    payload = gzip.decompress(path.read_bytes()) if path.name.endswith(".json.gz") else path.read_bytes()
    return json.loads(payload.decode("utf-8"))


def validate_resource_catalog(catalog: dict[str, Any]) -> None:
    if (catalog.get("$schema") != "../schema/resource-catalog.schema.json"
            or catalog.get("format") != CATALOG_FORMAT or catalog.get("version") != CATALOG_VERSION):
        raise ContentError("unsupported resource catalog format/version")
    entities = catalog.get("entities")
    dependencies = catalog.get("dependencies")
    unresolved = catalog.get("unresolved_references")
    if not isinstance(entities, dict) or not isinstance(dependencies, list) or not isinstance(unresolved, list):
        raise ContentError("resource catalog entities/dependencies/unresolved_references have invalid shapes")
    tooling = catalog.get("tooling", [])
    if not isinstance(tooling, list):
        raise ContentError("resource catalog tooling index must be a list")
    tooling_ids = [entry.get("id") for entry in tooling if isinstance(entry, dict)]
    if len(tooling_ids) != len(tooling) or any(not isinstance(value, str) or not value for value in tooling_ids):
        raise ContentError("resource catalog tooling entries require a non-empty id")
    if len(set(tooling_ids)) != len(tooling_ids):
        raise ContentError("resource catalog tooling ids must be unique")
    for entry in tooling:
        if not isinstance(entry.get("applies_to"), dict) or not isinstance(entry.get("status"), str):
            raise ContentError(f"resource tooling entry {entry['id']} lacks applicability or status")
        if not isinstance(entry.get("documentation"), list):
            raise ContentError(f"resource tooling entry {entry['id']} lacks documentation references")
    for edge in dependencies:
        if edge.get("status") not in {"verified", "inferred"}:
            raise ContentError(f"invalid dependency status: {edge.get('status')}")
        if edge.get("from") not in entities:
            raise ContentError(f"dependency source entity missing: {edge.get('from')}")
        if edge.get("to") not in entities:
            raise ContentError(f"dependency target entity missing: {edge.get('to')}")
    quest_catalog = catalog.get("quest_catalog")
    if not isinstance(quest_catalog, dict) or quest_catalog.get("format") != "darkeden-quest-catalog" or quest_catalog.get("version") != 1:
        raise ContentError("quest catalog format/version is missing or unsupported")
    for field in ("source_documents", "xml_quest_models", "database_quest_models", "active_server_sources",
                  "registered_server_elements", "dialogue_transport", "counts"):
        if field not in quest_catalog:
            raise ContentError(f"quest catalog is missing {field}")
    for source_id in quest_catalog["source_documents"]:
        if source_id not in entities or entities[source_id].get("kind") != "quest_source":
            raise ContentError(f"quest source entity missing: {source_id}")
    for model_id in quest_catalog["xml_quest_models"]:
        entity = entities.get(model_id)
        model = entity.get("quest_model") if entity else None
        if entity is None or entity.get("kind") != "quest_definition" or not isinstance(model, dict):
            raise ContentError(f"normalized quest model is missing: {model_id}")
        for field in ("eligibility", "prerequisites", "starting_npcs", "ending_npcs", "objectives",
                      "completion_conditions", "failure_conditions", "rewards", "event_actions", "dialogue", "raw_xml"):
            if field not in model:
                raise ContentError(f"quest model {model_id} is missing {field}")
        for prerequisite in model["prerequisites"]:
            if prerequisite.get("status") == "verified" and prerequisite.get("entity_id") not in entities:
                raise ContentError(f"verified prerequisite target is missing for {model_id}")
            if prerequisite.get("status") not in {"verified", "unresolved"}:
                raise ContentError(f"invalid prerequisite status for {model_id}")
    for model_id in quest_catalog["database_quest_models"]:
        entity = entities.get(model_id)
        if not entity or entity.get("quest_model", {}).get("format") != "database_mission_quest":
            raise ContentError(f"database quest model is missing: {model_id}")
