from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from content_tools.client_zone import (ClientZoneFormatError, compile_client_zone_source,
                                       decode_client_zone_table, encode_client_zone_table,
                                       export_client_zone_source)


class ClientZoneTableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = {"format": "darkeden-client-zone-table", "version": 1,
                    "entries": [{"id": 8002, "name": "Project Mang", "property": 1,
                                 "music_slayer": 0xFFFF, "music_vampire": 0xFFFF,
                                 "filename": r"Data\Map\project_mang.map",
                                 "info_filename": "", "teen_filename": "", "sounds": [1, 2],
                                 "safety": 0, "creature_color_set": 0xFFFF,
                                 "minimap_sprite_id": 99, "holy_land": 0,
                                 "chat_mask_by_race": 1, "cannot_attack_in_safe": 0,
                                 "cannot_use_special_item": 0, "competence_zone": 0, "pk_type": 0}],
                    "trailing_bytes": b"future"}

    def test_binary_and_json_sources_round_trip_with_legacy_byte_fields(self) -> None:
        raw = encode_client_zone_table(self.doc)
        self.assertEqual(raw, encode_client_zone_table(decode_client_zone_table(raw)))
        with tempfile.TemporaryDirectory(prefix="darkeden-client-zone-") as temp:
            root = Path(temp)
            binary = root / "Zone.inf"
            source = root / "source.json"
            output = root / "build" / "Zone.inf"
            binary.write_bytes(raw)
            export_client_zone_source(binary, source)
            compile_client_zone_source(source, output)
            self.assertEqual(raw, output.read_bytes())

    def test_duplicate_client_zone_ids_are_rejected(self) -> None:
        doc = dict(self.doc)
        doc["entries"] = [self.doc["entries"][0], dict(self.doc["entries"][0])]
        with self.assertRaisesRegex(ClientZoneFormatError, "must be unique"):
            encode_client_zone_table(doc)

    def test_new_client_zone_strings_reject_implicit_legacy_transcoding(self) -> None:
        doc = dict(self.doc)
        doc["entries"] = [dict(self.doc["entries"][0], name="Mång")]
        with self.assertRaisesRegex(ClientZoneFormatError, "must be ASCII"):
            encode_client_zone_table(doc)


if __name__ == "__main__":
    unittest.main()
