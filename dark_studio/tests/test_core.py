from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from core import compile_map_project_to_staging

from core import (discover_projects, match_map_catalog_entity,
                  resolve_catalog_asset_path, resolve_catalog_resource_path, resolve_map_visual_resources,
                  resource_root_for_id, project_resource_roots, map_server_overlay)

ROOT = Path(__file__).resolve().parents[2]


class StudioCoreTests(unittest.TestCase):
    def test_project_mang_manifest_resolves_existing_sources(self):
        projects = discover_projects(ROOT / "content/projects")
        mang = next(project for project in projects if project["project_id"] == "project-mang")
        self.assertIn("client_map", mang["resolved_resources"])
        self.assertTrue((mang["resolved_resources"]["client_map"] / "MangHollow.map.json").is_file())
        self.assertEqual("zone", mang["identity_claims"][0]["namespace"])
        self.assertEqual([], mang["overrides"])

    def test_catalog_map_and_visual_edges_resolve_relative_to_client_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Data/Image").mkdir(parents=True, exist_ok=True)
            for name in ("Tile.spk", "Tile.spki", "ImageObject.spk", "ImageObject.spki"):
                (root / "Data/Image" / name).write_bytes(b"fixture")
            catalog = {"entities": {
                "file:client-install:Data/Map/demo.map": {"kind": "client_asset", "source": "Data/Map/demo.map", "map_model": {"format": "darkeden-client-map", "zone_id": 8002}},
                "file:client-install:Data/Image/Tile.spk": {"kind": "client_asset", "source": "Data/Image/Tile.spk"},
                "file:client-install:Data/Image/Tile.spki": {"kind": "client_asset", "source": "Data/Image/Tile.spki"},
                "file:client-install:Data/Image/ImageObject.spk": {"kind": "client_asset", "source": "Data/Image/ImageObject.spk"},
                "file:client-install:Data/Image/ImageObject.spki": {"kind": "client_asset", "source": "Data/Image/ImageObject.spki"},
            }, "dependencies": [
                {"from": "file:client-install:Data/Map/demo.map", "to": "file:client-install:Data/Image/Tile.spk", "relation": "renders_map_tiles_with_active_pack"},
                {"from": "file:client-install:Data/Map/demo.map", "to": "file:client-install:Data/Image/Tile.spki", "relation": "indexes_map_tile_sprite_ids"},
                {"from": "file:client-install:Data/Map/demo.map", "to": "file:client-install:Data/Image/ImageObject.spk", "relation": "renders_map_objects_with_active_pack"},
                {"from": "file:client-install:Data/Map/demo.map", "to": "file:client-install:Data/Image/ImageObject.spki", "relation": "indexes_map_object_sprite_ids"},
            ]}
            self.assertEqual("file:client-install:Data/Map/demo.map", match_map_catalog_entity(catalog, 8002, "demo.map"))
            self.assertEqual(root / "Data/Map/demo.map",
                             resolve_catalog_asset_path(catalog["entities"]["file:client-install:Data/Map/demo.map"], root))
            visual = resolve_map_visual_resources(catalog, "file:client-install:Data/Map/demo.map", root)
            self.assertEqual({"tile_pack", "tile_index", "object_pack", "object_index"}, set(visual))
            self.assertTrue(all(path.is_file() for path in visual.values()))

    def test_catalog_resource_ids_select_configured_logical_roots(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            roots = {"server": base / "server", "client-source": base / "client-source",
                     "client-install": base / "installed-client"}
            source = roots["client-source"] / "Data" / "Image" / "Tile.spk"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"source asset")
            resource_id = "file:client-source:Data/Image/Tile.spk"
            entity = {"source": "Data/Image/Tile.spk"}
            self.assertEqual("client-source", resource_root_for_id(resource_id))
            self.assertEqual(source, resolve_catalog_resource_path(resource_id, entity, roots))
            with self.assertRaises(ValueError):
                resolve_catalog_resource_path(resource_id, {"source": "../../outside"}, roots)

    def test_project_and_generated_roots_come_from_project_manifest(self):
        projects = discover_projects(ROOT / "content/projects")
        roots = project_resource_roots(projects)
        self.assertIn("project/project-mang", roots)
        self.assertIn("generated/project-mang/client", roots)
        generated_id = "file:generated/project-mang/client:Data/Map/MangHollow.map"
        self.assertEqual("generated/project-mang/client", resource_root_for_id(generated_id))
        entity = {"source": "Data/Map/MangHollow.map"}
        self.assertEqual(ROOT / "content/projects/project-mang/client/output/Data/Map/MangHollow.map",
                         resolve_catalog_resource_path(generated_id, entity, roots))

    def test_project_server_overlay_resolves_npc_and_spawn_configuration(self):
        projects = discover_projects(ROOT / "content/projects")
        overlay = map_server_overlay({"entities": {}, "dependencies": []}, projects, 8002)
        self.assertEqual(8002, overlay["zone_id"])
        keeper = next(npc for npc in overlay["npcs"] if npc["name"] == "MangKeeper")
        self.assertEqual((34, 30, 1), (keeper["position"]["x"], keeper["position"]["y"],
                                      keeper["position"]["direction"]))
        self.assertEqual([{"mtype": 13361, "count": 10, "name": "Mang", "definition_found": True,
                           "position_status": "zone-configured; live spawn positions are not static MAP data"}],
                         overlay["monsters"])

    def test_staging_compile_checks_client_server_collision_pair(self):
        source_root = ROOT / "content/projects/project-mang/maps/source"
        with tempfile.TemporaryDirectory() as temp:
            report = compile_map_project_to_staging(source_root, Path(temp))
            self.assertIn("client/MangHollow.map", report["files"])
            self.assertIn("server/manghollow.smp", report["files"])
            self.assertEqual([{"map": "MangHollow.map", "server_collision": "manghollow.smp",
                               "status": "passed", "cells": 4096}], report["collision_checks"])
            self.assertEqual([], report["client_only_maps"])


if __name__ == "__main__":
    unittest.main()
