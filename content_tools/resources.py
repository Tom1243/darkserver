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
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .catalog import TREASURE_ITEM_TABLES, _rows, _table_columns, make_catalog
from .treasure import ContentError, decode_binary, encode_binary, load_json


CATALOG_FORMAT = "darkeden-resource-catalog"
CATALOG_VERSION = 1
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
              status: str = "verified", evidence: str | None = None) -> None:
    edge: dict[str, str] = {"from": source, "to": target, "relation": relation, "status": status}
    if evidence:
        edge["evidence"] = evidence
    edges.append(edge)


def _add_db_entities(server_root: Path, sql: str, entities: dict[str, dict[str, Any]],
                     edges: list[dict[str, str]], unresolved: list[dict[str, str]]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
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
    item_tables = _item_tables_from_records(records_by_table)
    for class_id, table in item_tables.items():
        id_columns[table] = ("ItemType",)

    for table in _resource_tables(sql):
        columns, rows = _table_records(sql, table)
        primary_key = _primary_key_columns(sql, table)
        keys = primary_key or id_columns.get(table) or ()
        table_id = _table_entity_id(table)
        entities[table_id] = {
            "kind": "database_table", "source": "server:initdb/DARKEDEN.sql",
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
                "kind": _category(table, item_tables, columns), "source": "server:initdb/DARKEDEN.sql",
                "table": table, "table_entity": table_id, "key": key, "data": row,
            }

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
            for npc in matches:
                _add_edge(edges, f"db:{table}:{row.get('QuestID')}", f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}", "quest_assigned_at_npc", evidence="NPC name exact match")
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


def _add_xml_quest_dependencies(server_root: Path, records: dict[str, list[dict[str, Any]]], item_tables: dict[str, str],
                                entities: dict[str, dict[str, Any]], edges: list[dict[str, str]],
                                unresolved: list[dict[str, str]]) -> None:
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
    quest_nodes: list[tuple[str, ET.Element]] = []
    quest_targets: dict[str, list[str]] = {}
    for path in sorted(data_dir.glob("*.xml")):
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            continue  # Parsing errors have already been recorded by the inventory pass.
        for quest in root.findall(".//Quest[@id]"):
            qid = quest.attrib["id"]
            entity_id = f"xml-quest:{path.name}:{qid}"
            title = next((n.text for n in quest.findall("Title") if n.text), "")
            actions = [{"tag": child.tag, "attributes": dict(child.attrib), "text": (child.text or "").strip()}
                       for child in quest.iter() if child is not quest and (child.attrib or (child.text or "").strip())]
            entities[entity_id] = {"kind": "quest_definition", "source": f"data/{path.name}",
                                   "id": qid, "title": title, "attributes": dict(quest.attrib), "actions": actions}
            quest_nodes.append((entity_id, quest))
            quest_targets.setdefault(qid, []).append(entity_id)

    for source_id, quest in quest_nodes:
        for node in quest.iter():
            if node.tag == "CompleteQuest" and node.attrib.get("id"):
                target_id = node.attrib["id"]
                matches = quest_targets.get(target_id, [])
                if len(matches) == 1:
                    _add_edge(edges, source_id, matches[0], "requires_quest", evidence="CompleteQuest/@id")
                else:
                    unresolved.append({"source": source_id, "reference": target_id, "field": "CompleteQuest/@id", "reason": "quest ID is missing or duplicated across XML sources"})
            if node.tag == "SayNPC" and node.attrib.get("target"):
                target_id = node.attrib["target"]
                matches = npcs.get(target_id, [])
                for npc in matches:
                    _add_edge(edges, source_id, f"db:NPC:{npc.get('NPCID')}:{npc.get('ZoneID')}:{npc.get('Name')}", "talks_to_npc", evidence="SayNPC/@target")
                if not matches:
                    unresolved.append({"source": source_id, "reference": target_id, "field": "SayNPC/@target", "reason": "target does not resolve to NPC.NPCID"})
            if node.tag in {"Warp", "SetDynamicZone", "EnterDynamicZone", "ClearDynamicZone"} and node.attrib.get("zoneid"):
                target_id = node.attrib["zoneid"]
                if target_id in zones:
                    _add_edge(edges, source_id, f"db:ZoneInfo:{target_id}", "uses_zone", evidence=f"{node.tag}/@zoneid")
                else:
                    unresolved.append({"source": source_id, "reference": target_id, "field": f"{node.tag}/@zoneid", "reason": "zone is dynamic or absent from static ZoneInfo"})
            if node.tag in {"GiveQuestItem", "LoseQuestItem"} and node.attrib.get("id"):
                item_id = node.attrib["id"]
                target = f"db:GQuestItemInfo:{item_id}"
                # The schema key for GQuestItemInfo is ItemType.
                item_ids = {str(r.get("ItemType")) for r in records.get("GQuestItemInfo", [])}
                if item_id in item_ids:
                    _add_edge(edges, source_id, target, "rewards_quest_item" if node.tag == "GiveQuestItem" else "consumes_quest_item", evidence=f"{node.tag}/@id")
                else:
                    unresolved.append({"source": source_id, "reference": item_id, "field": f"{node.tag}/@id", "reason": "quest item target missing from GQuestItemInfo"})
            if node.tag == "GiveItem":
                class_name, type_id = node.attrib.get("class", ""), node.attrib.get("type", "")
                class_id = item_class_by_name.get(class_name)
                if class_id in item_tables and type_id in item_types.get(class_id, set()):
                    target_table = item_tables[class_id]
                    _add_edge(edges, source_id, f"db:{target_table}:{type_id}", "rewards_item", evidence="GiveItem/@class and @type")
                elif class_name == "GQUEST_ITEM" and type_id in {str(r.get("ItemType")) for r in records.get("GQuestItemInfo", [])}:
                    _add_edge(edges, source_id, f"db:GQuestItemInfo:{type_id}", "rewards_quest_item", evidence="GiveItem/@class and @type")
                else:
                    unresolved.append({"source": source_id, "reference": f"{class_name}:{type_id}", "field": "GiveItem/@class,type", "reason": "reward item class/type did not resolve"})
                option_name = node.attrib.get("option", "")
                if option_name:
                    matches = option_by_nickname.get(option_name, [])
                    if len(matches) == 1:
                        _add_edge(edges, source_id, f"db:OptionInfo:{matches[0]}", "rewards_with_option", evidence="GiveItem/@option matches OptionInfo.Nickname")
                    else:
                        unresolved.append({"source": source_id, "reference": option_name, "field": "GiveItem/@option", "reason": "option nickname missing or ambiguous"})


def _add_lua_dependencies(server_root: Path, records: dict[str, list[dict[str, Any]]],
                          edges: list[dict[str, str]], unresolved: list[dict[str, str]]) -> None:
    class_ids = {str(row.get("ItemClass")) for row in records.get("ItemClass", [])}
    option_ids = {str(row.get("OptionType")) for row in records.get("OptionInfo", [])}
    for path in sorted((server_root / "data" / "lua").rglob("*.lua")):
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
                _add_edge(edges, source, target, "uses_treasure_table", evidence=f"MonsterInfo MonsterClass/HasTreasure runtime filename rule; {race}")
            else:
                unresolved.append({"source": source, "reference": filename, "field": "MonsterClass/HasTreasure", "reason": "runtime-required treasure file missing"})


def _add_files(server_root: Path, client_root: Path | None, item_tables: dict[str, str], item_catalog: dict[str, Any],
               entities: dict[str, dict[str, Any]],
               edges: list[dict[str, str]], unresolved: list[dict[str, str]]) -> dict[str, Any]:
    server_data = server_root / "data"
    file_counts: dict[str, int] = {}
    data_files = sorted(p for p in server_data.rglob("*") if p.is_file() and not p.name.startswith("."))
    data_by_name = {p.name.casefold(): p for p in data_files}
    for path in data_files:
        rel = path.relative_to(server_root).as_posix()
        suffix = path.suffix.lower()
        kind = {".bin": "treasure", ".smp": "map_surface", ".ssi": "map_index", ".lua": "lua_script", ".luc": "lua_bytecode", ".xml": "xml_resource"}.get(suffix, "server_resource")
        entity_id = f"file:server:{rel}"
        entities[entity_id] = {"kind": kind, "source": rel, "sha256": _sha256(path), "size": path.stat().st_size}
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

    client_summary: dict[str, Any] = {"provided": client_root is not None, "assets": 0, "declared_resources": 0, "tools": []}
    if client_root is None:
        return {"server_file_counts": file_counts, "client": client_summary}
    header = client_root / "VS_UI" / "src" / "header" / "VS_UI_filepath.h"
    if header.is_file():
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
            if not macro.startswith(("SPK_", "ISPK_", "CFPK_", "RPK_", "FILE_INFO_", "TXT_")):
                continue
            literals = re.findall(r'"([^\"]+\.(?:spk|ispk|cfpk|rpk|inf|txt))"', expression, re.I)
            refs = []
            for literal in literals:
                refs.append(literal.replace("\\", "/"))
            entity_id = f"client-macro:{macro}"
            entities[entity_id] = {"kind": "client_asset_declaration", "source": "client:VS_UI/src/header/VS_UI_filepath.h", "line": line_no, "expression": expression.strip(), "paths": refs}
            client_summary["declared_resources"] += 1
            if refs:
                for literal in refs:
                    possible = [client_root / "DarkEden" / literal, client_root / "English" / literal]
                    existing = next((p for p in possible if p.is_file()), None)
                    if existing:
                        rel = existing.relative_to(client_root).as_posix()
                        target = f"file:client:{rel}"
                        entities[target] = {"kind": "client_asset", "source": rel, "sha256": _sha256(existing), "size": existing.stat().st_size}
                        client_summary["assets"] += 1
                        _add_edge(edges, entity_id, target, "declares_asset_path")
                    else:
                        unresolved.append({"source": entity_id, "reference": literal, "field": "macro_path", "reason": "declared by client source but asset is not in checkout"})
            else:
                unresolved.append({"source": entity_id, "reference": expression.strip(), "field": "macro_expression", "reason": "macro concatenation or symbolic path was not expanded"})
    for rel in ("tools/viewers/item_viewer", "tools/viewers/creature_viewer", "tools/viewers/effect_viewer", "tools/viewers/map_viewer", "tools/viewers/sprite_viewer", "tools/viewers/zone_parser", "tools/resource_management"):
        if (client_root / rel).is_dir():
            client_summary["tools"].append(rel)
    for path in sorted((client_root / "English" / "Data").rglob("*")) if (client_root / "English" / "Data").is_dir() else []:
        if path.is_file():
            rel = path.relative_to(client_root).as_posix()
            target = f"file:client:{rel}"
            if target not in entities:
                entities[target] = {"kind": "client_asset", "source": rel, "sha256": _sha256(path), "size": path.stat().st_size}
                client_summary["assets"] += 1
    return {"server_file_counts": file_counts, "client": client_summary}


def build_resource_catalog(server_root: Path, client_root: Path | None = None) -> dict[str, Any]:
    sql_path = server_root / "initdb" / "DARKEDEN.sql"
    sql_bytes = sql_path.read_bytes()
    sql = sql_bytes.decode("latin1")
    item_catalog = make_catalog(sql_path)
    entities: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []
    unresolved: list[dict[str, str]] = []
    records, item_tables = _add_db_entities(server_root, sql, entities, edges, unresolved)
    files = _add_files(server_root, client_root, item_tables, item_catalog, entities, edges, unresolved)
    _add_monster_treasure_dependencies(server_root, records, edges, unresolved)
    _add_xml_quest_dependencies(server_root, records, item_tables, entities, edges, unresolved)
    _add_lua_dependencies(server_root, records, edges, unresolved)
    effect_header_sha256 = _add_effect_definitions(server_root, records, entities, edges, unresolved)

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
    }
    if client_root:
        header = client_root / "VS_UI" / "src" / "header" / "VS_UI_filepath.h"
        commit, dirty = _git_state(client_root)
        client_source = {"path": "client checkout", "commit": commit, "working_tree_dirty": dirty}
        if header.is_file():
            client_source["filepath_header_sha256"] = _sha256(header)
        sources["client_source"] = client_source
    compact_edges: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for edge in edges:
        key = (edge["from"], edge["to"], edge["relation"], edge["status"])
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
                    "verified_dependencies": sum(e["status"] == "verified" for e in edges),
                    "inferred_dependencies": sum(e["status"] == "inferred" for e in edges),
                    "unresolved_references": len(unresolved), **files},
        "entities": entities, "dependencies": edges, "unresolved_references": unresolved,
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


def write_resource_catalog(server_root: Path, output: Path, client_root: Path | None = None) -> dict[str, Any]:
    catalog = build_resource_catalog(server_root, client_root)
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
    for edge in dependencies:
        if edge.get("status") not in {"verified", "inferred"}:
            raise ContentError(f"invalid dependency status: {edge.get('status')}")
        if edge.get("from") not in entities:
            raise ContentError(f"dependency source entity missing: {edge.get('from')}")
        if edge.get("to") not in entities:
            raise ContentError(f"dependency target entity missing: {edge.get('to')}")
