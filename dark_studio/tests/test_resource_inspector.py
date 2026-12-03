from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from app import CatalogPage
from content_tools.visual import encode_offset_index, encode_sprite_pack
from resource_inspector import ResourceDetailsPanel


class ResourceInspectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_facing_directions_remain_selectable_with_availability(self):
        directions = []
        for direction in range(8):
            available = direction in (0, 4)
            directions.append({"direction": direction,
                               "availability": "available" if available else "missing",
                               "available_components": 1 if available else 0,
                               "component_count": 1,
                               "components": ([{"sprite_type": 40, "frames": [
                                   {"sprite_id": direction, "x_offset": 0, "y_offset": 0}]}]
                                              if available else []),
                               "issues": [] if available else ["no native frame"]})
        model = {"actions": [{"action": 0, "directions": directions}],
                 "sprite_pack": "/not/read/by/this/test", "index": "/not/read/by/this/test"}
        panel = ResourceDetailsPanel()
        panel.set_content("Test creature", "Appearance test", [("Identity", 7)], model)

        self.assertFalse(panel.direction_group.isHidden())
        self.assertEqual(8, panel.direction_select.count())
        self.assertIn("Available", panel.direction_select.itemText(0))
        self.assertIn("Missing", panel.direction_select.itemText(1))
        panel.direction_select.setCurrentIndex(1)
        self.assertTrue(panel.mirror_button.isEnabled())
        panel.direction_select.setCurrentIndex(7)
        self.assertEqual(7, panel.direction_select.currentData())
        self.assertIn("Native missing", panel.direction_status.text())

    def test_resource_search_reports_matches_and_keeps_identity_searchable(self):
        catalog = {"entities": {
            "db:NPC:8002": {"kind": "npc", "data": {"NPCID": 8002, "Name": "MangKeeper"}},
            "db:NPC:108": {"kind": "npc", "data": {"NPCID": 108, "Name": "Smairovich"}}},
            "dependencies": []}
        page = CatalogPage("NPCs", catalog)
        self.assertIn("2 resources", page.result_count.text())
        page.search.setText("8002")
        self.assertIn("1 resources", page.result_count.text())
        self.assertEqual("db:NPC:8002", page.listing.item(0).data(Qt.ItemDataRole.UserRole))

    def test_mirrored_direction_preview_uses_reflected_anchor_and_keeps_frame_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            pack, index = Path(temp) / "Creature.ispk", Path(temp) / "Creature.ispki"
            pack.write_bytes(encode_sprite_pack({"format": "darkeden-ispk", "version": 1,
                "pixel_encoding": "indexed", "sprites": [{"id": 0, "width": 3, "height": 1,
                "rows": [[1, 0, 0, 1, 0xF800]]}], "trailing_bytes": b""}))
            index.write_bytes(encode_offset_index({"format": "darkeden-ispki", "version": 1,
                "offsets": [2], "trailing_bytes": b""}))
            directions = []
            for direction in range(8):
                frames = ([{"frame_id": 5, "sprite_type": 40, "sprite_id": 0,
                            "x_offset": 2, "y_offset": -7}] if direction == 0 else [])
                directions.append({"direction": direction,
                    "availability": "available" if frames else "missing",
                    "available_components": int(bool(frames)), "component_count": 1,
                    "components": [{"sprite_type": 40, "frames": frames}], "issues": []})
            panel = ResourceDetailsPanel()
            panel.set_content("Test creature", "Appearance test", [],
                {"actions": [{"action": 0, "directions": directions}],
                 "sprite_pack": pack, "index": index})
            panel.direction_select.setCurrentIndex(1)
            panel._create_mirror_draft()

            frame = panel._mirrored_draft["components"][0]["frames"][0]
            self.assertEqual((-5, -7), (frame["x_offset"], frame["y_offset"]))
            self.assertEqual((5, 40, 0), (frame["frame_id"], frame["sprite_type"], frame["sprite_id"]))
            self.assertFalse(panel.preview.pixmap().isNull())
            self.assertIn("does not alter", panel.direction_status.text())


if __name__ == "__main__":
    unittest.main()
