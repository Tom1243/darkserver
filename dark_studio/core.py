"""Shared, UI-independent Dark Eden Studio workspace and resource services."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from content_tools.project_update import creature_templates
from content_tools.story_links import catalog_reply_index, script_branches
from content_tools.maps import (compile_map_sources, load_map_resource,
                                verify_client_server_collision_pair)
from content_tools.resources import _item_tables_from_records, load_authored_sql_records, load_resource_catalog
from content_tools.sql_content import parse_literal_insert_rows
from content_tools.client_dependencies import (resolve_creature_visual_dependencies, authored_map_visual_graph)
from content_tools.client_npc import npc_info_entries
from content_tools.visual import decode_creature_frame_pack, decode_offset_index
from content_tools.text_encoding import decode_legacy_text


def _display_text_is_mojibake(value: str) -> bool:
    """Conservatively avoid presenting obvious UTF-8/CP949 mojibake as a name."""
    return (any(0x80 <= ord(char) <= 0x9F for char in value) or
            any(marker in value for marker in ("Ã", "Â", "�")))

PROJECT_FORMAT = "darkeden-content-project"
PROJECT_VERSION = 1
PROJECT_RESOURCES_FORMAT = "darkeden-studio-project-resources"
PROJECT_RESOURCES_VERSION = 1


@lru_cache(maxsize=16)
def _cached_map_sql_records(source_dir: str, signature: tuple[tuple[str, int, int], ...]):
    """Cache only the validated SQL tables needed to draw server map overlays."""
    del signature  # Included in the cache key so edits invalidate this snapshot.
    return load_authored_sql_records(Path(source_dir), tables={"ZoneInfo", "MonsterInfo", "NPC"})


def _map_sql_signature(source_dir: Path) -> tuple[tuple[str, int, int], ...]:
    return tuple((path.name, path.stat().st_size, path.stat().st_mtime_ns)
                 for path in sorted(source_dir.glob("*.json"))
                 if path.stem in {"ZoneInfo", "MonsterInfo", "NPC"})


def load_project(path: Path) -> dict[str, Any]:
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    required = ("project_id", "name", "version", "dependencies", "resources", "artifacts", "overrides")
    missing = [key for key in required if key not in data]
    if data.get("format") != PROJECT_FORMAT or data.get("version") != PROJECT_VERSION or missing:
        raise ValueError(f"invalid Studio project manifest {path}: format/version or fields {missing}")
    if not data["project_id"] or not data["resources"]:
        raise ValueError(f"project_id and resources must be non-empty in {path}")
    root = path.parent
    resolved = {}
    for kind, item in data["resources"].items():
        if "source" not in item:
            raise ValueError(f"resource group {kind} is missing source")
        candidate = (root / item["source"]).resolve()
        if not candidate.is_relative_to(root):
            raise ValueError(f"project source escapes its project: {candidate}")
        if not candidate.exists():
            raise ValueError(f"project source does not exist: {candidate}")
        resolved[kind] = candidate
    return {**data, "manifest_path": path, "project_root": root, "resolved_resources": resolved}


def discover_projects(root: Path) -> list[dict[str, Any]]:
    manifests = sorted(Path(root).rglob("studio-project.json")) if Path(root).exists() else []
    return [load_project(path) for path in manifests]


def project_resource_roots(projects: list[dict[str, Any]]) -> dict[str, Path]:
    """Build configurable logical roots from the already-loaded manifests."""
    roots: dict[str, Path] = {}
    for project in projects:
        project_id = str(project["project_id"])
        project_root = Path(project["project_root"]).resolve()
        roots[f"project/{project_id}"] = project_root
        for artifact in project.get("artifacts", []):
            if not isinstance(artifact, dict) or not isinstance(artifact.get("kind"), str) or not isinstance(artifact.get("output"), str):
                continue
            output = (project_root / artifact["output"]).resolve()
            if output == project_root or project_root in output.parents:
                roots[f"generated/{project_id}/{artifact['kind']}"] = output
    return roots


def load_project_authored_resources(projects: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Load editable project resources without inserting them into the generated catalog."""
    result: list[tuple[str, dict[str, Any]]] = []
    for project in projects:
        source = project.get("resolved_resources", {}).get("studio_resources")
        if not source or not Path(source).is_file():
            continue
        document = json.loads(Path(source).read_text(encoding="utf-8"))
        if document.get("format") != PROJECT_RESOURCES_FORMAT or document.get("version") != PROJECT_RESOURCES_VERSION:
            raise ValueError(f"unsupported authored-resource document: {source}")
        seen = set()
        for record in document.get("resources", []):
            if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
                raise ValueError(f"invalid authored resource in {source}")
            resource_id = str(record.get("resource_id", ""))
            if not resource_id.startswith(f"project-resource:{project['project_id']}:"):
                raise ValueError(f"resource identity does not belong to project {project['project_id']}: {resource_id}")
            if resource_id in seen:
                raise ValueError(f"duplicate authored resource identity {resource_id}")
            seen.add(resource_id)
            entity = {key: value for key, value in record.items()
                      if key not in {"resource_id", "source_resource_id", "appearance_source_id", "placement", "provenance"}}
            entity["_studio_resource"] = {
                "resource_id": resource_id,
                "project_id": project["project_id"],
                "project_name": project["name"],
                "source_path": Path(source).resolve().relative_to(Path(project["project_root"]).resolve()).as_posix(),
                "source_resource_id": record.get("source_resource_id"),
                "appearance_source_id": record.get("appearance_source_id"),
                "placement": record.get("placement"),
                "provenance": record.get("provenance", {}),
            }
            result.append((resource_id, entity))
    return result


def save_project_authored_resource(project: dict[str, Any], resource: dict[str, Any]) -> Path:
    """Atomically save an editable entity to its declared project-owned source file."""
    source = project.get("resolved_resources", {}).get("studio_resources")
    if not source:
        raise ValueError(f"project {project.get('project_id')} has no studio_resources source")
    source = Path(source).resolve()
    root = Path(project["project_root"]).resolve()
    try:
        source.relative_to(root)
    except ValueError as exc:
        raise ValueError("authored-resource source must be inside its project root") from exc
    resource_id = str(resource.get("resource_id", ""))
    if not resource_id.startswith(f"project-resource:{project['project_id']}:"):
        raise ValueError("authored resource identity must be namespaced to its owning project")
    document = {"format": PROJECT_RESOURCES_FORMAT, "version": PROJECT_RESOURCES_VERSION, "resources": []}
    if source.is_file():
        document = json.loads(source.read_text(encoding="utf-8"))
        if (document.get("format") != PROJECT_RESOURCES_FORMAT or
                document.get("version") != PROJECT_RESOURCES_VERSION or
                not isinstance(document.get("resources"), list)):
            raise ValueError(f"refusing to overwrite unsupported authored-resource document: {source}")
    records = list(document.get("resources", []))
    replacement = dict(resource)
    prior = next((index for index, row in enumerate(records) if row.get("resource_id") == resource_id), None)
    if prior is None:
        records.append(replacement)
    else:
        records[prior] = replacement
    document = {"format": PROJECT_RESOURCES_FORMAT, "version": PROJECT_RESOURCES_VERSION,
                "resources": records}
    source.parent.mkdir(parents=True, exist_ok=True)
    partial = source.with_name(source.name + ".partial")
    partial.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    partial.replace(source)
    return source


def project_conflicts(projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Report native ID claims; only explicit manifest overrides may share IDs."""
    owners: dict[tuple[str, str], list[str]] = {}
    overrides = set()
    for project in projects:
        pid = project["project_id"]
        for claim in project.get("identity_claims", []):
            owners.setdefault((str(claim["namespace"]), str(claim["id"])), []).append(pid)
        for override in project.get("overrides", []):
            overrides.add((str(override["namespace"]), str(override["id"]), pid))
    conflicts = []
    for (namespace, identity), claimants in sorted(owners.items()):
        if len(set(claimants)) < 2:
            continue
        explicitly_overridden = all(any(ns == namespace and ident == identity and pid == owner
                                        for ns, ident, pid in overrides)
                                    for owner in set(claimants)[1:])
        if not explicitly_overridden:
            conflicts.append({"namespace": namespace, "id": identity, "projects": sorted(set(claimants))})
    return conflicts


def load_catalog(path: Path) -> dict[str, Any]:
    catalog = load_resource_catalog(Path(path))
    outgoing = {}
    for edge in catalog.get("dependencies", []):
        outgoing.setdefault(edge.get("from"), []).append(edge)
    catalog["_outgoing"] = outgoing
    return catalog


def resource_neighbors(catalog: dict[str, Any], resource_id: str) -> dict[str, list[dict[str, Any]]]:
    entities = catalog.get("entities", {})
    outgoing, incoming = [], []
    for edge in catalog.get("dependencies", []):
        if edge.get("from") == resource_id:
            outgoing.append({**edge, "resource": edge.get("to"),
                             "entity": entities.get(edge.get("to"), {})})
        if edge.get("to") == resource_id:
            incoming.append({**edge, "resource": edge.get("from"),
                             "entity": entities.get(edge.get("from"), {})})
    return {"dependencies": outgoing, "dependents": incoming}


def categorized_entities(catalog: dict[str, Any], kind: str,
                        project_entities: list[tuple[str, dict[str, Any]]] | None = None) -> list[tuple[str, dict[str, Any]]]:
    mapping = {"NPCs": {"npc"}, "Monsters": {"monster"}, "Items": {"item", "item_class"},
               "Quests": {"quest", "quest_source"}, "Dialogue": {"dialogue", "dialogue_script"},
               "Assets": {"client_file", "client_resource", "visual_resource", "zone"}}
    allowed = mapping.get(kind, set())
    def include(entity: dict[str, Any]) -> bool:
        # Quest-support tables (loot rows, triggers, reward records, etc.) are
        # linked from a quest, but are not quests themselves. Keep the browser
        # focused on definitions the game actually offers as quest entries.
        if kind == "Quests":
            model = entity.get("quest_model", {})
            return (model.get("format") in {"database_mission_quest", "xml_quest"} or
                    entity.get("kind") == "quest_definition")
        if entity.get("kind") in allowed:
            return True
        if kind == "Dialogue" and entity.get("table") == "Script":
            data = entity.get("data", {})
            return isinstance(data, dict) and data.get("ScriptID") is not None
        return False
    rows = [(rid, ent) for rid, ent in catalog.get("entities", {}).items() if include(ent)]
    rows.extend((rid, ent) for rid, ent in (project_entities or []) if include(ent))
    if kind == "Dialogue":
        owners = {}
        for edge in catalog.get("dependencies", []):
            if edge.get("relation") == "dialogue_for_npc" and edge.get("status", "verified") == "verified":
                owner_id = str(edge.get("to", ""))
                owner_entity = catalog.get("entities", {}).get(owner_id, {})
                label = catalog_entity_label(catalog, owner_id, owner_entity, "English")
                owner_data = owner_entity.get("data", {}) if isinstance(owner_entity.get("data"), dict) else {}
                if _display_text_is_mojibake(label):
                    label = f"NPC {owner_data.get('NPCID', '')}".strip() or "NPC owner"
                owners[str(edge.get("from", ""))] = label
        return sorted(rows, key=lambda item: (
            (owners.get(item[0]) or decode_legacy_text(str(item[1].get("data", {}).get("OwnerID", "")))).casefold(),
            str(item[1].get("data", {}).get("ScriptID", item[0])).casefold()))
    return sorted(rows, key=lambda item: item[0])


def dialogue_branches(catalog, entity):
    if "_reply_index" not in catalog:
        catalog["_reply_index"] = catalog_reply_index(catalog.get("entities", {}))
    return script_branches(catalog["_reply_index"], entity)


def quest_item_names(catalog):
    if "_quest_items" not in catalog:
        records = {}
        for entity in catalog.get("entities", {}).values():
            table, row = entity.get("table"), entity.get("data", {})
            if table == "ItemClass" and "ItemClass" in row or "ItemType" in row:
                records.setdefault(table, []).append(row)
        names = {}
        for class_id, table in _item_tables_from_records(records).items():
            for row in records.get(table, []):
                key = f"{class_id}:{row['ItemType']}"
                name = decode_legacy_text(row.get("EName") or row.get("Name"))
                names[key] = f"{name} · {key}" if name else key
        catalog["_quest_items"] = names
    return catalog["_quest_items"]


def catalog_entity_label(catalog: dict[str, Any], resource_id: str,
                         entity: dict[str, Any], display_language: str = "English") -> str:
    """Return a readable catalog label without changing the authored data."""
    data = entity.get("data", {})
    if not isinstance(data, dict):
        data = {}
    presentation = entity.get("presentation", {})
    if isinstance(presentation, dict) and presentation.get("title"):
        return str(presentation["title"])
    quest_model = entity.get("quest_model", {})
    if quest_model.get("format") == "database_mission_quest":
        identity = quest_model.get("identity", {}).get("id", resource_id.rsplit(":", 1)[-1])
        objective = (quest_model.get("objectives") or [{}])[0]
        npc = quest_model.get("starting_npc", {}).get("name")
        if objective.get("type") == "kill_monster":
            task = f"Hunt SType {objective.get('target_sprite_type', '?')} ×{objective.get('count', '?')}"
        elif objective.get("type") == "gather_item":
            key = f"{objective.get('item_class', '?')}:{objective.get('item_type', '?')}"
            task = f"Gather {quest_item_names(catalog).get(key, key)} ×{objective.get('count', '?')}"
        elif objective.get("type") == "meet_npc":
            task = f"Meet NPC {objective.get('target_npc_id', '?')}"
        else:
            task = str(objective.get("type", "Mission")).replace("_", " ").title()
        return f"{task} · Quest {identity}" + (f" · {decode_legacy_text(str(npc))}" if npc else "")
    if display_language.casefold() == "english":
        if entity.get("kind") == "localized_resource_record" and entity.get("record_kind") in {"NPCDialogue", "NPCChoice"}:
            data_text = entity.get("data", {}).get("english")
            if data_text:
                label = "English dialogue candidate" if entity.get("record_kind") == "NPCDialogue" else "English choice candidate"
                return f"{label} · {data_text}"
        outgoing = catalog["_outgoing"].get(resource_id, []) if "_outgoing" in catalog else catalog.get("dependencies", [])
        for edge in outgoing:
            if edge.get("from") != resource_id or edge.get("relation") != "has_locale_variant":
                continue
            localized = catalog.get("entities", {}).get(str(edge.get("to", "")), {})
            if localized.get("locale") == "English":
                name = localized.get("data", {}).get("name")
                if name:
                    return str(name)
        if entity.get("table") == "Script":
            script_id = str(data.get("ScriptID", resource_id.rsplit(":", 1)[-1]))
            related = [edge for edge in outgoing if edge.get("from") == resource_id]
            candidate = next((catalog.get("entities", {}).get(str(edge.get("to", "")), {}).get("data", {}).get("english")
                              for edge in related if edge.get("relation") == "has_script_translation_candidate"
                              and catalog.get("entities", {}).get(str(edge.get("to", "")), {}).get("record_kind") != "NPCChoice"
                              and catalog.get("entities", {}).get(str(edge.get("to", "")), {}).get("data", {}).get("english")), None)
            owner_edge = next((edge for edge in related if edge.get("relation") == "dialogue_for_npc"
                               and edge.get("status", "verified") == "verified"), None)
            owner_entity = catalog.get("entities", {}).get(str(owner_edge.get("to", "")), {}) if owner_edge else {}
            owner = (catalog_entity_label(catalog, str(owner_edge["to"]), owner_entity, "English")
                     if owner_edge else decode_legacy_text(str(data.get("OwnerID", ""))))
            if _display_text_is_mojibake(owner):
                owner_data = owner_entity.get("data", {}) if isinstance(owner_entity.get("data"), dict) else {}
                owner = f"NPC {owner_data.get('NPCID', '')}".strip() or "NPC owner"
            model = entity.get("dialogue_model", {})
            prompt = next(iter(model.get("subject_segments", [])), "")
            prompt = decode_legacy_text(str(prompt)).replace("\n", " ").strip()
            label = (f"{owner} · " if owner else "") + f"Script {script_id}"
            if candidate:
                label += f" · English candidate: {str(candidate).replace(chr(10), ' ')[:48]}"
            elif prompt:
                label += f" · {prompt[:48]}"
            return label
        for key in ("EName", "EnglishName", "english_name", "Title", "title"):
            if data.get(key):
                return decode_legacy_text(str(data[key]))
    else:
        for key in ("HName", "Name", "FullName", "ShortName", "name", "title"):
            if data.get(key):
                return decode_legacy_text(str(data[key]))
    # If the selected UI language has no translated field, keep the source
    # identity intact but repair legacy text only for its visible label.
    for key in ("HName", "Name", "FullName", "ShortName", "name", "title"):
        if data.get(key):
            return decode_legacy_text(str(data[key]))
    for model_key in ("quest_model", "dialogue_model", "zone_model"):
        model = entity.get(model_key, {})
        for key in ("title", "name"):
            if model.get(key):
                return decode_legacy_text(str(model[key]))
    return decode_legacy_text(resource_id)


def load_map(path: Path) -> dict[str, Any]:
    return load_map_resource(Path(path))


def compile_map_project_to_staging(source_root: Path, output_root: Path) -> dict[str, Any]:
    """Compile readable client/server maps and validate matching collision grids."""
    source_root, output_root = Path(source_root), Path(output_root)
    files = compile_map_sources(source_root, output_root)
    client_root, server_root = output_root / "client", output_root / "server"
    client_maps = {path.stem.casefold(): path for path in client_root.rglob("*.map")} if client_root.is_dir() else {}
    server_maps = {path.stem.casefold(): path for path in server_root.rglob("*.smp")} if server_root.is_dir() else {}
    checks = []
    for stem in sorted(client_maps.keys() & server_maps.keys()):
        result = verify_client_server_collision_pair(client_maps[stem].read_bytes(),
                                                     server_maps[stem].read_bytes())
        checks.append({"map": client_maps[stem].name, "server_collision": server_maps[stem].name,
                       "status": "passed", "cells": result.get("matching_cells")})
    unmatched = sorted(set(client_maps) - set(server_maps))
    return {"files": files, "collision_checks": checks,
            "client_only_maps": [client_maps[key].name for key in unmatched]}


def match_map_catalog_entity(catalog: dict[str, Any], zone_id: int, filename: str) -> str | None:
    candidates = []
    for resource_id, entity in catalog.get("entities", {}).items():
        model = entity.get("map_model", {})
        if model.get("format") == "darkeden-client-map" and int(model.get("zone_id", -1)) == int(zone_id):
            candidates.append(resource_id)
    return next((rid for rid in candidates
                 if Path(str(catalog["entities"][rid].get("source", ""))).name.casefold() == filename.casefold()),
                candidates[0] if candidates else None)


def resolve_catalog_asset_path(entity: dict[str, Any], client_root: Path) -> Path:
    """Resolve a catalog-relative installed-client source under a chosen root."""
    source = str(entity.get("source", ""))
    return resolve_catalog_resource_path(f"file:client-install:{source}", entity,
                                         {"client-install": Path(client_root)})


def resource_root_for_id(resource_id: str) -> str | None:
    """Return the logical filesystem root encoded in a catalog resource ID."""
    if not resource_id.startswith("file:"):
        return None
    root, separator, _ = resource_id[len("file:"):].partition(":")
    if not separator or not root or ".." in Path(root).parts or root.startswith("/"):
        return None
    return root


def resolve_catalog_resource_path(resource_id: str, entity: dict[str, Any],
                                  resource_roots: dict[str, Path]) -> Path:
    """Resolve a catalog file using its logical root and root-relative source path."""
    root_name = resource_root_for_id(resource_id)
    if root_name is None or root_name not in resource_roots:
        raise ValueError(f"no configured filesystem root for catalog resource {resource_id}")
    root = Path(resource_roots[root_name])
    relative = str(entity.get("source", "")).replace("\\", "/")
    if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError(f"catalog source must be relative to {root_name}: {relative!r}")
    candidate = root.joinpath(*[part for part in relative.split("/") if part])
    if candidate.is_file():
        return candidate
    # Windows resource paths are case-insensitive; permit a portable catalog
    # generated on Windows to resolve against a case-sensitive dev filesystem.
    current = root
    for part in [p for p in relative.split("/") if p]:
        if not current.is_dir():
            break
        match = next((child for child in current.iterdir() if child.name.casefold() == part.casefold()), None)
        if match is None:
            break
        current = match
    return current if current.is_file() else candidate


def map_graph_for_source(catalog, path, doc, projects, roots):
    """Bind an editable MAP to the selected foundation without installing its project."""
    path = path.resolve()
    for project in projects:
        directory = project.get("resolved_resources", {}).get("client_map")
        if directory and path.is_relative_to(Path(directory).resolve()):
            break
    else:
        client = roots.get("client-install")
        if client and path.is_relative_to(client.resolve()):
            exact = "file:client-install:" + path.relative_to(client.resolve()).as_posix()
            if exact in catalog["entities"]:
                return catalog, exact
        return catalog, match_map_catalog_entity(catalog, doc["header"]["zone_id"], path.name)

    owner = "project/" + project["project_id"]
    relative = path.relative_to(roots[owner]).as_posix()
    map_id = f"file:{owner}:{relative}"
    layers = []
    for artifact in project.get("artifacts", []):
        if artifact.get("kind") != "client":
            continue
        if artifact.get("source"):
            directory = (roots[owner] / artifact["source"]).resolve()
            if directory.is_relative_to(roots[owner]):
                layers.append((owner, directory, roots[owner]))
        output = f"generated/{project['project_id']}/client"
        if output in roots:
            layers.append((output, roots[output], roots[output]))
    graph = authored_map_visual_graph(catalog, doc, owner, relative, layers,
                                      lambda rid, entity: resolve_catalog_resource_path(rid, entity, roots))
    return graph, map_id


def resolve_map_visual_resources(catalog: dict[str, Any], map_resource_id: str,
                                 client_root: Path | dict[str, Path]) -> dict[str, Path]:
    """Follow verified map-to-active-pack/index edges and resolve their paths."""
    entities = catalog.get("entities", {})
    roots = (client_root if isinstance(client_root, dict)
             else {"client-install": Path(client_root)})
    result: dict[str, Path] = {}
    relation_names = {
        "renders_map_tiles_with_active_pack": "tile_pack",
        "indexes_map_tile_sprite_ids": "tile_index",
        "renders_map_objects_with_active_pack": "object_pack",
        "indexes_map_object_sprite_ids": "object_index",
        "renders_map_shadows_with_active_pack": "shadow_pack",
        "indexes_map_shadow_sprite_ids": "shadow_index",
        "uses_active_map_animation_frames": "animation_pack",
        "indexes_active_map_animation_frames": "animation_index",
        "uses_active_map_shadow_animation_frames": "shadow_animation_pack",
        "indexes_active_map_shadow_animation_frames": "shadow_animation_index",
    }
    for edge in catalog.get("dependencies", []):
        role = relation_names.get(edge.get("relation"))
        target = edge.get("to")
        if edge.get("from") == map_resource_id and role and target in entities:
            try:
                path = resolve_catalog_resource_path(target, entities[target], roots)
            except ValueError:
                continue
            if path.is_file():
                result[role] = path
    return result


def preview_creature_id(projects, kind, identity, metadata):
    """Follow the project compiler's template before the new client row exists."""
    source = metadata.get("appearance_source_id")
    if source is not None and int(source) != identity:
        return int(source)
    if kind == "npc" and not metadata.get("resource_id"):
        return identity
    for project in projects:
        if metadata.get("project_id") and project["project_id"] != metadata["project_id"]:
            continue
        if not project.get("update_recipe"):
            continue
        npcs, monsters = creature_templates(Path(project["project_root"]), project)
        template = (npcs.get(metadata.get("resource_id")) if kind == "npc"
                    else monsters.get(identity))
        if template is not None:
            return template
    return identity


def map_server_overlay(catalog: dict[str, Any], projects: list[dict[str, Any]], zone_id: int,
                       resource_roots: dict[str, Path] | None = None,
                       display_language: str = "English") -> dict[str, Any]:
    """Resolve map-associated server definitions through catalog entities and project sources.

    Stock definitions come from the unified catalog. Project-specific SQL
    overrides are read from each project's server artifact source with the
    shared SQL literal parser. Static coordinates remain optional: spawn lists
    can describe configured populations without specifying live monster positions.
    """
    zone_id = int(zone_id)
    rows: dict[str, list[dict[str, Any]]] = {"ZoneInfo": [], "MonsterInfo": [], "NPC": [], "Triggers": []}
    for entity in catalog.get("entities", {}).values():
        table, data = entity.get("table"), entity.get("data")
        if table == "ZoneInfo" and isinstance(data, dict) and str(data.get("ZoneID")) == str(zone_id):
            rows["ZoneInfo"].append(dict(data))
        elif table == "MonsterInfo" and isinstance(data, dict):
            rows["MonsterInfo"].append(dict(data))
        elif entity.get("kind") == "npc" and isinstance(data, dict):
            rows["NPC"].append(dict(data))
        elif table == "Triggers" and isinstance(data, dict):
            row = dict(data)
            row["_trigger_model"] = entity.get("trigger_model", {})
            rows["Triggers"].append(row)
    evidence = []
    for project in projects:
        readable_sql = project.get("resolved_resources", {}).get("server_sql")
        if readable_sql and Path(readable_sql).is_dir():
            sql_dir = Path(readable_sql)
            try:
                authored = _cached_map_sql_records(str(sql_dir.resolve()), _map_sql_signature(sql_dir))
                for table in ("ZoneInfo", "MonsterInfo", "NPC"):
                    rows[table].extend(dict(record) for record in authored.get(table, []))
            except (OSError, ValueError):
                # An invalid authoring table should not prevent stock maps from
                # opening. Its diagnostics remain available in project validation.
                pass
        source_root = next((Path(project["project_root"]) / artifact["source"]
                            for artifact in project.get("artifacts", [])
                            if artifact.get("kind") == "server" and isinstance(artifact.get("source"), str)), None)
        if source_root and source_root.is_dir():
            bound = {str(e["data"]["NPCID"]) for _, e in load_project_authored_resources([project])
                     if e.get("kind") == "npc" and e["_studio_resource"].get("placement")}
            for sql_path in sorted(source_root.glob("sql/*.sql")):
                try:
                    parsed = parse_literal_insert_rows(sql_path.read_text(encoding="utf-8"))
                    for item in parsed:
                        if item["table"] == "NPC" and str(item.get("ZoneID")) == str(zone_id) and str(item.get("NPCID")) not in bound:
                            rows["NPC"].append(item)
                        elif item["table"] == "Triggers":
                            rows["Triggers"].append(item)
                except (OSError, UnicodeError, ValueError):
                    continue
    for resource_id, entity in load_project_authored_resources(projects):
        if entity.get("kind") != "npc" and entity.get("table") != "NPC":
            continue
        project_meta = entity.get("_studio_resource", {})
        rows["NPC"].append({**entity.get("data", {}),
                             "_studio_resource_id": resource_id,
                             "_studio_resource": project_meta})
    # Keep source/project duplicates deterministic by preferring the last
    # authored row for the same native identity while retaining catalog rows.
    # Names are mutable display data and must not create a second map NPC when
    # a project editor renames an existing native identity.
    unique = {}
    for npc in rows["NPC"]:
        npc_id = str(npc.get("NPCID", ""))
        zone_identity = str(npc.get("ZoneID", ""))
        identity = ("npc-id", npc_id, zone_identity) if npc_id else ("name", str(npc.get("Name", "")))
        unique[identity] = npc
    npc_rows = list(unique.values())
    zone_rows = [row for row in rows["ZoneInfo"] if str(row.get("ZoneID")) == str(zone_id)]
    zone = zone_rows[-1] if zone_rows else None
    monsters = []
    if zone:
        monster_by_id = {str(monster.get("MType")): monster for monster in rows["MonsterInfo"]}
        for mtype, count in re.findall(r"\(\s*(\d+)\s*,\s*(\d+)\s*\)", str(zone.get("MonsterList", ""))):
            definition = monster_by_id.get(mtype, {})
            monsters.append({"mtype": int(mtype), "count": int(count),
                             "name": ((definition.get("EName") if display_language.casefold() == "english" else None)
                                      or decode_legacy_text(str(definition.get("HName") or "")) or f"MType {mtype}"),
                             "definition_found": bool(definition),
                             "position_status": "zone-configured; live spawn positions are not static MAP data"})
    trigger_npcs: dict[str, list[dict[str, Any]]] = {}
    for trigger in rows["Triggers"]:
        positions = trigger.get("_trigger_model", {}).get("set_positions", [])
        if positions:
            for position in positions:
                if int(position.get("zone_id", -1)) == zone_id:
                    trigger_npcs.setdefault(str(trigger.get("NPC", "")), []).append(
                        {"x": int(position["x"]), "y": int(position["y"]),
                         "direction": int(position.get("direction", 0)),
                         "evidence": f"trigger {trigger.get('TriggerID')} SetPosition action"})
            continue
        actions = str(trigger.get("Actions", ""))
        # Older prepared catalogs contain literal ``n`` where the SQL parser
        # dropped a MySQL newline escape. Normalize only recognized field
        # boundaries so those catalogs remain useful until refreshed.
        actions = re.sub(r"n(?=[ \t]+(?:ActionType|ZoneID|X|Y|Dir)\s*:)", "\n", actions,
                         flags=re.IGNORECASE)
        for block in re.split(r"(?=ActionType\s*:\s*SetPosition\b)", actions, flags=re.IGNORECASE):
            if not re.match(r"\s*ActionType\s*:\s*SetPosition\b", block, re.IGNORECASE):
                continue
            block = re.split(r"ActionType\s*:", block, maxsplit=1, flags=re.IGNORECASE)[-1]
            fields = {key.casefold(): value for key, value in re.findall(
                r"^\s*(ZoneID|X|Y|Dir)\s*:\s*(\d+)\s*$", block, re.MULTILINE | re.IGNORECASE)}
            if str(fields.get("zoneid", "")) == str(zone_id) and "x" in fields and "y" in fields:
                trigger_npcs.setdefault(str(trigger.get("NPC", "")), []).append(
                    {"x": int(fields["x"]), "y": int(fields["y"]),
                     "direction": int(fields.get("dir", "0")),
                     "evidence": f"trigger {trigger.get('TriggerID')} SetPosition action"})
    translated_names = (_catalog_npc_display_names(catalog, resource_roots or {})
                        if display_language.casefold() == "english" else {})
    npcs = []
    for npc in npc_rows:
        name = str(npc.get("Name", ""))
        project_meta = npc.get("_studio_resource", {})
        placement = project_meta.get("placement") or {}
        project_location = ({"x": int(placement["x"]), "y": int(placement["y"]),
                             "direction": int(placement.get("direction", 0)),
                             "zone_id": int(placement.get("zone_id", npc.get("ZoneID", -1))),
                             "evidence": "project-authored map placement"}
                            if placement.get("x") is not None and placement.get("y") is not None else None)
        location = project_location or next(iter(trigger_npcs.get(name, [])), None)
        if str(npc.get("ZoneID", "")) != str(zone_id) and not location:
            continue
        if location and location.get("zone_id", zone_id) != zone_id:
            continue
        coords = location or (dict(x=int(npc["X"]), y=int(npc["Y"])) if npc.get("X") is not None and npc.get("Y") is not None else None)
        display_name = translated_names.get(int(npc.get("NPCID", -1)), "") or decode_legacy_text(name)
        appearance_id = project_meta.get("appearance_source_id")
        entry = {"name": name, "display_name": display_name,
                 "npc_id": npc.get("NPCID"), "sprite_type": npc.get("SpriteType"),
                 "race": npc.get("Race"), "main_color": int(npc.get("MainColor", 0) or 0),
                 "sub_color": int(npc.get("SubColor", 0) or 0), "position": coords,
                 "position_status": "project-authored" if project_location else
                                    "trigger-configured" if location else "configured" if coords else "zone association found; static position unresolved",
                 "resource_id": npc.get("_studio_resource_id"),
                 "project_resource": project_meta or None,
                 "appearance_source_id": appearance_id,
                 "definition": {key: value for key, value in npc.items() if not key.startswith("_studio_")}}
        if coords and resource_roots:
            try:
                preview_id = preview_creature_id(projects, "npc", int(npc["NPCID"]), project_meta)
                entry["visual_template_id"] = preview_id
                entry["visual_frames"] = resolve_creature_preview_frames(
                    catalog, resource_roots, preview_id,
                    int(coords.get("direction", 0)),
                    (entry["main_color"], entry["sub_color"]))
                entry["visual_status"] = "catalog-resolved Creature.inf → CreatureSprite.inf → Creature.cfpk → Creature.ispk"
            except (OSError, ValueError, KeyError) as exc:
                entry["visual_frames"] = []
                entry["visual_status"] = f"placeholder: {exc}"
        npcs.append(entry)
    for spawn in monsters:
        definition = next((item for item in rows["MonsterInfo"] if str(item.get("MType")) == str(spawn["mtype"])), {})
        if resource_roots:
            try:
                preview_id = preview_creature_id(projects, "monster", spawn["mtype"], {})
            except (OSError, ValueError, KeyError) as exc:
                spawn["visual_frames"] = []
                spawn["visual_status"] = f"placeholder: {exc}"
                continue
            spawn["visual_template_id"] = preview_id
            for direction in range(8):
                try:
                    spawn["visual_frames"] = resolve_creature_preview_frames(
                        catalog, resource_roots, preview_id, direction,
                        (int(definition.get("MColor", 0) or 0), int(definition.get("SColor", 0) or 0)))
                    spawn["visual_direction"] = direction
                    spawn["visual_status"] = "catalog-resolved client creature animation preview"
                    break
                except (OSError, ValueError, KeyError):
                    continue
            else:
                spawn["visual_frames"] = []
                spawn["visual_status"] = "placeholder: no compatible client creature frame"
    return {"zone_id": zone_id, "zone": zone, "npcs": npcs, "monsters": monsters,
            "evidence": evidence, "source_status": "catalog and manifest-declared project sources"}


def _catalog_npc_display_names(catalog: dict[str, Any], roots: dict[str, Path]) -> dict[int, str]:
    """Read NPC names from catalog-linked NPC.inf resources when available.

    Client NPC.inf and server NPC definitions share the native NPCID. Only
    files reached through the catalog's record_in_client_resource relation are
    considered; no filename or sprite-ID mapping is guessed here.
    """
    entities = catalog.get("entities", {})
    localized_names = {}
    for edge in catalog.get("dependencies", []):
        if edge.get("relation") != "has_locale_variant":
            continue
        target = entities.get(str(edge.get("to", "")), {})
        data = target.get("data", {})
        if target.get("locale") == "English" and target.get("record_kind") == "NPC":
            try:
                localized_names[int(data.get("id"))] = str(data.get("name", ""))
            except (TypeError, ValueError):
                continue
    linked = set()
    for edge in catalog.get("dependencies", []):
        source = str(edge.get("from", ""))
        target = str(edge.get("to", ""))
        if (source.startswith("client-npc-record:") and
                edge.get("relation") == "record_in_client_resource" and
                str(entities.get(target, {}).get("source", "")).casefold().endswith("npc.inf")):
            linked.add(target)
    candidates = []
    for resource_id in linked:
        entity = entities.get(resource_id, {})
        try:
            path = resolve_catalog_resource_path(resource_id, entity, roots)
            if not path.is_file():
                continue
            rows = npc_info_entries(path.read_bytes())
        except (OSError, ValueError):
            continue
        source = str(entity.get("source", ""))
        english_path = "/english/" in f"/{source.replace(chr(92), '/').casefold().strip('/')}/"
        labels = {int(row["id"]): decode_legacy_text(row.get("name", b"")) for row in rows}
        english_labels = sum(bool(value) and value.isascii() and value.isprintable()
                             for value in labels.values())
        candidates.append(((1 if english_path else 0, english_labels, len(labels)), labels))
    if candidates:
        localized_names.update(max(candidates, key=lambda item: item[0])[1])
    return localized_names


def _active_client_properties(catalog: dict[str, Any], roots: dict[str, Path]) -> dict[str, Path]:
    entities = catalog.get("entities", {})
    file_def = next((rid for rid, entity in entities.items()
                     if resource_root_for_id(rid) == "client-install" and
                     str(entity.get("source", "")).casefold() == "data/info/filedef.inf"), None)
    if not file_def:
        return {}
    properties = {}
    for edge in catalog.get("dependencies", []):
        if edge.get("from") != file_def or edge.get("relation") != "configures_client_resource":
            continue
        match = re.search(r"FileDef\.inf property ([A-Z0-9_]+)", str(edge.get("evidence", "")))
        target = edge.get("to")
        if match and target in entities:
            try:
                path = resolve_catalog_resource_path(target, entities[target], roots)
            except ValueError:
                continue
            if path.is_file():
                properties[match.group(1)] = path
    return properties


@lru_cache(maxsize=4)
def _cached_creature_frames(path: str, _modified_ns: int) -> dict[str, Any]:
    return decode_creature_frame_pack(Path(path).read_bytes())


def resolve_creature_preview_frames(catalog: dict[str, Any], roots: dict[str, Path], creature_id: int,
                                    direction: int, color_set_ids: tuple[int, int]) -> list[dict[str, Any]]:
    """Resolve one stand frame through active FileDef/catalog edges and shared codecs."""
    properties = _active_client_properties(catalog, roots)
    required = ("FILE_INFO_CREATURE", "FILE_INFO_CREATURESPRITE", "FILE_CFRAME_CREATURE",
                "FILE_ISPRITE_CREATURE", "FILE_ISPRITEINDEX_CREATURE")
    missing = [name for name in required if name not in properties]
    if missing:
        raise ValueError("active client resource relationship is missing: " + ", ".join(missing))
    creature_path, sprite_info_path, frame_path = (properties[name] for name in required[:3])
    pack_path, index_path = properties[required[3]], properties[required[4]]
    association = resolve_creature_visual_dependencies(creature_path.read_bytes(),
                                                        sprite_info_path.read_bytes(), int(creature_id))
    frame_doc = _cached_creature_frames(str(frame_path), frame_path.stat().st_mtime_ns)
    index = decode_offset_index(index_path.read_bytes(), index_path.suffix[1:])
    if direction < 0 or direction > 7:
        raise ValueError(f"direction {direction} outside client range 0..7")
    if any(int(frame["frame_id"]) >= len(frame_doc["creatures"]) for frame in association["frames"]):
        raise ValueError(f"CreatureSprite frame ID is outside the active Creature.cfpk")
    result = []
    for association_frame in association["frames"]:
        action = frame_doc["creatures"][int(association_frame["frame_id"])]["actions"]
        if not action or direction >= len(action[0]["directions"]):
            raise ValueError(f"no stand frame for direction {direction}")
        frames = action[0]["directions"][direction]["frames"]
        if not frames:
            raise ValueError(f"stand direction {direction} has no frames")
        frame = frames[0]
        if int(frame["sprite_id"]) >= len(index["offsets"]):
            raise ValueError(f"frame sprite ID {frame['sprite_id']} is outside the active Creature.ispk")
        result.append({"sprite_id": int(frame["sprite_id"]), "x_offset": int(frame["x_offset"]),
                       "y_offset": int(frame["y_offset"]), "frame_id": int(association_frame["frame_id"]),
                       "sprite_type": int(association_frame["sprite_type"]),
                       "pack": pack_path, "index": index_path, "color_set_ids": color_set_ids})
    return result


def inspect_creature_animation_directions(association: dict[str, Any],
                                          frame_doc: dict[str, Any],
                                          sprite_count: int) -> dict[str, Any]:
    """Describe native animation availability for every action and direction.

    This works from the shared CreatureSprite and Creature.cfpk decoded
    models. Missing or partly available directions are retained as inspectable
    results rather than raised as one all-or-nothing validation error.
    """
    body = association.get("frames", [])
    action_counts = []
    for item in body:
        frame_id = int(item.get("frame_id", -1))
        creatures = frame_doc.get("creatures", [])
        if 0 <= frame_id < len(creatures):
            action_counts.append(len(creatures[frame_id].get("actions", [])))
    action_count = max(action_counts, default=0)
    actions = []
    for action_id in range(action_count):
        directions = []
        for direction in range(8):
            components, errors, available_components = [], [], 0
            for item in body:
                frame_id = int(item.get("frame_id", -1))
                component = {"sprite_type": int(item.get("sprite_type", -1)),
                             "frame_id": frame_id, "frames": []}
                creatures = frame_doc.get("creatures", [])
                if frame_id < 0 or frame_id >= len(creatures):
                    errors.append(f"body frame {frame_id} is outside Creature.cfpk")
                else:
                    creature_actions = creatures[frame_id].get("actions", [])
                    if action_id >= len(creature_actions):
                        errors.append(f"sprite type {component['sprite_type']} has no action {action_id}")
                    else:
                        action_directions = creature_actions[action_id].get("directions", [])
                        if direction >= len(action_directions):
                            errors.append(f"sprite type {component['sprite_type']} has no direction {direction}")
                        else:
                            frames = action_directions[direction].get("frames", [])
                            valid = [frame for frame in frames
                                     if 0 <= int(frame.get("sprite_id", -1)) < int(sprite_count)]
                            component["frames"] = [dict(frame) for frame in valid]
                            component["invalid_sprite_ids"] = [int(frame.get("sprite_id", -1))
                                for frame in frames if not 0 <= int(frame.get("sprite_id", -1)) < int(sprite_count)]
                            if frames and not valid:
                                errors.append(f"sprite type {component['sprite_type']} frames reference out-of-range sprites")
                            elif valid:
                                available_components += 1
                            else:
                                errors.append(f"sprite type {component['sprite_type']} has no frames for direction {direction}")
                components.append(component)
            total = len(body)
            availability = ("available" if total and available_components == total else
                            "partial" if available_components else "missing")
            directions.append({"direction": direction, "availability": availability,
                               "available_components": available_components,
                               "component_count": total, "components": components,
                               "issues": list(dict.fromkeys(errors))})
        actions.append({"action": action_id, "directions": directions})
    return {"creature_id": association.get("creature_id"),
            "sprite_types": list(association.get("sprite_types", [])),
            "actions": actions, "sprite_count": int(sprite_count)}


def resolve_creature_animation_directions(catalog: dict[str, Any], roots: dict[str, Path],
                                          creature_id: int) -> dict[str, Any]:
    """Load native creature relationships through active FileDef catalog edges."""
    properties = _active_client_properties(catalog, roots)
    required = ("FILE_INFO_CREATURE", "FILE_INFO_CREATURESPRITE", "FILE_CFRAME_CREATURE",
                "FILE_ISPRITE_CREATURE", "FILE_ISPRITEINDEX_CREATURE")
    missing = [name for name in required if name not in properties]
    if missing:
        raise ValueError("active client resource relationship is missing: " + ", ".join(missing))
    creature_path, sprite_info_path, frame_path, _sprite_pack, index_path = (
        properties[name] for name in required)
    association = resolve_creature_visual_dependencies(creature_path.read_bytes(),
                                                        sprite_info_path.read_bytes(), int(creature_id))
    frame_doc = _cached_creature_frames(str(frame_path), frame_path.stat().st_mtime_ns)
    index = decode_offset_index(index_path.read_bytes(), index_path.suffix[1:])
    result = inspect_creature_animation_directions(association, frame_doc, len(index["offsets"]))
    result["sprite_pack"] = _sprite_pack
    result["frame_pack"] = frame_path
    result["index"] = index_path
    return result
