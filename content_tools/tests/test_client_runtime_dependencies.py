from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from content_tools.client_dependencies import add_installed_client_dependencies
from content_tools.client_zone import encode_client_zone_table

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "content" / "projects" / "project-mang"


class InstalledClientDependencyTests(unittest.TestCase):
    def test_npc_identity_portrait_and_zone_paths_are_distinct_catalog_edges(self) -> None:
        with tempfile.TemporaryDirectory(prefix="darkeden-client-dependency-test-") as temp:
            root = Path(temp)
            info = root / "Data" / "Info"
            maps = root / "Data" / "Map"
            info.mkdir(parents=True)
            maps.mkdir(parents=True)
            for filename in ("Creature.inf", "CreatureSprite.inf", "NPC.inf"):
                source = PROJECT / "client" / "output" / "Data" / "Info" / filename
                if filename == "CreatureSprite.inf":
                    source = PROJECT / "client" / "reference" / "Data" / "Info" / filename
                (info / filename).write_bytes(source.read_bytes())
            zone_doc = {"format": "darkeden-client-zone-table", "version": 1,
                        "entries": [{"id": 8002, "name": "Mang Hollow", "property": 0,
                                     "music_slayer": 0, "music_vampire": 0,
                                     "filename": r"Data\Map\MangHollow.map",
                                     "info_filename": r"Data\Map\MangHollow.mip", "teen_filename": "",
                                     "sounds": [], "safety": 0, "creature_color_set": 0,
                                     "minimap_sprite_id": 0, "holy_land": 0,
                                     "chat_mask_by_race": 0, "cannot_attack_in_safe": 0,
                                     "cannot_use_special_item": 0, "competence_zone": 0, "pk_type": 0}],
                        "trailing_bytes": b""}
            (info / "Zone.inf").write_bytes(encode_client_zone_table(zone_doc))
            (info / "FileDef.inf").write_text(
                "FILE_INFO_ZONE : Data\\\\Info\\\\Zone.inf\n"
                "FILE_INFO_CREATURE : Data\\\\Info\\\\Creature.inf\n"
                "FILE_INFO_CREATURESPRITE : Data\\\\Info\\\\CreatureSprite.inf\n"
                "FILE_INFO_NPC : Data\\\\Info\\\\NPC.inf\n"
                "FILE_CFRAME_CREATURE : Data\\\\Image\\\\Creature.cfpk\n"
                "FILE_SPRITE_NPCFACE : Data\\\\UI\\\\Spk\\\\NPCFace.spk\n",
                encoding="latin1")
            (maps / "MangHollow.map").write_bytes(b"map fixture")
            (maps / "MangHollow.mip").write_bytes(b"minimap fixture")

            entities = {}
            for relative in ("Data/Info/FileDef.inf", "Data/Info/Zone.inf",
                             "Data/Info/Creature.inf", "Data/Info/CreatureSprite.inf",
                             "Data/Info/NPC.inf", "Data/Map/MangHollow.map",
                             "Data/Map/MangHollow.mip"):
                entities[f"file:client-install:{relative}"] = {
                    "kind": "client_asset", "source": relative}
            frame_relative = "Data/Image/Creature.cfpk"
            frame_id = f"file:client-install:{frame_relative}"
            entities[frame_id] = {"kind": "client_asset", "source": frame_relative,
                                  "visual_model": {"decode_status": "verified",
                                                   "creature_count": 287}}
            face_relative = "Data/UI/Spk/NPCFace.spk"
            entities[f"file:client-install:{face_relative}"] = {
                "kind": "client_asset", "source": face_relative,
                "visual_model": {"decode_status": "verified", "sprite_count": 100}}
            edges: list[dict[str, str]] = []
            unresolved: list[dict[str, str]] = []
            counts = add_installed_client_dependencies(root, entities, edges, unresolved, {"8002"})
            relations = {(edge["from"], edge["to"], edge["relation"])
                         for edge in edges}
            self.assertIn(("client-npc-record:Data/Info/NPC.inf:8002",
                           "client-creature-record:Data/Info/Creature.inf:8002",
                           "shares_npcid_creature_identity"), relations)
            self.assertIn(("client-creature-record:Data/Info/Creature.inf:8002",
                           "client-creature-sprite-record:Data/Info/CreatureSprite.inf:44",
                           "uses_creature_sprite_type"), relations)
            self.assertIn(("client-creature-sprite-record:Data/Info/CreatureSprite.inf:44",
                           "client-creature-frame-record:Data/Image/Creature.cfpk:42",
                           "uses_creature_frame"), relations)
            self.assertIn(("client-npc-record:Data/Info/NPC.inf:8002",
                           "file:client-install:Data/UI/Spk/NPCFace.spk",
                           "uses_npc_portrait_pack"), relations)
            self.assertIn(("client-zone-record:Data/Info/Zone.inf:8002",
                           "db:ZoneInfo:8002", "client_zone_id_matches_server_zone"), relations)
            self.assertIn(("client-zone-record:Data/Info/Zone.inf:8002",
                           "file:client-install:Data/Map/MangHollow.map",
                           "selects_client_zone_map"), relations)
            self.assertEqual(13362, counts["client_creature_records"])
            self.assertEqual(110, counts["client_npc_records"])


if __name__ == "__main__":
    unittest.main()
