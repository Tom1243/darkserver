"""Conservatively compare two generated resource catalogs."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any


def load_catalog(path: Path) -> dict[str, Any]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def _edge_identity(edge: dict[str, Any]) -> tuple[str, str, str]:
    return str(edge["from"]), str(edge["to"]), str(edge["relation"])


def _endpoint_provenance(catalog: dict[str, Any], edge: dict[str, Any]) -> tuple[Any, Any]:
    entities = catalog.get("entities", {})
    fields = ("kind", "source", "logical_root", "record_id", "sha256", "size")
    return tuple({key: entity[key] for key in fields if key in entity}
                 if (entity := entities.get(identifier)) else None
                 for identifier in (edge["from"], edge["to"]))


def _unresolved_identity(row: dict[str, Any]) -> tuple[str, str, str]:
    return str(row["source"]), str(row["reference"]), str(row["field"])


def _target_matches_reference(catalog: dict[str, Any], target: str, reference: str) -> bool:
    if target == reference:
        return True
    entity = catalog.get("entities", {}).get(target, {})
    return reference in {str(entity.get("record_id", "")), str(entity.get("source", ""))}


def _inferred_target_matches_reference(catalog: dict[str, Any], edge: dict[str, Any],
                                       reference: str) -> bool:
    """Recognize only the explicit basename-only client macro inference."""
    if edge.get("relation") != "declares_asset_path" or edge.get("status") != "inferred":
        return False
    if "only installed asset with this basename" not in str(edge.get("evidence", "")):
        return False
    entity = catalog.get("entities", {}).get(str(edge.get("to", "")), {})
    source = str(entity.get("source", "")).replace("\\", "/")
    return bool(source and Path(source).name.casefold() == Path(reference.replace("\\", "/")).name.casefold())


def compare_catalogs(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare edges including metadata and endpoint provenance.

    An unresolved reference is called resolved only when the new catalog has a
    verified edge from the same source whose target identity/source/record ID
    exactly matches the old reference. Mere disappearance is reported
    separately and is never counted as resolution.
    """
    old_edges = {_edge_identity(edge): edge for edge in before.get("dependencies", [])}
    new_edges = {_edge_identity(edge): edge for edge in after.get("dependencies", [])}
    added = sorted(set(new_edges) - set(old_edges))
    removed = sorted(set(old_edges) - set(new_edges))
    changed = []
    for identity in sorted(set(old_edges) & set(new_edges)):
        old = old_edges[identity]
        new = new_edges[identity]
        old_prov = _endpoint_provenance(before, old)
        new_prov = _endpoint_provenance(after, new)
        if old != new or old_prov != new_prov:
            changed.append({"identity": identity, "before": old, "after": new,
                            "endpoint_provenance_changed": old_prov != new_prov})

    old_unresolved = {_unresolved_identity(row): row for row in before.get("unresolved_references", [])}
    new_unresolved = {_unresolved_identity(row): row for row in after.get("unresolved_references", [])}
    persistent = sorted(set(old_unresolved) & set(new_unresolved))
    gone = sorted(set(old_unresolved) - set(new_unresolved))
    resolved, inferred_matches, disappeared = [], [], []
    for identity in gone:
        source, reference, _field = identity
        matches = [edge for edge in after.get("dependencies", [])
                   if edge.get("from") == source and edge.get("status") == "verified"
                   and _target_matches_reference(after, str(edge.get("to", "")), reference)]
        item = {"identity": identity, "old_reason": old_unresolved[identity]["reason"]}
        if matches:
            item["verified_edges"] = matches
            resolved.append(item)
        else:
            inferred = [edge for edge in after.get("dependencies", [])
                        if edge.get("from") == source
                        and _inferred_target_matches_reference(after, edge, reference)]
            if inferred:
                item["inferred_edges"] = inferred
                inferred_matches.append(item)
            else:
                disappeared.append(item)
    return {
        "edges_added": [new_edges[key] for key in added],
        "edges_removed": [old_edges[key] for key in removed],
        "edges_changed": changed,
        "unresolved_new": [new_unresolved[key] for key in sorted(set(new_unresolved) - set(old_unresolved))],
        "unresolved_still_present": [
            {"before": old_unresolved[key], "after": new_unresolved[key],
             "reclassified": old_unresolved[key].get("reason") != new_unresolved[key].get("reason")}
            for key in persistent],
        "unresolved_resolved_with_verified_edge": resolved,
        "unresolved_matched_by_inferred_edge": inferred_matches,
        "unresolved_disappeared_unconfirmed": disappeared,
    }


def format_comparison(report: dict[str, Any]) -> str:
    persistent = report["unresolved_still_present"]
    unchanged = sum(not row["reclassified"] for row in persistent)
    reclassified = [row for row in persistent if row["reclassified"]]
    labels = [
        ("edges_added", "New edges"),
        ("edges_removed", "Removed edges (not presumed resolved)"),
        ("edges_changed", "Existing edges changed (metadata/provenance)"),
        ("unresolved_new", "New unresolved references"),
        ("unresolved_resolved_with_verified_edge", "Resolved by matching verified edge"),
        ("unresolved_matched_by_inferred_edge", "Matched to inferred edge (not verified)"),
        ("unresolved_disappeared_unconfirmed", "Disappeared without proof of resolution"),
    ]
    lines = [f"{label}: {len(report[key])}" for key, label in labels]
    lines.append(f"Unresolved still present unchanged: {unchanged}")
    lines.append(f"Unresolved reclassified: {len(reclassified)}")
    for key, label in labels:
        if report[key]:
            lines.append(f"\n[{label}]")
            lines.extend(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in report[key])
    if reclassified:
        lines.append("\n[Unresolved references reclassified]")
        lines.extend(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in reclassified)
    return "\n".join(lines)
