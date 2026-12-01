import unittest

from content_tools.catalog_compare import compare_catalogs


class CatalogComparisonTests(unittest.TestCase):
    def test_detects_edge_metadata_and_provenance_changes(self):
        before = {
            "entities": {"a": {"kind": "npc", "source": "old.csv"},
                         "b": {"kind": "resource", "source": "pack-a"}},
            "dependencies": [{"from": "a", "to": "b", "relation": "uses",
                              "status": "inferred", "condition": "race:vampire",
                              "evidence": "old", "occurrences": 1}],
            "unresolved_references": [],
        }
        after = {
            "entities": {"a": {"kind": "npc", "source": "new.csv"},
                         "b": {"kind": "resource", "source": "pack-b"}},
            "dependencies": [{"from": "a", "to": "b", "relation": "uses",
                              "status": "verified", "condition": "race:all",
                              "evidence": "new", "occurrences": 2}],
            "unresolved_references": [],
        }
        report = compare_catalogs(before, after)
        self.assertEqual(len(report["edges_changed"]), 1)
        self.assertTrue(report["edges_changed"][0]["endpoint_provenance_changed"])
        self.assertEqual(report["edges_added"], [])
        self.assertEqual(report["edges_removed"], [])

    def test_disappearing_unresolved_is_not_called_resolved_without_exact_verified_edge(self):
        before = {"entities": {"npc": {"kind": "npc", "source": "NPC.inf"}},
                  "dependencies": [],
                  "unresolved_references": [{"source": "npc", "reference": "108",
                                              "field": "Creature", "reason": "missing"}]}
        after = {"entities": {"npc": {"kind": "npc", "source": "NPC.inf"}},
                 "dependencies": [], "unresolved_references": []}
        report = compare_catalogs(before, after)
        self.assertEqual(report["unresolved_resolved_with_verified_edge"], [])
        self.assertEqual(len(report["unresolved_disappeared_unconfirmed"]), 1)

    def test_exact_verified_target_confirms_reference_resolution(self):
        before = {"entities": {}, "dependencies": [],
                  "unresolved_references": [{"source": "npc", "reference": "108",
                                              "field": "Creature", "reason": "missing"}]}
        after = {"entities": {"record:108": {"kind": "client_definition_record",
                                                "source": "Creature.inf", "record_id": "108"}},
                 "dependencies": [{"from": "npc", "to": "record:108", "relation": "links",
                                   "status": "verified"}], "unresolved_references": []}
        report = compare_catalogs(before, after)
        self.assertEqual(len(report["unresolved_resolved_with_verified_edge"]), 1)
        self.assertEqual(report["unresolved_disappeared_unconfirmed"], [])


if __name__ == "__main__":
    unittest.main()
