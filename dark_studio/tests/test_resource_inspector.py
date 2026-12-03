from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QTextEdit, QTabWidget, QTreeWidget
from PySide6.QtCore import Qt

from app import CatalogPage, MainWindow
from content_tools.visual import encode_offset_index, encode_sprite_pack
from resource_inspector import ProjectResourceDialog, ResourceDetailsPanel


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

    def test_project_owned_resources_appear_with_provenance_and_can_be_selected(self):
        rid = "project-resource:project-mang:npc:mangkeeper"
        entity = {"kind": "npc", "table": "NPC", "data": {"NPCID": 8002, "Name": "MangKeeper"},
                  "_studio_resource": {"project_name": "Project Mang", "project_id": "project-mang"}}
        page = CatalogPage("NPCs", {"entities": {}, "dependencies": []}, [(rid, entity)])
        page.search.setText("MangKeeper")
        self.assertEqual(1, page.listing.count())
        self.assertEqual(rid, page.listing.item(0).data(Qt.ItemDataRole.UserRole))
        self.assertIn("Project: Project Mang", page.listing.item(0).text())
        selected = []
        page.resource_selected.connect(lambda resource_id, value: selected.append((resource_id, value)))
        page.listing.setCurrentRow(0)
        self.assertEqual(rid, selected[-1][0])
        self.assertEqual("MangKeeper", selected[-1][1]["data"]["Name"])

    def test_map_npc_and_browser_use_the_same_synchronized_resource_editor_state(self):
        window = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(window)
        window.catalog = {"entities": {}, "dependencies": []}
        window.resource_roots = {}
        window.details_panel = ResourceDetailsPanel()
        window.details_panel.set_projects([{"project_id": "project-mang", "name": "Project Mang",
                                             "resolved_resources": {"studio_resources": Path("resources.json")}}])
        window.inspector = QTextEdit()
        window.inspector_tabs = QTabWidget()
        window.inspector_tabs.addTab(window.details_panel, "Properties")
        window.inspector_tabs.addTab(window.inspector, "Advanced JSON")
        window.dependencies = QTreeWidget()
        window.validation = QTextEdit()
        window.tabs = QTabWidget()
        rid = "project-resource:project-mang:npc:mangkeeper"
        entity = {"kind": "npc", "table": "NPC", "data": {"NPCID": 8002, "Name": "MangKeeper",
                  "SpriteType": 44, "Race": 4, "MainColor": 1, "SubColor": 1},
                  "_studio_resource": {"project_id": "project-mang", "project_name": "Project Mang",
                     "source_path": "studio/source/resources.json", "appearance_source_id": 8002}}
        window.authored_resource_by_id = {rid: entity}
        context = {"kind": "npc", "resource_id": rid, "npc_id": 8002, "name": "MangKeeper",
                   "position": {"zone_id": 8002, "x": 34, "y": 30, "direction": 1}}
        window.show_map_selection(context)
        self.assertEqual(rid, window.current_resource_id)
        self.assertEqual("npc", window._current_resource_kind)
        self.assertEqual(entity["data"]["Name"], window.current_resource_entity["data"]["Name"])
        self.assertTrue(window.details_panel.edit_button.isEnabled())
        self.assertTrue(window.details_panel.duplicate_button.isEnabled())
        self.assertIn("map scene", window.validation.toPlainText())
        self.assertTrue(any("Zone 8002" in label.text()
                            for label in window.details_panel.findChildren(QLabel)))

    def test_project_npc_form_edits_typed_fields_and_keeps_original_untouched(self):
        original = {"kind": "npc", "table": "NPC", "data": {"NPCID": 9001, "Name": "New NPC",
                    "SpriteType": 44, "Race": 4, "MainColor": 1, "SubColor": 2, "ClanType": 0,
                    "ZoneID": 8002, "ShowInMinimap": 1, "Description": "Test"}}
        dialog = ProjectResourceDialog("Edit NPC", original, kind="npc",
            npc_choices=[(108, "Smairovich")], placement={"zone_id": 8002, "x": 34, "y": 30, "direction": 1},
            appearance_source_id=108)
        dialog._widgets[("data", "Name")].setText("Project Guide")
        dialog._widgets[("data", "Race")].setCurrentIndex(1)
        dialog._widgets[("data", "ClanType")].setValue(3)
        dialog.placement_widgets["direction"].setValue(2)
        result = dialog.result_resource()
        self.assertEqual("Project Guide", result["data"]["Name"])
        self.assertEqual(1, result["data"]["Race"])
        self.assertEqual(3, result["data"]["ClanType"])
        self.assertEqual(108, result["appearance_source_id"])
        self.assertEqual(2, result["placement"]["direction"])
        self.assertEqual("New NPC", original["data"]["Name"])

    def test_quest_and_dialogue_models_use_labeled_fields_and_segment_lines(self):
        entity = {"kind": "dialogue", "table": "Script", "data": {"ScriptID": "16001"},
            "dialogue_model": {"script_id": 16001, "owner": "MangKeeper",
                "subject_segments": ["Quest"], "content_segments": ["First line", "Second line"],
                "separator": "**", "source_status": "seed"}}
        dialog = ProjectResourceDialog("Edit dialogue", entity, kind="dialogue", npc_choices=[])
        self.assertIn(("model", "dialogue_model.content_segments"), dialog._widgets)
        content = dialog._widgets[("model", "dialogue_model.content_segments")]
        content.setPlainText("First line\nSecond line\nThird line")
        result = dialog.result_resource()
        self.assertEqual(["First line", "Second line", "Third line"],
                         result["dialogue_model"]["content_segments"])
        self.assertEqual("seed", result["dialogue_model"]["source_status"])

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
