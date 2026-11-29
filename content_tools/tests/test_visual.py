from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from content_tools.visual import (
    VisualFormatError,
    decode_creature_frame_pack,
    decode_effect_frame_pack,
    decode_offset_index,
    decode_sprite_pack,
    encode_creature_frame_pack,
    encode_effect_frame_pack,
    encode_offset_index,
    encode_sprite_pack,
    inspect_visual_bytes,
    verify_visual_tree,
)
from content_tools.resources import _add_visual_dependencies


class VisualCodecTests(unittest.TestCase):
    def test_sprite_pack_variants_round_trip_raw_rows_and_unknown_tail(self) -> None:
        fixtures = {
            "darkeden-spk": {
                "format": "darkeden-spk", "version": 1, "pixel_encoding": "rgb565",
                "sprites": [{"id": 0, "width": 3, "height": 1,
                             "rows": [[1, 1, 2, 0xF800, 0x07E0]], "offset": 2}],
                "trailing_bytes": b"tail",
            },
            "darkeden-ispk": {
                "format": "darkeden-ispk", "version": 1, "pixel_encoding": "indexed",
                "sprites": [{"id": 0, "width": 2, "height": 1,
                             "rows": [[1, 0, 1, 0x0102, 1, 0xF800]], "offset": 2}],
                "trailing_bytes": b"",
            },
            "darkeden-aspk": {
                "format": "darkeden-aspk", "version": 1, "pixel_encoding": "alpha",
                "sprites": [{"id": 0, "width": 1, "height": 1,
                             "rows": [[1, 0, 1, 0x4000, 0x07E0]], "offset": 2}],
                "trailing_bytes": b"",
            },
            "darkeden-sspk": {
                "format": "darkeden-sspk", "version": 1, "pixel_encoding": "shadow",
                "sprites": [{"id": 0, "width": 2, "height": 1,
                             "rows": [[1, 1, 1]], "offset": 2}],
                "trailing_bytes": b"",
            },
        }
        for expected_format, document in fixtures.items():
            with self.subTest(expected_format=expected_format):
                raw = encode_sprite_pack(document)
                decoded = decode_sprite_pack(raw, expected_format.removeprefix("darkeden-"))
                self.assertEqual(raw, encode_sprite_pack(decoded))
                self.assertEqual(document["sprites"][0]["rows"], decoded["sprites"][0]["rows"])

    def test_offset_indexes_preserve_offsets_and_trailing_data(self) -> None:
        doc = {"format": "darkeden-ispki", "version": 1, "offsets": [2, 1234], "trailing_bytes": b"x"}
        raw = encode_offset_index(doc)
        self.assertEqual(raw, encode_offset_index(decode_offset_index(raw, "ispki")))

    def test_creature_and_effect_frame_packs_round_trip_offsets_and_flags(self) -> None:
        creature = {"format": "darkeden-cfpk", "version": 1,
                    "creatures": [{"id": 0, "actions": [{"id": 0, "directions": [
                        {"id": 0, "frames": [{"sprite_id": 4, "x_offset": -2, "y_offset": 9}]},
                        {"id": 1, "frames": []},
                    ]}]}], "trailing_bytes": b"future"}
        raw = encode_creature_frame_pack(creature)
        parsed = decode_creature_frame_pack(raw)
        self.assertEqual(raw, encode_creature_frame_pack(parsed))
        self.assertEqual(-2, parsed["creatures"][0]["actions"][0]["directions"][0]["frames"][0]["x_offset"])
        self.assertEqual(b"future", parsed["trailing_bytes"])

        effect = {"format": "darkeden-efpk", "version": 1,
                  "effects": [{"id": 0, "directions": [{"id": 0, "frames": [
                      {"sprite_id": 8, "x_offset": 3, "y_offset": -4, "light_byte": 0x85},
                  ]}]}], "trailing_bytes": b""}
        effect_raw = encode_effect_frame_pack(effect)
        effect_parsed = decode_effect_frame_pack(effect_raw)
        self.assertEqual(effect_raw, encode_effect_frame_pack(effect_parsed))
        self.assertEqual(0x85, effect_parsed["effects"][0]["directions"][0]["frames"][0]["light_byte"])

    def test_installed_tree_verifies_pack_indexes_and_frame_sprite_relationships(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "Data" / "Image"
            image.mkdir(parents=True)
            sprite_doc = {"format": "darkeden-ispk", "version": 1, "pixel_encoding": "indexed",
                          "sprites": [{"id": 0, "width": 1, "height": 1,
                                       "rows": [[0]], "offset": 2}], "trailing_bytes": b""}
            sprite_raw = encode_sprite_pack(sprite_doc)
            (image / "Creature.ispk").write_bytes(sprite_raw)
            (image / "Creature.ispki").write_bytes(encode_offset_index({
                "format": "darkeden-ispki", "version": 1, "offsets": [2], "trailing_bytes": b""}))
            frames = {"format": "darkeden-cfpk", "version": 1,
                      "creatures": [{"id": 0, "actions": [{"id": 0, "directions": [{"id": 0,
                          "frames": [{"sprite_id": 0, "x_offset": 0, "y_offset": 0}]}]}]}],
                      "trailing_bytes": b""}
            frame_raw = encode_creature_frame_pack(frames)
            (image / "Creature.cfpk").write_bytes(frame_raw)
            (image / "Creature.cfpki").write_bytes(encode_offset_index({
                "format": "darkeden-cfpki", "version": 1, "offsets": [2], "trailing_bytes": b""}))
            result = verify_visual_tree(root)
            self.assertEqual([], result["failures"])
            self.assertEqual(4, result["files"])
            self.assertEqual(1, result["sprites"])
            self.assertEqual(1, result["frames"])

    def test_unsupported_index_variant_fails_closed(self) -> None:
        with self.assertRaises(VisualFormatError):
            decode_offset_index(b"\x00\x00", "unknown")

    def test_animation_sprite_pair_is_explicitly_inferred_and_range_checked(self) -> None:
        sprite_raw = encode_sprite_pack({
            "format": "darkeden-ispk", "version": 1, "pixel_encoding": "indexed",
            "sprites": [{"id": 0, "width": 1, "height": 1, "rows": [[0]]}],
            "trailing_bytes": b"",
        })
        frame_raw = encode_creature_frame_pack({
            "format": "darkeden-cfpk", "version": 1,
            "creatures": [{"id": 0, "actions": [{"id": 0, "directions": [{"id": 0,
                "frames": [{"sprite_id": 0, "x_offset": 0, "y_offset": 0}]}]}]}],
            "trailing_bytes": b"",
        })
        entities = {
            "file:client-install:Data/Image/Creature.ispk": {
                "source": "Data/Image/Creature.ispk",
                "visual_model": inspect_visual_bytes(sprite_raw, ".ispk"),
            },
            "file:client-install:Data/Image/Creature.cfpk": {
                "source": "Data/Image/Creature.cfpk",
                "visual_model": inspect_visual_bytes(frame_raw, ".cfpk"),
            },
        }
        edges, unresolved = [], []
        counts = _add_visual_dependencies(entities, edges, unresolved)
        self.assertEqual(1, counts["frame_sprite_pack_links_inferred"])
        self.assertEqual("inferred", edges[0]["status"])
        self.assertFalse(unresolved)

        # Keep the asset association candidate, but do not claim it resolves
        # a frame slot that lies outside the paired pack's declared range.
        frame_model_obj = decode_creature_frame_pack(frame_raw)
        frame_model_obj["creatures"][0]["actions"][0]["directions"][0]["frames"][0]["sprite_id"] = 1
        entities["file:client-install:Data/Image/Creature.cfpk"]["visual_model"] = inspect_visual_bytes(
            encode_creature_frame_pack(frame_model_obj), ".cfpk")
        edges.clear()
        unresolved.clear()
        counts = _add_visual_dependencies(entities, edges, unresolved)
        self.assertEqual(0, counts["frame_sprite_pack_links_inferred"])
        self.assertEqual("frame_sprite_ids", unresolved[0]["field"])


if __name__ == "__main__":
    unittest.main()
