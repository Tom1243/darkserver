from __future__ import annotations

import unittest
from pathlib import Path

from content_tools.maps import load_map_resource, load_map_source

ROOT = Path(__file__).resolve().parents[2]


class MapSourceLoadingTests(unittest.TestCase):
    def test_project_mang_map_source_uses_shared_lossless_codec(self):
        path = ROOT / "content/projects/project-mang/maps/source/client/MangHollow.map.json"
        doc = load_map_source(path)
        self.assertEqual(8002, doc["header"]["zone_id"])
        self.assertEqual((64, 64), (doc["width"], doc["height"]))
        self.assertEqual(4096, len(doc["tiles"]))
        self.assertEqual(332, len(doc["objects"]))

    def test_client_map_binary_loads_through_same_shared_codec(self):
        path = ROOT / "content/projects/project-mang/client/output/Data/Map/MangHollow.map"
        doc = load_map_resource(path)
        self.assertEqual(8002, doc["header"]["zone_id"])
        self.assertEqual(332, len(doc["objects"]))


if __name__ == "__main__":
    unittest.main()
