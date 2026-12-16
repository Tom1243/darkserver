import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "dark_studio")]
from content_tools.baseline import digest
from content_tools.project_update import document
from content_tools.sql_content import parse_seed_rows
from content_tools.studio_workspace import import_projects, new_map_project, effective_roots, snapshot
from content_tools.update_store import compile_checkpoint, export_checkpoint
from content_tools.zone_authoring import edit_zone, foundation_zones
from content_tools.maps import load_map_resource


class ZoneTest(unittest.TestCase):
    def test_zone_chain(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            projects = import_projects(ROOT / "content/projects", work)
            mang = projects / "project-mang"
            client = ROOT / "content/projects/project-mang/client/reference"
            server = work / "server"
            (server / "data").mkdir(parents=True)
            (server / "initdb").mkdir()
            seed = server / "initdb/DARKEDEN.sql"
            shutil.copyfile(ROOT / "initdb/DARKEDEN.sql", seed)
            import json
            recipe = document(mang / "update.json")
            recipe["client_inputs"]["NPC.inf"] = digest(client / "Data/Info/NPC.inf")
            (mang / "update.json").write_text(json.dumps(recipe))
            fid, files = snapshot(server, client, work / "work")
            store = work / "work/updates" / fid
            def view(key):
                return effective_roots(work / "work", fid, files, key)
            def build(project, base):
                return compile_checkpoint(project, base / "Client", store, seed, vanilla_id=fid, vanilla_files=files)[0]
            vanilla = view("vanilla")
            edit_zone(mang, vanilla, zone_id=11, name="Overwrite test", x=32, y=30)
            stock = view(build(mang, vanilla))
            self.assertEqual(foundation_zones(stock)[0][11]["FullName"], "Overwrite test")
            self.assertNotEqual(foundation_zones(vanilla)[0][11]["FullName"], "Overwrite test")
            edit_zone(mang, vanilla, zone_id=8101, name="Test Hollow", x=32, y=30)
            first = build(mang, vanilla)
            base = view(first)
            sql = (base / "Server/initdb/DARKEDEN.sql").read_text()
            npc, = [r for r in parse_seed_rows(sql,"NPC") if "MangKeeper" in r]
            self.assertEqual((npc[1], npc[6]), (8002, 8101))
            self.assertIn("8101", next(r[-1] for r in parse_seed_rows(sql,"Triggers") if r[0]==16001))
            template = base / "Client/Data/Map/MangHollow.map"
            slug = new_map_project(projects, "Summer", base, first, store, template,
                                   zone=dict(name="Summer", zone_id=8102, x=15, y=20, blank=True, width=96, height=80))
            project = projects / slug
            second = view(build(project, base))
            doc = load_map_resource(second / "Client/Data/Map/summer.map")
            self.assertEqual((doc["width"],doc["height"],doc["objects"]), (96,80,[]))
            self.assertEqual(foundation_zones(second)[0][8102]["MonsterList"], "")
            edit_zone(project, base, zone_id=8101, name="Replacement", x=12, y=13)
            key = build(project, base)
            replaced = view(key)
            rows, table = foundation_zones(replaced)
            self.assertEqual(rows[8101]["FullName"], "Replacement")
            self.assertEqual([e["name"] for e in table["entries"] if e["id"]==8101], ["Replacement"])
            export_checkpoint(store, key, work / "export", sequence=2, vanilla_files=files)
            edit_zone(project, base, zone_id=8103, name="Summer", x=12, y=13)
            restored = view(build(project, base))
            rows, table = foundation_zones(restored)
            self.assertEqual(rows[8101]["FullName"], "Test Hollow")
            self.assertEqual([e["name"] for e in table["entries"] if e["id"]==8101], ["Test Hollow"])
            self.assertIn(8103, rows)
            slug = new_map_project(projects, "Winter", base, first, store, template,
                                   zone=dict(name="Winter", zone_id=8104, x=32, y=30))
            copied = view(build(projects / slug, base))
            self.assertTrue(load_map_resource(copied / "Client/Data/Map/winter.map")["objects"])

    def test_studio_zone_settings_and_portal_undo(self):
        from argparse import Namespace
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QDialogButtonBox
        from app import MainWindow
        from zone_editor import ZoneEditor
        from content_tools.maps import encode_client_map, encode_smp, verify_client_server_collision_pair
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            projects = import_projects(ROOT / "content/projects", work)
            server = work / "Server"
            (server / "initdb").mkdir(parents=True)
            shutil.copyfile(ROOT / "initdb/DARKEDEN.sql", server / "initdb/DARKEDEN.sql")
            shutil.copytree(ROOT / "content/projects/project-mang/client/reference", work / "Client")
            opts = Namespace(managed=True, view=work, client_root=work / "Client", server_root=server,
                             workspace=work, foundation="test", key="vanilla", client_source_root=None,
                             projects_root=projects, active="project-mang", catalog=True)
            with patch.object(MainWindow, "_read_settings", return_value={}):
                window = MainWindow(opts)
            window.show()
            app.processEvents()
            self.assertTrue(window.maps.zone_button.isEnabled())
            canvas = window.maps.canvas
            def choose(editor):
                editor.zid.setValue(11)
                self.assertIn("#ff7777", editor.warning.styleSheet())
                self.assertTrue(editor.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).isEnabled())
                editor.zid.setValue(8123)
                editor.x.setValue(32)
                editor.y.setValue(30)
                editor.warp.click()
                self.assertEqual(app.clipboard().text(), "*warp 8123 32 30")
                return True
            with patch.object(ZoneEditor, "exec", choose):
                window.maps.zone_button.click()
            self.assertEqual(canvas.map_doc["header"]["zone_id"], 8123)
            target = dict(zone_id=11, x=33, y=32)
            with patch("zone_editor.portal_target", return_value=target):
                canvas.portal_requested.emit(32, 30)
            index = 30*64+32
            self.assertEqual(canvas.paired_collision_doc["cells"][index]["portal"]["targets"], [target])
            verify_client_server_collision_pair(encode_client_map(canvas.map_doc), encode_smp(canvas.paired_collision_doc))
            window.undo_stack.undo()
            self.assertNotIn("portal", canvas.paired_collision_doc["cells"][index])
            window.undo_stack.redo()
            window.save_map_source()
            self.assertTrue(window.undo_stack.isClean())
            window.close()
            saved = load_map_resource(projects / "project-mang/maps/source/server/MangHollow.smp.json")
            self.assertEqual(saved["cells"][index]["portal"]["targets"], [target])

    def test_ordinary_portals_preserve_movement_bits_and_protect_special_portals(self):
        from content_tools.zone_authoring import set_portal
        client = dict(width=1, height=1, header=dict(zone_id=8), tiles=[dict(properties=2)])
        cell = dict(flags=2)
        server = dict(cells=[cell])
        set_portal(client, server, 0, 0, dict(zone_id=1, x=4, y=5))
        self.assertEqual(cell["flags"], 130)
        set_portal(client, server, 0, 0, None)
        self.assertEqual(cell, dict(flags=2))
        self.assertEqual(client["tiles"][0]["properties"], 2)
        cell["portal"] = dict(type=3, targets=[])
        with self.assertRaises(ValueError):
            set_portal(client, server, 0, 0, None)
        self.assertIn("portal", cell)
