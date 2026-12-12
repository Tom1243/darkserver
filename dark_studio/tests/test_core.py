from __future__ import annotations

import unittest
from unittest.mock import patch
import tempfile
import gzip
import json
import struct
from pathlib import Path
from core import compile_map_project_to_staging

from core import (discover_projects, map_graph_for_source, match_map_catalog_entity,
                  resolve_catalog_asset_path, resolve_catalog_resource_path, resolve_map_visual_resources,
                  resource_root_for_id, project_resource_roots, map_server_overlay,
                  inspect_creature_animation_directions, preview_creature_id,
                  catalog_entity_label, categorized_entities,
                  load_project_authored_resources, save_project_authored_resource)
from content_tools.text_encoding import decode_legacy_text

ROOT = Path(__file__).resolve().parents[2]


class StudioCoreTests(unittest.TestCase):
    def test_project_mang_manifest_resolves_existing_sources(self):
        projects = discover_projects(ROOT / "content/projects")
        mang = next(project for project in projects if project["project_id"] == "project-mang")
        self.assertIn("client_map", mang["resolved_resources"])
        self.assertTrue((mang["resolved_resources"]["client_map"] / "MangHollow.map.json").is_file())
        self.assertEqual("zone", mang["identity_claims"][0]["namespace"])
        self.assertEqual([], mang["overrides"])
        resources = load_project_authored_resources([mang])
        keeper_id, keeper = next((rid, entity) for rid, entity in resources
                                  if entity.get("data", {}).get("Name") == "MangKeeper")
        self.assertEqual("project-resource:project-mang:npc:mangkeeper", keeper_id)
        self.assertEqual(8002, keeper["data"]["NPCID"])
        self.assertEqual(8002, keeper["_studio_resource"]["appearance_source_id"])
        self.assertEqual("studio/source/resources.json", keeper["_studio_resource"]["source_path"])
        self.assertIn((keeper_id, keeper), categorized_entities(
            {"entities": {}, "dependencies": []}, "NPCs", resources))

    def test_project_authored_resource_save_is_project_owned_and_preserves_other_records(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "studio/source/resources.json"
            project = {"project_id": "fixture", "project_root": root,
                       "resolved_resources": {"studio_resources": source}}
            first = {"resource_id": "project-resource:fixture:npc:one", "kind": "npc",
                     "table": "NPC", "data": {"NPCID": 1, "Name": "First"}}
            second = {"resource_id": "project-resource:fixture:npc:two", "kind": "npc",
                      "table": "NPC", "data": {"NPCID": 2, "Name": "Second"}}
            save_project_authored_resource(project, first)
            save_project_authored_resource(project, second)
            first["data"]["Name"] = "Edited"
            save_project_authored_resource(project, first)
            document = json.loads(source.read_text(encoding="utf-8"))
            self.assertEqual(["Edited", "Second"], [row["data"]["Name"] for row in document["resources"]])
            self.assertFalse(source.with_name(source.name + ".partial").exists())
            with self.assertRaises(ValueError):
                save_project_authored_resource(project, {**first, "resource_id": "db:NPC:1"})
            outside = {**project, "resolved_resources": {"studio_resources": root.parent / "outside.json"}}
            with self.assertRaises(ValueError):
                save_project_authored_resource(outside, first)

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

    def test_uncompiled_map_uses_project_graph_over_prepared_foundation(self):
        from content_tools.studio_workspace import import_projects
        from core import load_map

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            projects = discover_projects(import_projects(ROOT / "content/projects", root / "work"))
            project = next(p for p in projects if p["project_id"] == "project-mang")
            path = project["resolved_resources"]["client_map"] / "MangHollow.map.json"
            doc = load_map(path)
            client = root / "vanilla-client"
            roots = {"client-install": client, **project_resource_roots(projects)}
            info = "Data/Info/FileDef.inf"
            tile = "Data/Image/custom.spk"
            index = tile + "i"
            catalog = {"entities": {}, "dependencies": []}
            for rel in (info, tile, index):
                file = client / rel
                file.parent.mkdir(exist_ok=True, parents=True)
                file.touch()
                catalog["entities"]["file:client-install:" + rel] = {"source": rel}
            (client / info).write_text(f"FILE_SPRITE_TILE : {tile}\nFILE_SPRITEINDEX_TILE : {index}\n")
            graph, rid = map_graph_for_source(catalog, path, doc, projects, roots)
            self.assertTrue(rid.startswith("file:project/project-mang:"))
            self.assertNotIn(rid, catalog["entities"])
            self.assertEqual({"tile_pack": client / tile, "tile_index": client / index},
                             resolve_map_visual_resources(graph, rid, roots))
            self.assertTrue(any(r["reference"] == "FILE_SPRITE_IMAGEOBJECT" for r in graph["unresolved_references"]))
            # A project can provide one declared native asset while inheriting others.
            override = project["project_root"] / "client/source" / tile
            override.parent.mkdir(parents=True)
            override.touch()
            graph, rid = map_graph_for_source(catalog, path, doc, projects, roots)
            self.assertEqual({"tile_pack": override, "tile_index": client / index},
                             resolve_map_visual_resources(graph, rid, roots))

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
        self.assertEqual("project-resource:project-mang:npc:mangkeeper",
                         next(npc for npc in overlay["npcs"] if npc["name"] == "MangKeeper")["resource_id"])

    def test_uninstalled_project_previews_follow_recipe_without_replacing_native_ids(self):
        projects = discover_projects(ROOT / "content/projects")
        with patch("core.resolve_creature_preview_frames", return_value=[{"sprite_id": 1}]) as frames:
            overlay = map_server_overlay({"entities": {}}, projects, 8002,
                                         {"client-install": ROOT}, "Original")
        keeper, = overlay["npcs"]
        spawn, = overlay["monsters"]
        self.assertEqual((8002, 108), (keeper["npc_id"], keeper["visual_template_id"]))
        self.assertEqual((13361, 104), (spawn["mtype"], spawn["visual_template_id"]))
        self.assertEqual((108, 1, (1, 1)), frames.call_args_list[0].args[2:])
        self.assertEqual(104, frames.call_args_list[1].args[2])
        meta = keeper["project_resource"]
        self.assertEqual(8002, meta["appearance_source_id"])
        self.assertEqual(77, preview_creature_id(projects, "npc", 8002,
                                                dict(meta, appearance_source_id=77)))
        self.assertEqual(8002, preview_creature_id(projects, "npc", 8002, {}))

    def test_project_npc_edit_overrides_stock_row_by_identity_after_rename(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "resources.json"
            source.write_text(json.dumps({"format": "darkeden-studio-project-resources", "version": 1,
                "resources": [{"resource_id": "project-resource:fixture:npc:one", "kind": "npc",
                    "table": "NPC", "data": {"NPCID": 108, "Name": "Renamed Guide", "ZoneID": 8002,
                    "SpriteType": 44, "Race": 4, "MainColor": 1, "SubColor": 1},
                    "appearance_source_id": 108, "placement": {"zone_id": 8002, "x": 4, "y": 5,
                    "direction": 1}}]}, indent=2), encoding="utf-8")
            project = {"project_id": "fixture", "name": "Fixture", "project_root": root,
                       "resolved_resources": {"studio_resources": source}}
            catalog = {"entities": {"db:NPC:108": {"kind": "npc", "table": "NPC",
                          "data": {"NPCID": 108, "Name": "Original Guide", "ZoneID": 8002,
                                   "SpriteType": 44}}}, "dependencies": []}
            overlay = map_server_overlay(catalog, [project], 8002)
            matching = [npc for npc in overlay["npcs"] if str(npc["npc_id"]) == "108"]
            self.assertEqual(1, len(matching))
            self.assertEqual("Renamed Guide", matching[0]["name"])
            self.assertEqual((4, 5), (matching[0]["position"]["x"], matching[0]["position"]["y"]))

    def test_stock_npc_placements_follow_global_catalog_triggers(self):
        with gzip.open(ROOT / "content/catalogs/resource-catalog.json.gz", "rt", encoding="utf-8") as stream:
            catalog = json.load(stream)
        overlay = map_server_overlay(catalog, [], 2021)
        self.assertEqual(3, len(overlay["npcs"]))
        smairovich = next(npc for npc in overlay["npcs"] if str(npc["npc_id"]) == "108")
        self.assertEqual((31, 17, 1), (smairovich["position"]["x"], smairovich["position"]["y"],
                                      smairovich["position"]["direction"]))
        self.assertEqual("trigger-configured", smairovich["position_status"])
        next_zone = map_server_overlay(catalog, [], 2022)
        self.assertTrue(any(npc["position"] and npc["position"]["x"] == 38
                            for npc in next_zone["npcs"]))

    def test_stock_monsters_show_configured_population_not_fake_positions(self):
        with gzip.open(ROOT / "content/catalogs/resource-catalog.json.gz", "rt", encoding="utf-8") as stream:
            catalog = json.load(stream)
        overlay = map_server_overlay(catalog, [], 11)
        self.assertGreater(len(overlay["monsters"]), 0)
        self.assertTrue(all(group["count"] > 0 and group["definition_found"]
                            for group in overlay["monsters"]))
        self.assertTrue(all(group["position_status"].startswith("zone-configured")
                            and "position" not in group for group in overlay["monsters"]))

    def test_legacy_text_decoder_repairs_seed_mojibake_and_cp949_bytes(self):
        self.assertEqual("안녕", decode_legacy_text("안녕".encode("cp949")))
        recovered = decode_legacy_text("Â¸Ã§ÃÂ³Â²Â®")
        self.assertTrue(any("\uac00" <= char <= "\ud7a3" for char in recovered))

    def test_creature_direction_inspection_keeps_missing_and_partial_directions_visible(self):
        directions_a = [{"frames": [{"sprite_id": d, "x_offset": -2, "y_offset": 3}]}
                        for d in range(8)]
        directions_b = [{"frames": [{"sprite_id": d + 8, "x_offset": 1, "y_offset": -1}]}
                        for d in range(8)]
        directions_b[3] = {"frames": []}
        model = inspect_creature_animation_directions(
            {"creature_id": 4, "sprite_types": [8, 9], "frames": [
                {"frame_id": 0, "sprite_type": 8}, {"frame_id": 1, "sprite_type": 9}]},
            {"creatures": [{"actions": [{"directions": directions_a}]},
                           {"actions": [{"directions": directions_b}]}]},
            16)
        self.assertEqual(8, len(model["actions"][0]["directions"]))
        self.assertEqual("available", model["actions"][0]["directions"][2]["availability"])
        self.assertEqual("partial", model["actions"][0]["directions"][3]["availability"])
        self.assertEqual(1, model["actions"][0]["directions"][3]["available_components"])
        self.assertEqual(2, len(model["actions"][0]["directions"][3]["components"]))

    def test_english_npc_name_uses_catalog_link_and_configured_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            npc_info = root / "English/Data/Info/NPC.inf"
            npc_info.parent.mkdir(parents=True)
            name, description = b"Mang Keeper", b"Hollow guide"
            npc_info.write_bytes(
                struct.pack("<iI", 1, 8002) + struct.pack("<i", len(name)) + name +
                struct.pack("<i", 0) + struct.pack("<i", len(description)) + description +
                struct.pack("<i", 44))
            catalog = {"entities": {
                "db:NPC:8002:8002:MangKeeper": {"kind": "npc", "table": "NPC",
                    "data": {"Name": "MangKeeper", "NPCID": "8002", "ZoneID": "8002",
                             "SpriteType": "44", "Race": "4"}},
                "db:Triggers:16001": {"table": "Triggers", "data": {"TriggerID": "16001",
                    "NPC": "MangKeeper", "Actions": "ActionType : SetPosition\\nZoneID : 8002\\nX : 34\\nY : 30\\nDir : 1"},
                    "trigger_model": {"set_positions": [{"zone_id": 8002, "x": 34, "y": 30,
                                                            "direction": 1}]}},
                "file:client-source:English/Data/Info/NPC.inf": {"kind": "client_asset",
                    "source": "English/Data/Info/NPC.inf"}},
                "dependencies": [{"from": "client-npc-record:Data/Info/NPC.inf:8002",
                                  "to": "file:client-source:English/Data/Info/NPC.inf",
                                  "relation": "record_in_client_resource"}]}
            overlay = map_server_overlay(catalog, [], 8002, {"client-source": root})
            self.assertEqual("Mang Keeper", overlay["npcs"][0]["display_name"])

    def test_catalog_browser_labels_follow_language_without_mutating_source(self):
        npc_id = "db:NPC:108:2021:legacy-name"
        locale_id = "localized:English:NPC:108"
        catalog = {"entities": {locale_id: {"kind": "localized_resource_record", "locale": "English",
                        "record_kind": "NPC", "data": {"id": 108, "name": "Smilovich"}}},
                   "dependencies": [{"from": npc_id, "to": locale_id, "relation": "has_locale_variant"}]}
        entity = {"kind": "npc", "data": {"NPCID": "108", "Name": "legacy-name"}}
        self.assertEqual("Smilovich", catalog_entity_label(catalog, npc_id, entity, "English"))
        self.assertEqual(decode_legacy_text("legacy-name"),
                         catalog_entity_label(catalog, npc_id, entity, "Source"))

    def test_english_catalog_label_falls_back_to_decoded_native_name_without_changing_identity(self):
        raw_name = "Â¸Ã§ÃÂ³Â²Â®"
        resource_id = f"db:NPC:108:2021:{raw_name}"
        entity = {"kind": "npc", "data": {"NPCID": "108", "Name": raw_name}}
        label = catalog_entity_label({"entities": {}, "dependencies": []}, resource_id, entity, "English")
        self.assertEqual(decode_legacy_text(raw_name), label)
        self.assertEqual(f"db:NPC:108:2021:{raw_name}", resource_id)

    def test_dialogue_browser_includes_script_and_translation_candidates(self):
        script_id = "db:Script:200"
        translation_id = "localized:English:NPCDialogue:200:0"
        catalog = {"entities": {script_id: {"kind": "database_resource", "table": "Script",
                                            "data": {"ScriptID": "200"}},
                                 translation_id: {"kind": "localized_resource_record", "locale": "English",
                                     "record_kind": "NPCDialogue", "data": {"script_id": 200,
                                                                                  "dialogue_index": 0,
                                                                                  "english": "Welcome."}}},
                   "dependencies": [{"from": script_id, "to": translation_id,
                                     "relation": "has_script_translation_candidate", "status": "inferred"}]}
        rows = categorized_entities(catalog, "Dialogue")
        self.assertEqual({script_id}, {rid for rid, _ in rows})
        self.assertIn("candidate", catalog_entity_label(catalog, script_id,
                        catalog["entities"][script_id], "English"))
        self.assertIn("Welcome.", catalog_entity_label(catalog, translation_id,
                        catalog["entities"][translation_id], "English"))
        catalog["entities"]["db-table:Script"] = {"kind": "database_table", "table": "Script"}
        self.assertNotIn("db-table:Script", {rid for rid, _ in categorized_entities(catalog, "Dialogue")})

    def test_script_dialogue_label_uses_verified_npc_relationship_and_english_candidate(self):
        script = "db:Script:7"; npc = "db:NPC:2:1:encoded"; english = "localized:English:Script:7"
        catalog = {"entities": {
            script: {"kind": "database_resource", "table": "Script", "data": {"ScriptID": 7, "OwnerID": "bad-mojibake"},
                     "dialogue_model": {"subject_segments": ["bad-mojibake prompt"]}},
            npc: {"kind": "npc", "data": {"NPCID": 2, "Name": "encoded"}},
            english: {"kind": "localized_resource_record", "data": {"english": "Welcome to the village."}}},
            "dependencies": [
                {"from": script, "to": npc, "relation": "dialogue_for_npc", "status": "verified"},
                {"from": script, "to": english, "relation": "has_script_translation_candidate", "status": "inferred"}]}
        label = catalog_entity_label(catalog, script, catalog["entities"][script], "English")
        self.assertIn("Welcome to the village", label)
        self.assertNotIn("bad-mojibake", label)

    def test_quest_browser_shows_definitions_and_hides_support_records(self):
        mission = ("db:MonsterKillQuestInfo:109", {"kind": "quest", "table": "MonsterKillQuestInfo",
            "data": {"QuestID": 109}, "quest_model": {"format": "database_mission_quest",
            "identity": {"id": 109}, "starting_npc": {"name": "MangKeeper"},
            "objectives": [{"type": "kill_monster", "target_sprite_type": 249, "count": 5}]}})
        support = ("db:EventQuestLootingInfo:100", {"kind": "quest", "table": "EventQuestLootingInfo",
            "data": {"ID": 100}})
        xml = ("quest:source:12", {"kind": "quest_definition", "quest_model": {"format": "xml_quest"}})
        rows = categorized_entities({"entities": dict([mission, support, xml]), "dependencies": []}, "Quests")
        self.assertEqual({mission[0], xml[0]}, {rid for rid, _ in rows})
        self.assertIn("Hunt SType 249 ×5 · Quest 109", catalog_entity_label(
            {"entities": {}, "dependencies": []}, mission[0], mission[1]))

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
