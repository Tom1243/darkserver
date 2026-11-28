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

    def test_catalog_excludes_account_and_runtime_state_tables(self) -> None:
        tables = {entity.get("table") for entity in self.catalog["entities"].values()}
        self.assertFalse({"Player", "IPBlockInfo", "LogUserInfo", "EffectRestore"} & tables)

    def test_unresolved_references_are_separate_from_verified_edges(self) -> None:
        unresolved = self.catalog["unresolved_references"]
        self.assertTrue(unresolved)
        self.assertTrue(any(ref["field"] == "Way/@id" for ref in unresolved))
        self.assertEqual(0, self.catalog["summary"]["inferred_dependencies"])
        self.assertTrue(all(edge["status"] == "verified" for edge in self.catalog["dependencies"]))


if __name__ == "__main__":
    unittest.main()
