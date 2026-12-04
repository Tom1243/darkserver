"""Exercise the quest and dialogue examples against the distributed catalog."""
import json
import os
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from app import mission_flow
from core import dialogue_branches, load_catalog, quest_item_names
from resource_inspector import DynamicDialogueEditorDialog
from content_tools.story_links import catalog_reply_index
from content_tools.text_encoding import decode_legacy_text


class StoryFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.root = Path(__file__).resolve().parents[2]
        cls.catalog = load_catalog(cls.root / "content/catalogs/resource-catalog.json.gz")

    def test_agne_dialogue_reads_four_native_destinations_and_preserves_text(self):
        entity = self.catalog["entities"]["db:Script:7401"]
        branches = dialogue_branches(self.catalog, entity)
        archive = self.root / "localization/English translation checkpoint.zip"
        with zipfile.ZipFile(archive) as pack:
            rows = [row for path in ("English/NPC choices.json", "English/NPC dialogue in progress.json")
                    for row in json.loads(pack.read(path)) if row["script_id"] == 7401]
        self.assertEqual(4, len(rows))
        dialog = DynamicDialogueEditorDialog("Agne", {**entity, "studio_dialogue": {"branches": branches}},
            npc_choices=[], quest_choices=[], script_choices=[("7402", "Conversation"), ("7406", "Goodbye")],
            english_candidates=rows)
        self.assertEqual(decode_legacy_text(entity["data"]["Subject"]), dialog.prompt.toPlainText())
        self.assertEqual("May I see your coats?", dialog.choices.item(1, 1).text())
        result = dialog.result_resource()
        self.assertEqual(entity["data"]["Content"], result["data"]["Content"])
        self.assertEqual([{"ActionType": "Ask", "ScriptID": 7402}, {"ActionType": "Sell"},
                          {"ActionType": "Buy"}, {"ActionType": "Ask", "ScriptID": 7406}],
                         [b["native_action"] for b in result["studio_dialogue"]["branches"]])
        dialog.choices.setCurrentCell(1, 2)
        self.assertIn("583", dialog.trigger_details.text())

    def test_conditional_shop_is_kept_for_inspection(self):
        trigger = {"NPC": "Owner", "TriggerType": "NPC", "Actions": "ActionType : Sell",
                   "Conditions": "ConditionType : AnsweredBy\nScriptID : 11\nAnswerID : 2\nConditionType : IsSlayer"}
        matches = catalog_reply_index({"trigger": {"table": "Triggers", "data": trigger}})
        record, = matches["Owner", "11", 2]
        self.assertNotIn("action", record)
        self.assertEqual(trigger["Conditions"], record["conditions"])

    def test_quest_item_and_mission_sequence(self):
        item = quest_item_names(self.catalog)["53:11"]
        self.assertEqual("Yellow Zimott · 53:11", item)
        nodes = mission_flow("Gather", "Quest giver", "Slayer", item, "Group 10", count=8)
        by_field = {field: (i, parent) for i, (parent, _, field) in enumerate(nodes)}
        for child, parent in (("npc", "title_edit"), ("race", "npc"), ("start_dialogue", "race"),
                              ("target", "start_dialogue"), ("turn_in", "goal"),
                              ("goal", "target"), ("reward_item", "turn_in")):
            self.assertEqual(by_field[parent][0], by_field[child][1])

    def test_switch_after_inspecting_or_editing_a_card(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox
        from app import MainWindow

        window = MainWindow()
        window.show()
        for title in ("Quests", "Dialogue"):
            page = next(window.tabs.widget(i) for i in range(window.tabs.count())
                        if window.tabs.tabText(i) == title)
            window.tabs.setCurrentWidget(page)
            page.listing.setCurrentRow(0)
            self.app.processEvents()
            if title == "Quests":
                with patch.object(QMessageBox, "information") as popup:
                    page.flow.cards[3].click()
                    self.assertTrue(page.step_note.isVisible())
                    popup.assert_not_called()
            page.flow.cards[0].click()
            self.app.processEvents()
            def select_row(row):
                pos = page.listing.visualItemRect(page.listing.item(row)).center()
                QTest.mouseClick(page.listing.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            with patch.object(QMessageBox, "question") as confirm:
                select_row(1)
                confirm.assert_not_called()
            self.assertEqual(1, page.listing.currentRow())
            self.assertIsNone(page.editor)
            page.flow.cards[0].click()
            page.editor.title_edit.setText("Unsaved test title")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
                select_row(0)
            self.assertEqual(1, page.listing.currentRow())
            self.assertEqual("Unsaved test title", page.editor.title_edit.text())
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
                select_row(0)
            self.assertEqual(0, page.listing.currentRow())
            self.assertIsNone(page.editor)
        window.deleteLater()
