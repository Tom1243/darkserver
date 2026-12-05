import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "dark_studio")]
from content_tools.baseline import digest
from content_tools.resources import build_resource_catalog
from content_tools.sql_content import parse_seed_rows
from content_tools.studio_workspace import (compiled_choices, effective_roots, import_projects,
                                           new_map_project, snapshot, validate_locations)
from content_tools.update_store import compile_checkpoint, export_checkpoint, read_checkpoint
from startup import configure
from PySide6.QtWidgets import QApplication


class WorkspaceTest(unittest.TestCase):
    def test_clean_roots_and_sequential_exports(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            server, client, work = [base / n for n in ("original-server", "original-client", "workspace")]
            (server / "initdb").mkdir(parents=True)
            (server / "data").mkdir()
            seed = server / "initdb/DARKEDEN.sql"
            shutil.copyfile(ROOT / "initdb/DARKEDEN.sql", seed)
            # Equivalent definitions, different Git blob. Baseline is selected by the developer.
            with seed.open("ab") as file:
                file.write(b"\n-- local maintained baseline\n")
            samples = ROOT / "content/projects"
            shutil.copytree(samples / "project-mang/client/reference", client)
            npc = client / "Data/Info/NPC.inf"
            if os.environ.get("DARKEDEN_TEST_ORIGINAL_NPC"):
                shutil.copyfile(os.environ["DARKEDEN_TEST_ORIGINAL_NPC"], npc)
            projects = import_projects(samples, work)
            project = projects / "project-mang"
            recipe = project / "update.json"
            data = json.loads(recipe.read_text())
            data["client_inputs"]["NPC.inf"] = digest(npc)
            recipe.write_text(json.dumps(data))
            self.assertRaises(ValueError, validate_locations, server, client, server / "workspace")
            fid, files = snapshot(server, client, work)
            store = work / "updates" / fid
            vanilla = effective_roots(work, fid, files, "vanilla")
            self.assertFalse((vanilla / "Client/Data/Map/MangHollow.map").exists())
            opts = dict(vanilla_id=fid, vanilla_files=files)
            key, reused = compile_checkpoint(project, vanilla / "Client", store, seed, **opts)
            self.assertFalse(reused)
            self.assertEqual((key, True), compile_checkpoint(project, vanilla / "Client", store, seed, **opts))
            view = effective_roots(work, fid, files, key)
            self.assertTrue((view / "Server/data/manghollow.smp").is_file())
            sql = (view / "Server/initdb/DARKEDEN.sql").read_text()
            self.assertTrue(any("MangKeeper" in row for row in parse_seed_rows(sql, "NPC")))
            self.assertTrue(any(row[0] == 16001 and "SetPosition" in row[-1] for row in parse_seed_rows(sql, "Triggers")))
            map_path = view / "Client/Data/Map/MangHollow.map"
            slug = new_map_project(projects, "Floor edit", view, key, store, map_path)
            second = projects / slug
            source = next((second / "maps/source/client").glob("*.json"))
            doc = json.loads(source.read_text())
            # Use two existing terrain sprites so no new packs are needed.
            tiles = doc["tiles"]
            tile = next(t for t in tiles if t["sprite_id"] != 65535)
            tile["sprite_id"] = next(t["sprite_id"] for t in tiles if t["sprite_id"] not in (65535, tile["sprite_id"]))
            source.write_text(json.dumps(doc))
            key2, _ = compile_checkpoint(second, view / "Client", store, seed, **opts)
            view2 = effective_roots(work, fid, files, key2)
            self.assertNotEqual(digest(map_path), digest(view2 / "Client/Data/Map/MangHollow.map"))
            self.assertEqual(list(compiled_choices(store)), [key2, key])
            self.assertEqual(list(read_checkpoint(store, key2)["update"]["files"]), ["Client/Data/Map/MangHollow.map"])
            catalog = build_resource_catalog(view2 / "Server", view2 / "Client", inspect_client_visuals=False)
            self.assertIn("db:ZoneInfo:8002", catalog["entities"])
            self.assertEqual(catalog["entities"]["db:Triggers:16001"]["trigger_model"]["set_positions"][0]["x"], 34)
            out = base / "export"
            export_checkpoint(store, key, out, sequence=1, vanilla_files=files)
            self.assertTrue(list((out / "Updates").glob("*.zip")))
            target = base / "recipient"
            (target / "data").mkdir(parents=True)
            package = base / "standalone"
            shutil.copytree(out / "Server", package)
            cmd = [sys.executable, str(package / "install.py"), "--server-root", str(target)]
            subprocess.run(cmd, check=True, capture_output=True)
            # Simulated database CLI; SQL contents are checked independently above.
            subprocess.run(cmd + ["--mysql", "true", "--apply"], check=True, capture_output=True)
            self.assertEqual((target / ".darkeden-content-update").read_text(), key)
            self.assertEqual(digest(target / "data/manghollow.smp"), digest(view / "Server/data/manghollow.smp"))
            self.assertEqual(snapshot(server, client, work), (fid, files))
            self.assertEqual(import_projects(samples, work), projects)
            self.assertEqual(json.loads(recipe.read_text()), data)
            settings = base / "settings.json"
            settings.write_text(json.dumps({"studio_locations": list(map(str, (server, client, work)))}))
            from argparse import Namespace
            with patch("startup.QInputDialog.getItem", side_effect=lambda *args: (args[3][0], True)):
                config = configure(settings, samples, Namespace(configure=False))
            self.assertEqual(config.view, view2)
            self.assertIsNone(config.active)
            (store / "checkpoints" / (key + ".json")).unlink()
            with self.assertRaises(FileNotFoundError):
                effective_roots(work, fid, files, key2)
