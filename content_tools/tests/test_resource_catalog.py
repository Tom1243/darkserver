from __future__ import annotations

import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch

from content_tools.maps import (decode_client_map, decode_smp, decode_ssi, encode_client_map,
                                encode_smp, encode_ssi, export_map_source, compile_map_sources,
                                inspect_map_bytes, verify_client_map_roundtrips, verify_client_server_collision_pair,
                                MapFormatError)
from content_tools.resources import (build_resource_catalog, validate_resource_catalog,
                                     inventory_client_resources, _add_files,
                                     _add_english_localization)
from content_tools.client_zone import encode_client_zone_table
from content_tools.client_dependencies import resolve_client_path
from content_tools.catalog import _rows


ROOT = Path(__file__).resolve().parents[2]


class SeedSqlEscapingTests(unittest.TestCase):
    def test_seed_row_parser_preserves_mysql_action_newlines(self):
        sql = ("CREATE TABLE `Triggers` (`TriggerID` int, `Actions` text) ENGINE=InnoDB;\n"
               "INSERT INTO `Triggers` VALUES (1,'ActionType : SetPosition\\n"
               "\\tZoneID : 2021\\n\\tX : 31\\n\\tY : 17\\n\\tDir : 1');")
        rows = list(_rows(sql, "Triggers"))
        self.assertEqual("ActionType : SetPosition\n\tZoneID : 2021\n\tX : 31\n\tY : 17\n\tDir : 1",
                         rows[0][1])

    def test_english_locale_records_join_by_native_ids_and_preserve_inferred_scope(self):
        import zipfile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive_path = root / "translation.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("English/NPC.json", json.dumps({"records": [
                    {"id": 108, "name": "Smilovich"}]}))
                archive.writestr("English/NPC dialogue in progress.json", json.dumps([
                    {"script_id": 200, "dialogue_index": 0, "english": "Welcome."}]))
                archive.writestr("English/NPC choices.json", json.dumps([
                    {"script_id": 200, "choice_index": 0, "english": "Continue."}]))
            entities, edges = {}, []
            unresolved = []
            result = _add_english_localization(root,
                {"NPC": [{"NPCID": "108", "ZoneID": "2021", "Name": "legacy"}],
                 "Script": [{"ScriptID": "200"}]}, entities, edges, unresolved)
            self.assertEqual(1, result["counts"]["verified_npc_links"])
            self.assertEqual(2, result["counts"]["inferred_script_links"])
            npc_edge = next(edge for edge in edges if edge["relation"] == "has_locale_variant")
            self.assertEqual("verified", npc_edge["status"])
            self.assertTrue(any(edge["status"] == "inferred" for edge in edges
                                if edge["relation"] == "has_script_translation_candidate"))


class ResourceInventoryCacheTests(unittest.TestCase):
    def test_incremental_inventory_reuses_unchanged_hashes_and_refreshes_changed_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "client"
            (root / "Data" / "Image").mkdir(parents=True)
            one = root / "Data" / "Image" / "one.bin"
            two = root / "Data" / "Image" / "two.bin"
            one.write_bytes(b"one")
            two.write_bytes(b"two")
            checkpoint = Path(temp) / "cache" / "inventory.jsonl"
            first_events = []
            first, first_meta = inventory_client_resources([root], checkpoint, batch_size=1,
                                                             progress_callback=first_events.append)
            self.assertEqual(2, first_meta["entities"])
            self.assertEqual(0, first_events[-1]["reused_hashes"])

            second_events = []
            second, _ = inventory_client_resources([root], checkpoint, batch_size=1,
                                                    progress_callback=second_events.append)
            self.assertEqual(2, second_events[-1]["reused_hashes"])
            self.assertEqual({key: row["sha256"] for key, row in first.items()},
                             {key: row["sha256"] for key, row in second.items()})

            two.write_bytes(b"changed")
            old_time = two.stat().st_mtime + 3
            import os
            os.utime(two, (old_time, old_time))
            third_events = []
            third, _ = inventory_client_resources([root], checkpoint, batch_size=1,
                                                   progress_callback=third_events.append)
            self.assertEqual(1, third_events[-1]["reused_hashes"])
            self.assertNotEqual(second[(1, "data/image/two.bin")]["sha256"],
                                third[(1, "data/image/two.bin")]["sha256"])

    def test_map_model_checkpoint_reuses_unchanged_decode_and_refreshes_changed_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "server"
            data = root / "data"
            data.mkdir(parents=True)
            doc = {"format": "darkeden-server-smp", "version": 1,
                   "header": {"version": b"=SMP=", "zone_id": 1, "zone_group_id": 0,
                              "zone_name": b"test", "zone_type": 0, "zone_level": 0,
                              "description": b""}, "width": 1, "height": 1,
                   "cells": [{"x": 0, "y": 0, "flags": 0}], "trailing_bytes": b""}
            path = data / "test.smp"
            path.write_bytes(encode_smp(doc))
            args = ({}, {"item_classes": {}, "items_by_class": {}, "options": {}},
                    [], [])
            first_entities = {}
            with patch("content_tools.resources.inspect_map_bytes", wraps=inspect_map_bytes) as inspect:
                _add_files(root, [], args[0], args[1], first_entities, args[2], args[3])
                self.assertEqual(1, inspect.call_count)
            entity = first_entities["file:server:data/test.smp"]
            cache = {"file:server:data/test.smp": {"sha256": entity["sha256"],
                                                    "model": entity["map_model"]}}

            second_entities = {}
            with patch("content_tools.resources.inspect_map_bytes", wraps=inspect_map_bytes) as inspect:
                _add_files(root, [], args[0], args[1], second_entities, [], [], map_model_cache=cache)
                self.assertEqual(0, inspect.call_count)

            doc["cells"][0]["flags"] = 2
            path.write_bytes(encode_smp(doc))
            changed_entities = {}
            with patch("content_tools.resources.inspect_map_bytes", wraps=inspect_map_bytes) as inspect:
                _add_files(root, [], args[0], args[1], changed_entities, [], [], map_model_cache=cache)
                self.assertEqual(1, inspect.call_count)
            self.assertEqual(1, changed_entities["file:server:data/test.smp"]["map_model"]["collision_cells"])


class UnifiedResourceCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.install_tmp = tempfile.TemporaryDirectory(prefix="darkeden-client-install-")
        cls.install_root = Path(cls.install_tmp.name)
        (cls.install_root / "Data" / "Map").mkdir(parents=True)
        (cls.install_root / "Data" / "Image").mkdir(parents=True)
        # Keep source declarations deterministic and self-contained. A Docker
        # unit-test container commonly mounts only /work, not the sibling
        # client checkout used by developer integration runs.
        cls.source_tmp = tempfile.TemporaryDirectory(prefix="darkeden-client-source-")
        cls.source_root = Path(cls.source_tmp.name)
        header = cls.source_root / "VS_UI" / "src" / "header" / "VS_UI_filepath.h"
        header.parent.mkdir(parents=True)
        header.write_text('#define SPK_TEST "Data/Image/test.spk"\n#define RPK_TEST "Data/Ui/txt/help.rpk"\n', encoding="latin1")
        map_doc = {"format": "darkeden-client-map", "version": 1,
                   "header": {"version": b"=MAP_2000_05_10=", "zone_id": 72, "zone_group_id": 1,
                              "zone_name": b"test", "zone_type": 0, "zone_level": 1,
                              "description": b"", "type_width": 1},
                   "tile_file_position": 34, "object_file_position": 40, "width": 1, "height": 1,
                   "tiles": [{"x": 0, "y": 0, "sprite_id": 7, "properties": 2, "light": 1}],
                   "objects": [], "trailing_bytes": b""}
        (cls.install_root / "Data" / "Map" / "test.map").write_bytes(encode_client_map(map_doc))
        (cls.install_root / "Data" / "Image" / "test.spk").write_bytes(b"installed-pack")
        (cls.install_root / "Data" / "Ui" / "txt" / "help.rpk").parent.mkdir(parents=True, exist_ok=True)
        (cls.install_root / "Data" / "Ui" / "txt" / "help.rpk").write_bytes(b"archive sample")
        loose_help = cls.install_root / "Data" / "Ui" / "txt" / "help"
        loose_help.mkdir()
        (loose_help / "helpmessage.txt").write_text("loose member", encoding="ascii")
        cls.catalog = build_resource_catalog(ROOT, [cls.source_root, cls.install_root])

    @classmethod
    def tearDownClass(cls) -> None:
        cls.install_tmp.cleanup()
        cls.source_tmp.cleanup()

    def test_catalog_references_are_well_formed(self) -> None:
        validate_resource_catalog(self.catalog)
        entities = self.catalog["entities"]
        self.assertIn("db:MonsterInfo:4", entities)
        self.assertTrue(any(key.startswith("db:NPC:21:2021:") for key in entities))
        self.assertGreater(self.catalog["summary"]["verified_dependencies"], 30_000)
        positioned = [entity for entity in entities.values()
                      if entity.get("table") == "Triggers" and
                      any(position.get("zone_id") == 2021
                          for position in entity.get("trigger_model", {}).get("set_positions", []))]
        self.assertEqual(3, len(positioned))
        self.assertTrue(all(position.get("status") == "verified"
                            for entity in positioned
                            for position in entity["trigger_model"]["set_positions"]
                            if position.get("zone_id") == 2021))

    def test_major_resource_relationships_are_indexed(self) -> None:
        relations = {edge["relation"] for edge in self.catalog["dependencies"]}
        self.assertTrue({
            "spawns_monster", "uses_treasure_table", "may_drop_item", "may_apply_option",
            "dialogue_for_npc", "uses_map_asset", "requires_quest", "rewards_item",
            "references_option", "compiled_lua_counterpart", "applies_effect", "portal_targets_zone",
            "sets_npc_spawn_position", "sets_npc_spawn_zone", "has_locale_variant",
            "has_script_translation_candidate",
        }.issubset(relations))
        exact_npc_translation = [edge for edge in self.catalog["dependencies"]
                                 if edge["relation"] == "has_locale_variant"
                                 and edge["from"].startswith("db:NPC:108:")]
        self.assertEqual(1, len(exact_npc_translation))
        self.assertEqual("verified", exact_npc_translation[0]["status"])
        script_candidates = [edge for edge in self.catalog["dependencies"]
                             if edge["relation"] == "has_script_translation_candidate"]
        self.assertTrue(script_candidates)
        self.assertTrue(all(edge["status"] == "inferred" for edge in script_candidates))
        race_treasure_edges = [edge for edge in self.catalog["dependencies"]
                               if edge["from"] == "db:MonsterInfo:4"
                               and edge["relation"] == "uses_treasure_table"]
        self.assertEqual({"treasure_owner_race=slayer", "treasure_owner_race=vampire",
                          "treasure_owner_race=ousters"},
                         {edge.get("condition") for edge in race_treasure_edges})
        self.assertGreater(self.catalog["summary"]["entities_by_kind"]["quest_definition"], 0)
        zone = self.catalog["entities"]["db:ZoneInfo:72"]
        self.assertIn("PayPlayZone", zone["zone_model"]["restrictions"])
        self.assertTrue(zone["zone_model"]["monster_spawn_definitions"]["regular"])
        map_entity = self.catalog["entities"]["file:server:data/adam_new_c.smp"]
        self.assertEqual("verified", map_entity["map_model"]["decode_status"])
        self.assertGreater(map_entity["map_model"]["portal_count"], 0)

    def test_catalog_can_overlay_validated_authored_sql_sources(self) -> None:
        source_dir = Path(self.install_tmp.name) / "authored-sql"
        source_dir.mkdir()
        doc = json.loads((ROOT / "content" / "src" / "sql" / "MonsterInfo.json").read_text(encoding="utf-8"))
        next(row for row in doc["rows"] if row["MType"] == 4)["EName"] = "Authored test name"
        (source_dir / "MonsterInfo.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        catalog = build_resource_catalog(ROOT, [self.source_root, self.install_root], source_dir)
        self.assertEqual("Authored test name", catalog["entities"]["db:MonsterInfo:4"]["data"]["EName"])
        self.assertEqual("server:content/src/sql/MonsterInfo.json",
                         catalog["entities"]["db:MonsterInfo:4"]["source"])
        self.assertIn("authored_sql_sources", catalog["generated_from"])

    def test_quest_models_preserve_active_and_dormant_definitions(self) -> None:
        catalog = self.catalog["quest_catalog"]
        entities = self.catalog["entities"]
        self.assertEqual(9, catalog["counts"]["source_documents"])
        self.assertEqual(65, catalog["counts"]["xml_quests"])
        self.assertEqual(21, catalog["counts"]["active_xml_quests"])
        self.assertEqual(44, catalog["counts"]["dormant_or_legacy_xml_quests"])
        self.assertEqual(108, catalog["counts"]["database_quests"])

        quest = entities["xml-quest:data/EventGQuest.xml:1011"]["quest_model"]
        self.assertEqual("제단의 문", quest["name"])
        self.assertTrue(any(req["quest_id"] == "1010" and req["status"] == "verified"
                            for req in quest["prerequisites"]))
        self.assertEqual("SLAYER", quest["eligibility"]["elements"][1]["attributes"]["race"])
        self.assertTrue(quest["objectives"])
        self.assertTrue(quest["raw_xml"])
        dormant = entities["xml-quest:data/SimpleGQuest.xml.bak:101"]["quest_model"]
        self.assertEqual("dormant_or_legacy", dormant["source_status"])

    def test_event_actions_dialogue_and_lua_sources_are_related(self) -> None:
        entities = self.catalog["entities"]
        relations = {edge["relation"] for edge in self.catalog["dependencies"]}
        self.assertIn("event_trigger_in_zone", relations)
        self.assertIn("may_start_at_npc", relations)
        self.assertIn("may_end_at_npc", relations)
        self.assertIn("compiled_lua_counterpart", relations)
        self.assertIn("script_id", entities["db:Script:100"]["dialogue_model"])
        self.assertIn("quest_xml", self.catalog["quest_catalog"]["dialogue_transport"])
        if self.catalog["quest_catalog"]["client_source_declarations"]:
            self.assertEqual(2, len(self.catalog["quest_catalog"]["client_source_declarations"]))

    def test_project_and_generated_roots_are_registered_without_absolute_paths(self) -> None:
        entities = self.catalog["entities"]
        project = entities["project:project-mang"]
        self.assertEqual("project/project-mang", project["logical_root"])
        source_id = "file:project/project-mang:maps/source/client/MangHollow.map.json"
        generated_id = "file:generated/project-mang/client:Data/Map/MangHollow.map"
        self.assertIn(source_id, entities)
        self.assertIn(generated_id, entities)
        self.assertEqual("project/project-mang", entities[source_id]["logical_root"])
        self.assertEqual("generated/project-mang/client", entities[generated_id]["logical_root"])
        self.assertEqual("server", entities["resource-root:server"]["logical_root"])
        self.assertTrue(any(edge["from"] == "project:project-mang"
                            and edge["to"] == "resource-root:server"
                            and edge["relation"] == "depends_on_resource_root"
                            for edge in self.catalog["dependencies"]))
        for root in ("client-source", "client-install"):
            self.assertEqual(root, entities[f"resource-root:{root}"]["logical_root"])
            self.assertTrue(any(edge["from"] == "project:project-mang"
                                and edge["to"] == f"resource-root:{root}"
                                and edge["relation"] == "depends_on_resource_root"
                                for edge in self.catalog["dependencies"]))
        self.assertFalse(any(row.get("source") == "project:project-mang"
                             and row.get("field") == "dependencies.project_id"
                             for row in self.catalog["unresolved_references"]))
        generated = [entity for key, entity in entities.items()
                     if key.startswith("file:generated/project-mang/")]
        self.assertEqual(15, len(generated))
        self.assertTrue(all(entity.get("build_info_status") == "verified" for entity in generated))
        self.assertIn("tooling", self.catalog)
        tooling_ids = {entry["id"] for entry in self.catalog["tooling"]}
        self.assertTrue({"client-map", "server-map", "visual-pack", "client-resource-definitions",
                         "quest-and-dialogue", "client-quest-info", "client-npc-script-info"}.issubset(tooling_ids))
        client_definitions = next(entry for entry in self.catalog["tooling"]
                                  if entry["id"] == "client-resource-definitions")
        self.assertIn("English/Data/Info/NPC.inf", client_definitions["applies_to"]["paths"])

    def test_installed_client_assets_coexist_with_source_declarations(self) -> None:
        client = self.catalog["summary"]["client"]
        self.assertEqual(1, client["installed_clients"])
        self.assertEqual(4, client["installed_assets"])
        self.assertEqual(2, client["declared_resources"])
        entities = self.catalog["entities"]
        self.assertIn("file:client-install:Data/Map/test.map", entities)
        self.assertIn("file:client-install:Data/Image/test.spk", entities)
        rpk_edge = next(edge for edge in self.catalog["dependencies"]
                        if edge["from"] == "file:client-install:Data/Ui/txt/help.rpk"
                        and edge["to"] == "file:client-install:Data/Ui/txt/help/helpmessage.txt")
        self.assertEqual("rpk_loose_member_available", rpk_edge["relation"])
        self.assertEqual("inferred", rpk_edge["status"])
        map_model = entities["file:client-install:Data/Map/test.map"]["map_model"]
        self.assertEqual("verified", map_model["decode_status"])
        self.assertEqual(72, map_model["zone_id"])
        self.assertTrue(any(edge["from"] == "file:client-install:Data/Map/test.map"
                            and edge["relation"] == "map_id_matches_zone_definition"
                            and edge["status"] == "inferred" for edge in self.catalog["dependencies"]))
        count, total_bytes = verify_client_map_roundtrips(self.install_root)
        self.assertEqual(1, count)
        self.assertEqual((self.install_root / "Data" / "Map" / "test.map").stat().st_size, total_bytes)

    def test_catalog_can_defer_full_installed_visual_pack_decoding(self) -> None:
        with tempfile.TemporaryDirectory(prefix="darkeden-client-visual-index-") as temp:
            root = Path(temp)
            image = root / "Data" / "Image"
            image.mkdir(parents=True)
            # A deliberately opaque pack proves deferred mode inventories its
            # exact path without claiming a full decode or failing generation.
            (image / "LargePack.spk").write_bytes(b"not decoded during inventory")
            catalog = build_resource_catalog(ROOT, root, inspect_client_visuals=False)
            resource_id = "file:client-install:Data/Image/LargePack.spk"
            self.assertIn(resource_id, catalog["entities"])
            self.assertNotIn("visual_model", catalog["entities"][resource_id])
            self.assertFalse(any(item.get("source") == resource_id and item.get("field") == "visual_binary"
                                 for item in catalog["unresolved_references"]))
            self.assertEqual(
                "deferred; accessed assets validated on demand by their codecs",
                catalog["generated_from"]["client_resources"][0]["visual_inspection"],
            )

    def test_client_macro_basename_join_is_casefolded_and_kept_inferred(self) -> None:
        with tempfile.TemporaryDirectory(prefix="darkeden-client-macro-source-") as source_temp, \
                tempfile.TemporaryDirectory(prefix="darkeden-client-macro-install-") as install_temp:
            source = Path(source_temp)
            installed = Path(install_temp)
            header = source / "VS_UI" / "src" / "header" / "VS_UI_filepath.h"
            header.parent.mkdir(parents=True)
            header.write_text('#define SPK_CASE_TEST "missing.spk"\n', encoding="latin1")
            asset = installed / "data" / "Image" / "Missing.SPK"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"indexed on demand")
            catalog = build_resource_catalog(ROOT, [source, installed], inspect_client_visuals=False)
            edge = next(item for item in catalog["dependencies"]
                        if item["from"] == "client-macro:SPK_CASE_TEST"
                        and item["relation"] == "declares_asset_path")
            self.assertEqual("file:client-install:Data/Image/Missing.SPK", edge["to"])
            self.assertEqual("inferred", edge["status"])
            self.assertIn("basename", edge["evidence"])

    def test_installed_client_filedef_and_zone_map_relationships_are_catalogued(self) -> None:
        with tempfile.TemporaryDirectory(prefix="darkeden-client-zone-deps-") as temp:
            root = Path(temp)
            info = root / "Data" / "Info"
            maps = root / "Data" / "Map"
            info.mkdir(parents=True)
            maps.mkdir(parents=True)
            (info / "FileDef.inf").write_text(
                "# FILE_INFO_ZONE : Data\\\\Info\\\\ignored.inf\n"
                "FILE_INFO_ZONE : Data\\\\Info\\\\Zone.inf\n",
                encoding="latin1")
            zone = {"format": "darkeden-client-zone-table", "version": 1,
                    "entries": [{"id": 72, "name": "Test", "property": 0,
                                 "music_slayer": 0, "music_vampire": 0,
                                 "filename": r"Data\Map\test.map",
                                 "info_filename": r"Data\Map\test.mip", "teen_filename": "",
                                 "sounds": [], "safety": 0, "creature_color_set": 0,
                                 "minimap_sprite_id": 0, "holy_land": 0,
                                 "chat_mask_by_race": 0, "cannot_attack_in_safe": 0,
                                 "cannot_use_special_item": 0, "competence_zone": 0, "pk_type": 0}],
                    "trailing_bytes": b""}
            (info / "Zone.inf").write_bytes(encode_client_zone_table(zone))
            (maps / "test.map").write_bytes(encode_client_map({
                "format": "darkeden-client-map", "version": 1,
                "header": {"version": b"=MAP_2000_05_10=", "zone_id": 72,
                           "zone_group_id": 1, "zone_name": b"Test", "zone_type": 0,
                           "zone_level": 0, "description": b"", "type_width": 1},
                "tile_file_position": 0, "object_file_position": 0, "width": 1,
                "height": 1, "tiles": [{"x": 0, "y": 0, "sprite_id": 0,
                                         "properties": 0, "light": 0}],
                "objects": [], "trailing_bytes": b""}))
            (maps / "test.mip").write_bytes(b"minimap")
            catalog = build_resource_catalog(ROOT, root)
            edges = catalog["dependencies"]
            self.assertTrue(any(edge["relation"] == "configures_client_resource"
                                and edge["to"] == "file:client-install:Data/Info/Zone.inf"
                                for edge in edges))
            self.assertTrue(any(edge["relation"] == "selects_client_zone_map"
                                and edge["to"] == "file:client-install:Data/Map/test.map"
                                for edge in edges))
            self.assertTrue(any(edge["relation"] == "map_header_matches_client_zone_record"
                                and edge["to"] == "file:client-install:Data/Map/test.map"
                                for edge in edges))
            self.assertTrue(any(edge["relation"] == "selects_client_zone_minimap"
                                and edge["to"] == "file:client-install:Data/Map/test.mip"
                                for edge in edges))
            self.assertTrue(any(edge["relation"] == "client_zone_id_matches_server_zone"
                                and edge["to"] == "db:ZoneInfo:72"
                                and edge["status"] == "inferred" for edge in edges))
            self.assertTrue(all(entity.get("logical_root") == "client-install"
                                for entity in catalog["entities"].values()
                                if entity.get("kind") == "client_definition_record"))

    def test_server_map_codecs_round_trip_all_seed_maps(self) -> None:
        for path in (ROOT / "data").glob("*.smp"):
            original = path.read_bytes()
            self.assertEqual(original, encode_smp(decode_smp(original)), path.name)
        for path in (ROOT / "data").glob("*.ssi"):
            original = path.read_bytes()
            self.assertEqual(original, encode_ssi(decode_ssi(original)), path.name)

    def test_unknown_smp_portal_type_uses_engine_no_payload_behavior_and_roundtrips(self) -> None:
        document = {"format": "darkeden-server-smp", "version": 1,
                    "header": {"version": b"=SMP=", "zone_id": 72, "zone_group_id": 1,
                               "zone_name": b"test", "zone_type": 0, "zone_level": 0,
                               "description": b""},
                    "width": 2, "height": 1,
                    "cells": [{"x": 0, "y": 0, "flags": 0x80,
                               "portal": {"type": 135, "targets": []}},
                              {"x": 1, "y": 0, "flags": 0}],
                    "trailing_bytes": b"future"}
        raw = encode_smp(document)
        decoded = decode_smp(raw)
        portal = decoded["cells"][0]["portal"]
        self.assertEqual("unknown_type_ignored_without_payload", portal["engine_behavior"])
        self.assertEqual([], portal["targets"])
        self.assertEqual(raw, encode_smp(decoded))
        self.assertEqual(1, decoded["cells"][1]["x"])
        self.assertEqual(b"future", decoded["trailing_bytes"])

    def test_client_map_codec_preserves_tile_and_object_fields(self) -> None:
        doc = {"format": "darkeden-client-map", "version": 1,
               "header": {"version": b"=MAP_2000_05_10=", "zone_id": 8, "zone_group_id": 3,
                          "zone_name": b"test", "zone_type": 0, "zone_level": 2,
                          "description": b"client map", "type_width": 1},
               "tile_file_position": 41, "object_file_position": 49, "width": 1, "height": 1,
               "tiles": [{"x": 0, "y": 0, "sprite_id": 0x1234, "properties": 0x82, "light": 7}],
               "objects": [{"type": 3, "inner_type": 3, "instance_id": 12, "sector_x": 0, "sector_y": 0,
                            "image_object_id": 99, "sprite_id": 8, "pixel_x": -3, "pixel_y": 18,
                            "viewpoint": 4, "is_animation": 0, "trans_flags": 1,
                            "extra": {}, "positions": [{"x": 0, "y": 0}]}],
               "trailing_bytes": b"future-field"}
        raw = encode_client_map(doc)
        decoded = decode_client_map(raw)
        self.assertEqual(raw, encode_client_map(decoded))
        self.assertEqual(doc["tiles"], decoded["tiles"])
        self.assertEqual(doc["objects"], decoded["objects"])
        self.assertEqual(b"future-field", decoded["trailing_bytes"])

    def test_map_source_export_and_compile_preserve_client_and_server_bytes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="darkeden-map-source-") as temp:
            root = Path(temp)
            source_dir = root / "source"
            output_dir = root / "output"
            client_map = self.install_root / "Data" / "Map" / "test.map"
            export_map_source(client_map, source_dir / "client" / "test.json")
            for suffix in ("smp", "ssi"):
                original = ROOT / "data" / f"devt.{suffix}"
                export_map_source(original, source_dir / "server" / f"devt-{suffix}.json")
            generated = compile_map_sources(source_dir, output_dir)
            self.assertEqual(["client/test.map", "server/devt.smp", "server/devt.ssi"], generated)
            for rel in generated:
                original = (client_map if rel == "client/test.map" else ROOT / "data" / Path(rel).name)
                self.assertEqual(original.read_bytes(), (output_dir / rel).read_bytes(), rel)

    def test_client_server_collision_pair_verification_is_exact(self) -> None:
        client_doc = {"format": "darkeden-client-map", "version": 1,
                      "header": {"version": b"=MAP_2000_05_10=", "zone_id": 8002,
                                 "zone_group_id": 0, "zone_name": b"Project Mang", "zone_type": 0,
                                 "zone_level": 0, "description": b"", "type_width": 1},
                      "tile_file_position": 0, "object_file_position": 0, "width": 1, "height": 1,
                      "tiles": [{"x": 0, "y": 0, "sprite_id": 1, "properties": 2, "light": 0}],
                      "objects": [], "trailing_bytes": b""}
        server_doc = {"format": "darkeden-server-smp", "version": 1,
                      "header": {"version": b"=SMP=", "zone_id": 8002, "zone_group_id": 0,
                                 "zone_name": b"Project Mang", "zone_type": 0, "zone_level": 0,
                                 "description": b""},
                      "width": 1, "height": 1,
                      "cells": [{"x": 0, "y": 0, "flags": 2}], "trailing_bytes": b""}
        summary = verify_client_server_collision_pair(encode_client_map(client_doc), encode_smp(server_doc))
        self.assertEqual({"zone_id": 8002, "width": 1, "height": 1, "cells": 1,
                          "matching_cells": 1, "mismatches": 0}, summary)
        client_doc["tiles"][0]["properties"] = 0
        with self.assertRaisesRegex(MapFormatError, "collision grids differ"):
            verify_client_server_collision_pair(encode_client_map(client_doc), encode_smp(server_doc))

    def test_catalog_includes_every_seed_table_and_classifies_state(self) -> None:
        entities = self.catalog["entities"]
        table_nodes = {key: value for key, value in entities.items() if value["kind"] == "database_table"}
        self.assertEqual(374, len(table_nodes))
        self.assertEqual(65_397, self.catalog["summary"]["database_seed_rows"])
        self.assertEqual(65_397, self.catalog["summary"]["database_seed_records"])
        for table in ("Player", "IPBlockInfo", "LogUserInfo", "EffectRestore", "ARObject"):
            self.assertIn(f"db-table:{table}", table_nodes)
        restore_categories = {c["name"] for c in table_nodes["db-table:EffectRestore"]["categories"]}
        self.assertIn("database_structure", restore_categories)
        self.assertIn("default_seed_data", restore_categories)
        self.assertIn("runtime_persistent_state", restore_categories)
        category_counts = self.catalog["summary"]["database_tables_by_category"]
        self.assertTrue({
            "database_structure", "default_seed_data", "static_game_definition",
            "runtime_persistent_state", "configuration_resource", "legacy_unresolved_resource",
        }.issubset(category_counts))

    def test_unresolved_references_are_separate_from_verified_edges(self) -> None:
        unresolved = self.catalog["unresolved_references"]
        self.assertTrue(unresolved)
        self.assertTrue(any(ref["field"] == "Way/@id" for ref in unresolved))
        self.assertGreater(self.catalog["summary"]["inferred_dependencies"], 0)
        self.assertTrue(any(edge["status"] == "inferred" for edge in self.catalog["dependencies"]))
        self.assertTrue(any(edge["status"] == "verified" for edge in self.catalog["dependencies"]))

    def test_batched_inventory_keeps_cross_batch_map_dependencies_and_casefolds_data_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="darkeden-client-lowercase-data-") as temp:
            install_root = Path(temp) / "install"
            data_root = install_root / "data"
            (data_root / "Map").mkdir(parents=True)
            (data_root / "Info").mkdir()
            (data_root / "Visual").mkdir()
            (data_root / "Info" / "FileDef.inf").write_text(
                "FILE_INFO_ZONE: Data/Info/Zone.inf\n"
                "FILE_SPRITE_TILE: Data/Visual/tile.spk\n", encoding="latin1")
            (data_root / "Info" / "Zone.inf").write_bytes(encode_client_zone_table({
                "format": "darkeden-client-zone-table", "version": 1,
                "entries": [{"id": 72, "name": "test", "property": 0,
                             "music_slayer": 0, "music_vampire": 0,
                             "filename": r"Data\Map\test.map", "info_filename": "",
                             "teen_filename": "", "sounds": [], "safety": 0,
                             "creature_color_set": 0, "minimap_sprite_id": 0,
                             "holy_land": 0, "chat_mask_by_race": 0,
                             "cannot_attack_in_safe": 0, "cannot_use_special_item": 0,
                             "competence_zone": 0, "pk_type": 0}], "trailing_bytes": b""}))
            (data_root / "Visual" / "tile.spk").write_bytes(b"opaque until a viewer requests a sprite")
            (data_root / "Map" / "test.map").write_bytes(encode_client_map({
                "format": "darkeden-client-map", "version": 1,
                "header": {"version": b"=MAP_2000_05_10=", "zone_id": 72, "zone_group_id": 1,
                           "zone_name": b"test", "zone_type": 0, "zone_level": 1,
                           "description": b"", "type_width": 1},
                "tile_file_position": 34, "object_file_position": 40, "width": 1, "height": 1,
                "tiles": [{"x": 0, "y": 0, "sprite_id": 0, "properties": 2, "light": 1}],
                "objects": [], "trailing_bytes": b""}))
            checkpoint = Path(temp) / "staging" / "client-inventory.jsonl"
            catalog = build_resource_catalog(ROOT, install_root, inspect_client_visuals=False,
                                             inventory_checkpoint=checkpoint, inventory_batch_size=1)
            validate_resource_catalog(catalog)

            map_id = "file:client-install:Data/Map/test.map"
            tile_id = "file:client-install:Data/Visual/tile.spk"
            self.assertIn(map_id, catalog["entities"])
            self.assertIn(tile_id, catalog["entities"])
            self.assertTrue(any(edge["from"] == map_id and edge["to"] == tile_id
                                and edge["relation"] == "renders_map_tiles_with_active_pack"
                                and edge["status"] == "verified"
                                for edge in catalog["dependencies"]))
            self.assertEqual("Data/Map/test.map", catalog["entities"][map_id]["source"])
            lines = [json.loads(line) for line in checkpoint.read_text(encoding="utf-8").splitlines()]
            self.assertEqual("header", lines[0]["record_type"])
            batches = [row for row in lines[1:] if row["record_type"] == "batch"]
            self.assertEqual(4, len(batches))
            self.assertTrue(all(row["count"] == 1 for row in batches))
            self.assertNotIn(str(install_root), checkpoint.read_text(encoding="utf-8"))
            self.assertEqual("inferred", batches[-1]["entities"][0]["classification_status"])

            moved_root = Path(temp) / "moved-install"
            import shutil
            shutil.copytree(install_root, moved_root)
            self.assertTrue(resolve_client_path(moved_root, catalog["entities"][tile_id]["source"]).is_file())


if __name__ == "__main__":
    unittest.main()
