"""Shared, UI-independent Dark Eden Studio workspace and resource services."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from content_tools.maps import load_map_resource
from content_tools.resources import load_resource_catalog

PROJECT_FORMAT = "darkeden-content-project"
PROJECT_VERSION = 1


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
    return load_resource_catalog(Path(path))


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


def categorized_entities(catalog: dict[str, Any], kind: str) -> list[tuple[str, dict[str, Any]]]:
    mapping = {"NPCs": {"npc"}, "Monsters": {"monster"}, "Items": {"item", "item_class"},
               "Quests": {"quest", "quest_source"}, "Dialogue": {"dialogue", "dialogue_script"},
               "Assets": {"client_file", "client_resource", "visual_resource", "zone"}}
    allowed = mapping.get(kind, set())
    return sorted(((rid, ent) for rid, ent in catalog.get("entities", {}).items()
                   if ent.get("kind") in allowed), key=lambda item: item[0])


def load_map(path: Path) -> dict[str, Any]:
    return load_map_resource(Path(path))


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
