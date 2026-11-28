from __future__ import annotations

import unittest
from pathlib import Path

from content_tools.resources import build_resource_catalog, validate_resource_catalog


ROOT = Path(__file__).resolve().parents[2]


class UnifiedResourceCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = build_resource_catalog(ROOT)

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
        self.assertEqual(0, self.catalog["summary"]["inferred_dependencies"])
        self.assertTrue(all(edge["status"] == "verified" for edge in self.catalog["dependencies"]))


if __name__ == "__main__":
    unittest.main()
