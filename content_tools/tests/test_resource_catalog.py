from __future__ import annotations

import unittest
from pathlib import Path

from content_tools.resources import build_resource_catalog, validate_resource_catalog


ROOT = Path(__file__).resolve().parents[2]


class UnifiedResourceCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        client_root = ROOT.parent / "darkclient"
        cls.catalog = build_resource_catalog(ROOT, client_root if client_root.is_dir() else None)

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
            "references_option", "compiled_lua_counterpart", "applies_effect",
        }.issubset(relations))
        self.assertGreater(self.catalog["summary"]["entities_by_kind"]["quest_definition"], 0)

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
