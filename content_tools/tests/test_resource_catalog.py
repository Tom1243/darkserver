from __future__ import annotations

import unittest
import tempfile
import json
from pathlib import Path

from content_tools.maps import (decode_client_map, decode_smp, decode_ssi, encode_client_map,
                                encode_smp, encode_ssi, export_map_source, compile_map_sources,
                                verify_client_map_roundtrips, verify_client_server_collision_pair,
                                MapFormatError)
from content_tools.resources import build_resource_catalog, validate_resource_catalog
from content_tools.client_zone import encode_client_zone_table


ROOT = Path(__file__).resolve().parents[2]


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

    def test_major_resource_relationships_are_indexed(self) -> None:
        relations = {edge["relation"] for edge in self.catalog["dependencies"]}
        self.assertTrue({
            "spawns_monster", "uses_treasure_table", "may_drop_item", "may_apply_option",
            "dialogue_for_npc", "uses_map_asset", "requires_quest", "rewards_item",
            "references_option", "compiled_lua_counterpart", "applies_effect", "portal_targets_zone",
        }.issubset(relations))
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

    def test_server_map_codecs_round_trip_all_seed_maps(self) -> None:
        for path in (ROOT / "data").glob("*.smp"):
            original = path.read_bytes()
            self.assertEqual(original, encode_smp(decode_smp(original)), path.name)
        for path in (ROOT / "data").glob("*.ssi"):
            original = path.read_bytes()
            self.assertEqual(original, encode_ssi(decode_ssi(original)), path.name)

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


if __name__ == "__main__":
    unittest.main()
