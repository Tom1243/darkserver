from __future__ import annotations

import os
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (QApplication, QLabel, QMainWindow, QTextEdit, QTabWidget,
                               QTreeWidget, QMessageBox)
from PySide6.QtCore import Qt

from app import CatalogPage, MainWindow
from core import discover_projects
from content_tools.visual import encode_offset_index, encode_sprite_pack
from resource_inspector import (ProjectResourceDialog, ResourceDetailsPanel,
                                MissionQuestEditorDialog, DynamicDialogueEditorDialog)


class ResourceInspectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_edit_english_choices_without_translating_unchanged_source(self):
        raw = "안녕".encode("cp949").decode("latin1")
        data = {"ScriptID": 101, "Subject": raw, "Content": f" {raw} **{raw}"}
        dialog = DynamicDialogueEditorDialog("Greeting", {"data": data},
            npc_choices=[], quest_choices=[], english_candidates=[
                {"dialogue_index": 0, "source": "안녕", "english": "Hello"},
                {"choice_index": 0, "source": "안녕", "english": "Hi"},
                {"choice_index": 1, "source": "different", "english": "Wrong reply"}])
        self.assertEqual("Hello", dialog.prompt.toPlainText())
        self.assertEqual("Hi", dialog.choices.item(0, 1).text())
        self.assertEqual("안녕", dialog.choices.item(1, 1).text())
        self.assertEqual(data["Content"], dialog.result_resource()["data"]["Content"])
        dialog.choices.item(0, 1).setText("Welcome")
        result = dialog.result_resource()["data"]
        self.assertEqual(raw, result["Subject"])
        self.assertEqual("Welcome**" + raw, result["Content"])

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

    def test_catalog_browser_defers_indexing_until_its_tab_is_opened(self):
        catalog = {"entities": {"db:NPC:8002": {"kind": "npc", "data": {"NPCID": 8002,
                    "Name": "MangKeeper"}}}, "dependencies": []}
        page = CatalogPage("NPCs", catalog, defer_load=True)
        self.assertEqual(0, page.listing.count())
        self.assertEqual([], page._search_rows)
        page.ensure_loaded()
        self.assertEqual(1, page.listing.count())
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
        window.projects = discover_projects(Path(__file__).resolve().parents[2] / "content/projects")
        window.details_panel.set_projects(window.projects)
        window.inspector = QTextEdit()
        window.inspector_tabs = QTabWidget()
        window.inspector_tabs.addTab(window.details_panel, "Properties")
        window.inspector_tabs.addTab(window.inspector, "Advanced JSON")
        window.dependencies = QTreeWidget()
        window.validation = QTextEdit()
        window.maps = SimpleNamespace(canvas=SimpleNamespace(paired_collision_doc=None))
        window.tabs = QTabWidget()
        rid = "project-resource:project-mang:npc:mangkeeper"
        entity = {"kind": "npc", "table": "NPC", "data": {"NPCID": 8002, "Name": "MangKeeper",
                  "SpriteType": 44, "Race": 4, "MainColor": 1, "SubColor": 1},
                  "_studio_resource": {"project_id": "project-mang", "project_name": "Project Mang",
                     "resource_id": rid,
                     "source_path": "studio/source/resources.json", "appearance_source_id": 8002,
                     "placement": {"zone_id": 8002, "x": 34, "y": 30, "direction": 1}}}
        window.authored_resource_by_id = {rid: entity}
        context = {"kind": "npc", "resource_id": rid, "npc_id": 8002, "name": "MangKeeper",
                   "position": {"zone_id": 8002, "x": 34, "y": 30, "direction": 1}}
        with patch("app.resolve_creature_animation_directions", side_effect=ValueError("missing pack")) as lookup:
            window.show_map_selection(context)
            lookup.assert_called_once_with(window.catalog, window.resource_roots, 108)
        self.assertEqual(rid, window.current_resource_id)
        self.assertEqual("npc", window._current_resource_kind)
        self.assertEqual(entity["data"]["Name"], window.current_resource_entity["data"]["Name"])
        self.assertTrue(window.details_panel.edit_button.isEnabled())
        self.assertTrue(window.details_panel.duplicate_button.isEnabled())
        self.assertIn("map scene", window.validation.toPlainText())
        self.assertTrue(any("Zone 8002" in label.text()
                            for label in window.details_panel.findChildren(QLabel)))
        window.details_panel._inline_widgets["Name"].setText("Draft Keeper")
        with patch("app.QMessageBox.question", side_effect=AssertionError("selection changes must not prompt")):
            window.show_map_selection({"kind": "tile", "x": 2, "y": 3})
            self.assertIn(rid, window.pending_project_edits)
            window.show_map_selection(context)
        self.assertEqual("Draft Keeper", window.details_panel._inline_widgets["Name"].text())
        self.assertTrue(window.details_panel.has_inline_changes())
        moved = {**context, "position": {"zone_id": 8002, "x": 36, "y": 31, "direction": 1}}
        with patch("app.QMessageBox.question", side_effect=AssertionError("same-map movement must not prompt")):
            window.show_map_selection(moved)
        self.assertEqual(36, window.pending_project_edits[rid]["placement"]["x"])
        self.assertEqual(31, window.pending_project_edits[rid]["placement"]["y"])
        self.assertEqual(36, window.details_panel._placement_widgets["x"].value())

    def test_map_departure_cancel_keeps_project_draft_pending(self):
        window = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(window)
        window.pending_project_edits = {"project-resource:p:npc:one": {"data": {"Name": "Draft"}}}
        window.details_panel = ResourceDetailsPanel()
        with patch("app.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(window._confirm_pending_project_changes())
        self.assertIn("project-resource:p:npc:one", window.pending_project_edits)

    def test_first_map_load_does_not_require_an_existing_map_path(self):
        window = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(window)
        self.assertFalse(window._requires_map_change_confirmation(Path("MangHollow.map.json")))
        window.current_map_path = Path("MangHollow.map.json")
        self.assertFalse(window._requires_map_change_confirmation(Path("MangHollow.map.json")))
        self.assertTrue(window._requires_map_change_confirmation(Path("SlayerPK.map.json")))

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

    def test_inline_project_npc_controls_edit_and_save_race_and_facing(self):
        directions = []
        for direction in range(8):
            available = direction in (1, 4)
            directions.append({"direction": direction,
                "availability": "available" if available else "missing",
                "available_components": 1 if available else 0, "component_count": 1,
                "components": ([{"sprite_type": 40, "frames": []}] if available else []),
                "issues": [] if available else ["no native frame"]})
        panel = ResourceDetailsPanel()
        panel.set_content("MangKeeper", "NPC", [],
            {"actions": [{"action": 0, "directions": directions}],
             "sprite_pack": "/unused", "index": "/unused"})
        entity = {"kind": "npc", "table": "NPC", "data": {
                "NPCID": 8002, "Name": "MangKeeper", "SpriteType": 44,
                "Race": 4, "MainColor": 1, "SubColor": 1, "ClanType": 0,
                "ZoneID": 8002, "ShowInMinimap": 1, "Description": "Keeper"},
            "_studio_resource": {"project_id": "project-mang", "resource_id": "project-resource:project-mang:npc:mangkeeper",
                "appearance_source_id": 8002, "placement": {"zone_id": 8002, "x": 34, "y": 30, "direction": 1}}}
        panel.set_inline_resource(entity, placement=entity["_studio_resource"]["placement"])
        self.assertFalse(panel.inline_group.isHidden())
        self.assertIsNotNone(panel._inline_widgets["Name"])
        panel._inline_widgets["Name"].setText("Keeper Edited")
        panel._inline_widgets["Race"].setCurrentIndex(1)
        panel._inline_widgets["ClanType"].setValue(12)
        panel._placement_widgets["direction"].setCurrentIndex(
            panel._placement_widgets["direction"].findData(2))
        self.assertEqual(2, panel.direction_select.currentData(),
                         "saved facing should drive the animation preview direction")
        edited = panel.inline_resource()
        self.assertEqual("Keeper Edited", edited["data"]["Name"])
        self.assertEqual(1, edited["data"]["Race"])
        self.assertEqual(12, edited["data"]["ClanType"])
        self.assertEqual(2, edited["placement"]["direction"])
        self.assertTrue(panel.has_inline_changes())
        saved = []
        panel.inline_save_requested.connect(saved.append)
        panel.inline_save_button.click()
        self.assertEqual(edited["placement"]["direction"], saved[0]["placement"]["direction"])
        panel.discard_inline_edits()
        self.assertFalse(panel.has_inline_changes())
        self.assertEqual("MangKeeper", panel.inline_resource()["data"]["Name"])

    def test_inline_save_persists_only_to_project_authored_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            source = root / "studio/source/resources.json"
            source.parent.mkdir(parents=True)
            resource_id = "project-resource:fixture:npc:one"
            source.write_text(json.dumps({"format": "darkeden-studio-project-resources", "version": 1,
                "resources": [{"resource_id": resource_id, "kind": "npc", "table": "NPC",
                    "data": {"NPCID": 10, "Name": "Before", "Race": 4},
                    "placement": {"zone_id": 8, "x": 2, "y": 3, "direction": 1}}]}), encoding="utf-8")
            project = {"project_id": "fixture", "name": "Fixture", "project_root": root,
                       "resolved_resources": {"studio_resources": source}}
            entity = {"resource_id": resource_id, "kind": "npc", "table": "NPC",
                "data": {"NPCID": 10, "Name": "Before", "Race": 4},
                "_studio_resource": {"project_id": "fixture", "resource_id": resource_id,
                    "source_path": "studio/source/resources.json", "placement": {"zone_id": 8, "x": 2, "y": 3, "direction": 1}}}
            edited = {**entity, "data": {"NPCID": 10, "Name": "After", "Race": 1},
                      "placement": {"zone_id": 8, "x": 2, "y": 3, "direction": 6}}
            window = MainWindow.__new__(MainWindow)
            QMainWindow.__init__(window)
            window.catalog = {"entities": {}, "dependencies": []}
            window.projects = [project]
            window.project_authored_resources = [(resource_id, entity)]
            window.tabs = QTabWidget()
            window.maps = SimpleNamespace(canvas=SimpleNamespace(map_doc=None))
            window.validation = QTextEdit()
            window.build_output = QTextEdit()
            window.current_resource_id = resource_id

            self.assertTrue(window._persist_inline_resource(edited))
            persisted = json.loads(source.read_text(encoding="utf-8"))["resources"][0]
            self.assertEqual("After", persisted["data"]["Name"])
            self.assertEqual(1, persisted["data"]["Race"])
            self.assertEqual(6, persisted["placement"]["direction"])
            self.assertIn("stock resources", window.validation.toPlainText())

    def test_overlay_evidence_does_not_mark_project_npc_dirty_but_dragged_position_does(self):
        panel = ResourceDetailsPanel()
        entity = {"kind": "npc", "table": "NPC", "data": {"NPCID": 8002, "Name": "MangKeeper",
                    "Race": 4, "ZoneID": 8002},
            "_studio_resource": {"project_id": "project-mang", "resource_id": "project-resource:project-mang:npc:mangkeeper",
                "placement": {"zone_id": 8002, "x": 34, "y": 30, "direction": 1}}}
        display_position = {"zone_id": 8002, "x": 34, "y": 30, "direction": 1,
                            "evidence": "project-authored map placement"}
        panel.set_inline_resource(entity, placement=display_position)
        self.assertFalse(panel.has_inline_changes())
        moved = {"zone_id": 8002, "x": 35, "y": 30, "direction": 1,
                 "evidence": "dragged in Studio"}
        panel.set_inline_resource(entity, placement=moved)
        self.assertTrue(panel.has_inline_changes())
        self.assertEqual(35, panel.inline_resource()["placement"]["x"])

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

    def test_native_quest_editor_preserves_runtime_fields_and_separates_presentation(self):
        source = {"kind": "quest", "table": "MonsterKillQuestInfo", "data": {
            "QuestID": 109, "NPC": "MangKeeper", "TargetSType": 249, "IsChief": 0,
            "Goal": 5, "TimeLimitSec": 3600, "Race": 1, "MinGrade": 1,
            "MaxGrade": 255, "RewardClass": 109, "EventQuest": 0, "QuestLevel": 0,
            "CustomSourceField": "keep"}, "quest_model": {"format": "database_mission_quest",
            "identity": {"id": 109}, "objectives": [{"type": "kill_monster", "target_sprite_type": 249, "count": 5}]}}
        dialog = MissionQuestEditorDialog("Edit mission", source,
            npc_choices=[("MangKeeper", "MangKeeper (NPC 8002)")],
            monster_choices=[("249", "SType 249 · Mang (MType 13361)")], item_choices=[])
        dialog.title_edit.setText("Mang Hunt")
        dialog.description_edit.setPlainText("Defeat five Mangs.")
        dialog.goal.setValue(5)
        result = dialog.result_resource()
        self.assertEqual(109, result["data"]["QuestID"])
        self.assertEqual(249, result["data"]["TargetSType"])
        self.assertEqual(1, result["data"]["Race"])
        self.assertEqual("keep", result["data"]["CustomSourceField"])
        self.assertEqual("Mang Hunt", result["presentation"]["title"])
        self.assertEqual("MangKeeper", result["data"]["NPC"])
        self.assertEqual("Mang Hunt", result["quest_model"]["name"])

    def test_quest_editor_respects_meet_npc_and_minigame_table_columns(self):
        meet = {"kind": "quest", "table": "MeetNPCQuestInfo", "data": {
            "QuestID": 12, "NPC": "Guide", "TargetNPCID": 108, "SecondNPCID": 0,
            "TimeLimitSec": 600, "Race": 0, "MinGrade": 1, "MaxGrade": 255,
            "RewardClass": 12, "EventQuest": 0, "QuestLevel": 0}}
        meet_dialog = MissionQuestEditorDialog("Meet NPC", meet,
            npc_choices=[("Guide", "Guide (NPC 1)")], monster_choices=[], item_choices=[],
            npc_id_choices=[("108", "Smairovich · NPC 108")])
        meet_result = meet_dialog.result_resource()
        self.assertEqual(108, meet_result["data"]["TargetNPCID"])
        self.assertNotIn("Goal", meet_result["data"])
        self.assertEqual("meet_npc", meet_result["quest_model"]["objectives"][0]["type"])

        game = {"kind": "quest", "table": "MiniGameQuestInfo", "data": {
            "QuestID": 13, "NPC": "Guide", "GameType": 3, "TimeLimitSec": 600,
            "Race": 0, "MinGrade": 1, "MaxGrade": 255, "RewardClass": 13,
            "EventQuest": 0, "QuestLevel": 0}}
        game_dialog = MissionQuestEditorDialog("Mini-game", game,
            npc_choices=[("Guide", "Guide (NPC 1)")], monster_choices=[], item_choices=[])
        game_result = game_dialog.result_resource()
        self.assertEqual(3, game_result["data"]["GameType"])
        self.assertNotIn("Goal", game_result["data"])

    def test_dynamic_dialogue_editor_writes_native_script_and_answeredby_branch_metadata(self):
        source = {"kind": "dialogue", "table": "Script", "data": {
            "ScriptID": 16001, "OwnerID": "MangKeeper", "Subject": "Welcome.\nChoose a path.",
            "Content": "Show me the Mang quests.**Claim my completed quest reward."}}
        dialog = DynamicDialogueEditorDialog("Edit MangKeeper dialogue", source,
            npc_choices=[("MangKeeper", "MangKeeper (NPC 8002)")],
            quest_choices=[("109", "Mang Hunt")], script_choices=[("16001", "Script 16001")],
            english_candidates=["Welcome to Mang Hollow."])
        self.assertEqual(2, dialog.choices.rowCount())
        self.assertIn("137-byte row alignment", dialog.preview_format.text())
        self.assertIn("Welcome to Mang Hollow", dialog.translation.text())
        action = dialog.choices.cellWidget(0, 2)
        action.setCurrentText("SelectQuest")
        result = dialog.result_resource()
        self.assertEqual("MangKeeper", result["data"]["OwnerID"])
        self.assertEqual("Show me the Mang quests.**Claim my completed quest reward.", result["data"]["Content"])
        self.assertEqual("npc_eligible_quests", result["studio_dialogue"]["branches"][0]["target"])
        self.assertEqual(1, result["studio_dialogue"]["branches"][0]["answer_id"])
        self.assertEqual({"ConditionType": "AnsweredBy", "ScriptID": 16001, "AnswerID": 1},
                         result["studio_dialogue"]["branches"][0]["native_condition"])
        self.assertEqual({"ActionType": "SelectQuest"},
                         result["studio_dialogue"]["branches"][0]["native_action"])

    def test_dynamic_dialogue_editor_enforces_native_fifteen_choice_limit(self):
        dialog = DynamicDialogueEditorDialog("Create dialogue", {"kind": "dialogue", "table": "Script",
            "data": {"ScriptID": 1, "OwnerID": "", "Subject": "", "Content": ""}},
            npc_choices=[], quest_choices=[])
        for _ in range(16): dialog._add_row("Choice")
        self.assertEqual(15, dialog.choices.rowCount())

    def test_ask_dynamic_requires_an_explicit_valid_script_target(self):
        dialog = DynamicDialogueEditorDialog("Create dialogue", {"kind": "dialogue", "table": "Script",
            "data": {"ScriptID": 10, "OwnerID": "NPC", "Subject": "Prompt", "Content": "Continue"}},
            npc_choices=[], quest_choices=[], script_choices=[("16001", "MangKeeper greeting")])
        dialog.choices.cellWidget(0, 2).setCurrentText("AskDynamic")
        with self.assertRaisesRegex(ValueError, "select a valid ScriptID"):
            dialog.result_resource()
        dialog.choices.cellWidget(0, 3).setCurrentIndex(1)
        result = dialog.result_resource()
        self.assertEqual(16001, result["studio_dialogue"]["branches"][0]["native_action"]["ScriptID"])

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
