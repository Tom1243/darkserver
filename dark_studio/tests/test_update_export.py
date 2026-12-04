import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "dark_studio"))
sys.path.insert(0, str(ROOT))

from app import MainWindow
from content_tools.baseline import digest
from content_tools.maps import decode_client_map
from content_tools.update_store import compile_checkpoint, export_checkpoint, update_chain


class UpdateExportTests(unittest.TestCase):
    def test_saved_npc_and_terrain_reach_native_artifacts(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            project = folder / "projects/mang"
            shutil.copytree(ROOT / "content/projects/project-mang", project)
            client = folder / "base-client"
            shutil.copytree(project / "client/reference", client)
            npc = client / "Data/Info/NPC.inf"
            if os.environ.get("DARKEDEN_TEST_ORIGINAL_NPC"):
                shutil.copyfile(os.environ["DARKEDEN_TEST_ORIGINAL_NPC"], npc)
            else:
                # Exercise the pipeline in CI using the redistributable repository fixture.
                recipe = json.loads((project / "update.json").read_text())
                recipe["client_inputs"]["NPC.inf"] = digest(npc)
                (project / "update.json").write_text(json.dumps(recipe))
            settings = {"compile_client": str(client), "resource_workspace": str(folder / "workspace")}
            options = argparse.Namespace(catalog=str(ROOT / "content/catalogs/resource-catalog.json.gz"),
                                         client_root=None, client_source_root=None, server_root=str(ROOT),
                                         projects_root=str(project.parent))
            store = folder / "workspace/compiled-updates"
            settings_path = folder / "settings.json"
            settings_path.write_text(json.dumps(settings))
            with patch("app.app_settings_path", return_value=settings_path):
                window = MainWindow(options)
                window.compile_saved_project()
                first = window.settings["export_checkpoint"]
                rid, entity = window.project_authored_resources[0]
                window.show_resource(rid, entity)
                panel = window.details_panel
                panel._placement_widgets["x"].setValue(35)
                self.assertTrue(window.save_inline_resource(panel.inline_resource()))
                canvas = window.maps.canvas
                canvas.mode = "terrain"
                tile = next(t for t in canvas.map_doc["tiles"] if (t["x"], t["y"]) == (32, 30))
                canvas.terrain_brush = next(t["sprite_id"] for t in canvas.map_doc["tiles"]
                                            if t["sprite_id"] not in (tile["sprite_id"], 65535))
                canvas._paint_tile(32, 30)
                window.save_map_source()
                window.compile_saved_project()
                key = window.settings["export_checkpoint"]
                self.assertNotEqual(first, key)
                self.assertEqual((key, True), compile_checkpoint(project, client, store))
                out = folder / "export"
                result = export_checkpoint(store, key, out)
                self.assertEqual(13, len(result["files"]))
                self.assertIn("Server/data/manghollow.smp", result["files"])
                native = decode_client_map((out / "Client/Data/Map/MangHollow.map").read_bytes())
                self.assertEqual(canvas.terrain_brush, next(t["sprite_id"] for t in native["tiles"]
                                                            if (t["x"], t["y"]) == (32, 30)))
                sql = (out / "Server/sql/02-npcs.sql").read_text()
                actions = bytes.fromhex(re.search(r"Actions=0x([0-9a-f]+)", sql)[1]).decode()
                self.assertIn("X : 35\nY : 30\nDir : 1\nActionType : InitSimpleQuest", actions)
                self.assertEqual(digest(npc), result["client_inputs"]["NPC.inf"])
                earlier = folder / "earlier"
                export_checkpoint(store, first, earlier)
                self.assertNotEqual(digest(earlier / "Client/Data/Map/MangHollow.map"),
                                    digest(out / "Client/Data/Map/MangHollow.map"))
                # Independent map project explicitly authored against this exact checkpoint.
                second = folder / "second"
                shutil.copytree(project / "maps", second / "maps")
                manifest = {"project_id": "hollow-floor", "project_version": "1",
                            "update_recipe": "update.json", "resources": {
                                "client_map": {"source": "maps/source/client"},
                                "server_maps": {"source": "maps/source/server"}},
                            "dependencies": [{"project_id": result["project"], "version": result["project_version"]}]}
                (second / "studio-project.json").write_text(json.dumps(manifest))
                (second / "update.json").write_text(json.dumps({"version": 1, "base": key,
                    "replace_files": {"Client/Data/Map/MangHollow.map": result["files"]["Client/Data/Map/MangHollow.map"]}}))
                # Use the previously saved terrain variant as the second update's edit.
                original = ROOT / "content/projects/project-mang/maps/source/client/MangHollow.map.json"
                shutil.copyfile(original, second / "maps/source/client/MangHollow.map.json")
                key2, _ = compile_checkpoint(second, client, store)
                chain = update_chain(store, key2)
                self.assertEqual([key, key2], [k for k, _ in chain])
                self.assertEqual(["Client/Data/Map/MangHollow.map"], list(chain[-1][1]["update"]["files"]))
                with self.assertRaises(FileNotFoundError):
                    compile_checkpoint(second, client, folder / "no-predecessor")
                window.deleteLater()
                app.processEvents()
