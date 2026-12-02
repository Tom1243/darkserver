from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_tools.visual import (
    VisualFormatError,
    _cgroup_available_memory_bytes,
    _finite_cgroup_limit,
    _parse_mem_available,
    decode_creature_frame_pack,
    decode_animation_object_frame_pack,
    decode_effect_frame_pack,
    decode_offset_index,
    decode_palette_sprite_pack,
    decode_indexed_sprite_pack,
    decode_palette_pack,
    decode_sprite_pack,
    decode_sprite_record,
    decode_visual_bytes,
    rasterize_rgb565_sprite,
    rasterize_shadow_sprite,
    rasterize_indexed_sprite,
    creature_color_sets,
    encode_creature_frame_pack,
    encode_animation_object_frame_pack,
    encode_effect_frame_pack,
    encode_offset_index,
    encode_palette_sprite_pack,
    encode_palette_pack,
    encode_sprite_pack,
    encode_offset_index,
    encode_visual_document,
    inspect_visual_bytes,
    verify_visual_tree,
    verify_visual_file,
)
from content_tools.resources import _add_visual_dependencies


class VisualCodecTests(unittest.TestCase):
    def test_animation_object_frame_pack_round_trips_and_verifies_sidecar(self) -> None:
        document = {"format": "darkeden-afpk", "version": 1,
                    "animation_sets": [
                        {"id": 0, "frames": [{"id": 0, "sprite_id": 17, "x_offset": -2, "y_offset": 3},
                                               {"id": 1, "sprite_id": 18, "x_offset": 0, "y_offset": -4}]},
                        {"id": 1, "frames": [{"id": 0, "sprite_id": 19, "x_offset": 5, "y_offset": 6}]},
                    ], "trailing_bytes": b"tail"}
        raw = encode_animation_object_frame_pack(document)
        decoded = decode_animation_object_frame_pack(raw)
        self.assertEqual(raw, encode_animation_object_frame_pack(decoded))
        self.assertEqual([2, 16], decoded["record_offsets"])
        index = encode_offset_index({"format": "darkeden-afpki", "version": 1,
                                     "offsets": decoded["record_offsets"], "trailing_bytes": b""})
        with tempfile.TemporaryDirectory() as temp:
            pack_path = Path(temp) / "AnimationObject.afpk"
            index_path = Path(temp) / "AnimationObject.afpki"
            pack_path.write_bytes(raw)
            index_path.write_bytes(index)
            self.assertEqual("verified", verify_visual_file(pack_path)["index_status"])
            self.assertEqual("paired", verify_visual_file(index_path)["pair_status"])

    def test_rgb565_sprite_raster_uses_legacy_color_key_and_pixel_order(self) -> None:
        sprite = {"width": 3, "height": 1, "rows": [[1, 0, 3, 0xF800, 0x07E0, 0x001F]]}
        self.assertEqual(bytes((255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255)),
                         rasterize_rgb565_sprite(sprite))
        transparent = {"width": 1, "height": 1, "rows": [[1, 0, 1, 0]]}
        self.assertEqual(bytes((0, 0, 0, 0)), rasterize_rgb565_sprite(transparent))

    def test_sspk_shadow_rows_rasterize_as_translucent_masks_not_rgb565(self) -> None:
        sprite = {"width": 4, "height": 1, "rows": [[2, 1, 2, 0, 1]]}
        self.assertEqual(bytes((0, 0, 0, 0, 0, 0, 0, 112,
                                0, 0, 0, 112, 0, 0, 0, 112)),
                         rasterize_shadow_sprite(sprite))
        with self.assertRaisesRegex(VisualFormatError, "invalid SSPK RLE"):
            rasterize_shadow_sprite({"width": 2, "height": 1, "rows": [[1, 0]]})

    def test_indexed_sprite_raster_uses_client_colorset_slots_and_direct_pixels(self) -> None:
        sprite = {"width": 2, "height": 1, "rows": [[1, 0, 1, 1, 1, 0xF800]]}
        raw = rasterize_indexed_sprite(sprite, (1, 2))
        expected_color = creature_color_sets()[1][1]
        expected = bytes((((expected_color >> 11) & 31) * 255 // 31,
                          ((expected_color >> 5) & 63) * 255 // 63,
                          (expected_color & 31) * 255 // 31, 255,
                          255, 0, 0, 255))
        self.assertEqual(expected, raw)

    def test_lazy_indexed_sprite_decode_matches_full_shared_codec(self) -> None:
        doc = {"format": "darkeden-spk", "version": 1, "pixel_encoding": "rgb565",
               "sprites": [{"id": 0, "width": 2, "height": 1, "rows": [[1, 0, 2, 0xF800, 0x07E0]]},
                           {"id": 1, "width": 1, "height": 1, "rows": [[1, 0, 1, 0x001F]]}],
               "trailing_bytes": b""}
        raw = encode_sprite_pack(doc)
        full = decode_sprite_pack(raw)
        offsets = [int(sprite["offset"]) for sprite in full["sprites"]]
        index = encode_offset_index({"format": "darkeden-spki", "version": 1,
                                     "offsets": offsets, "trailing_bytes": b""})
        with tempfile.TemporaryDirectory() as temp:
            pack_path, index_path = Path(temp) / "Tile.spk", Path(temp) / "Tile.spki"
            pack_path.write_bytes(raw); index_path.write_bytes(index)
            self.assertEqual(full["sprites"][1]["rows"], decode_sprite_record(pack_path, index_path, 1)["rows"])
            with self.assertRaises(VisualFormatError):
                decode_sprite_record(pack_path, index_path, 2)
    def test_palette_sprite_variants_preserve_rows_and_classify_runtime_ignored_bytes(self) -> None:
        fixtures = [
            {"format": "darkeden-palspk", "version": 1, "pixel_encoding": "palette_index",
             "sprites": [{"id": 0, "width": 4, "height": 2, "size": 10,
                          "pixels": bytes([1, 1, 2, 0x10, 0x11, 1, 0, 2, 0x12, 0x13]),
                          "row_lengths": [5, 5]}], "trailing_bytes": b"tail"},
            {"format": "darkeden-palasp", "version": 1, "pixel_encoding": "palette_alpha_index",
             "sprites": [{"id": 0, "width": 2, "height": 1, "size": 6,
                          "pixels": bytes([1, 0, 1, 0x7F, 0xFE, 0xAA]),
                          "row_lengths": [6]}], "trailing_bytes": b""},
        ]
        for fixture in fixtures:
            raw = encode_palette_sprite_pack(fixture)
            decoded = decode_palette_sprite_pack(raw, alpha=fixture["format"] == "darkeden-palasp")
            self.assertEqual(raw, encode_palette_sprite_pack(decoded))
            if fixture["format"] == "darkeden-palasp":
                self.assertEqual("unresolved", decoded["sprites"][0]["row_parse_status"])
                self.assertTrue(decoded["sprites"][0]["pixels"].endswith(bytes([0xAA])))

    def test_visual_decoder_uses_palette_layout_after_ordinary_sprite_validation_fails(self) -> None:
        for suffix, alpha, fmt in ((".aspk", True, "darkeden-palasp"),
                                   (".spk", False, "darkeden-palspk")):
            pixels = b"\x00" + bytes(8999)
            source = {"format": fmt, "version": 1,
                      "sprites": [{"id": 0, "width": 10, "height": 1, "pixels": pixels,
                                   "row_lengths": [len(pixels)]}], "trailing_bytes": b""}
            raw = encode_palette_sprite_pack(source)
            decoded = decode_visual_bytes(raw, suffix)
            self.assertEqual(fmt, decoded["format"])
            self.assertEqual(raw, encode_visual_document(decoded))

    def test_mem_available_uses_reclaimable_aware_linux_field(self) -> None:
        text = "MemTotal: 131973588 kB\nMemFree: 7420268 kB\nMemAvailable: 103331312 kB\nCached: 93931768 kB\n"
        self.assertEqual(103331312 * 1024, _parse_mem_available(text))
        self.assertIsNone(_parse_mem_available("MemFree: 1024 kB\n"))
        self.assertIsNone(_finite_cgroup_limit("max"))
        self.assertIsNone(_finite_cgroup_limit(str(1 << 62)))

    def test_cgroup_memory_headroom_uses_tightest_ancestor_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cgroup = root / "proc-self-cgroup"
            cgroup.write_text("0::/slice/job\n")
            cgroup_root = root / "cgroup"
            for name, usage, limit in (("", 2, 16), ("slice", 1, 10), ("slice/job", 2, None)):
                directory = cgroup_root / name
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "memory.current").write_text(str(usage * 1024))
                (directory / "memory.max").write_text("max" if limit is None else str(limit * 1024))
            self.assertEqual(9 * 1024, _cgroup_available_memory_bytes(cgroup, cgroup_root, root / "v1"))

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

    def test_wrapped_client_index_round_trips_and_checks_header_lengths(self) -> None:
        inner = encode_offset_index({"format": "darkeden-cfpki", "version": 1,
                                     "offsets": [2, 0x3BAA], "trailing_bytes": b""})
        size = len(inner)
        wrapped = size.to_bytes(2, "little") + b"\x00\x00\x01\x01" + size.to_bytes(4, "little") + b"\x01" + inner
        decoded = decode_offset_index(wrapped, "cfpki")
        self.assertEqual([2, 0x3BAA], decoded["offsets"])
        self.assertEqual(wrapped, encode_offset_index(decoded))
        with self.assertRaises(VisualFormatError):
            decode_offset_index(wrapped[:6] + (size + 1).to_bytes(4, "little") + wrapped[10:], "cfpki")

    def test_indexed_sprite_records_preserve_opaque_gaps_byte_exactly(self) -> None:
        doc = {"format": "darkeden-spk", "version": 1, "pixel_encoding": "rgb565",
               "sprites": [{"id": 0, "width": 1, "height": 1, "rows": [[0xF800]]},
                           {"id": 1, "width": 1, "height": 1, "rows": [[0x07E0]]}],
               "record_gaps": [b"opaque-gap"], "trailing_bytes": b"tail"}
        raw = encode_sprite_pack(doc)
        second_offset = 2 + 4 + 2 + 2 + len(b"opaque-gap")
        parsed = decode_indexed_sprite_pack(raw, "spk", [2, second_offset])
        self.assertEqual(raw, encode_sprite_pack(parsed))
        self.assertEqual([b"opaque-gap"], parsed["record_gaps"])

    def test_palette_pack_round_trips_565_words_and_trailing_data(self) -> None:
        source = {"format": "darkeden-ppk", "version": 1,
                  "palettes": [{"id": 0, "colors_rgb565": [0xF800, 0x07E0, 0x001F]},
                               {"id": 1, "colors_rgb565": []}],
                  "trailing_bytes": b"future"}
        raw = encode_palette_pack(source)
        decoded = decode_palette_pack(raw)
        self.assertEqual(raw, encode_palette_pack(decoded))
        self.assertEqual(source["palettes"], decoded["palettes"])
        self.assertEqual(b"future", decoded["trailing_bytes"])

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
        effect_frame = effect_parsed["effects"][0]["directions"][0]["frames"][0]
        self.assertEqual(5, effect_frame["light"])
        self.assertTrue(effect_frame["is_background"])
        semantic_only = {"format": "darkeden-efpk", "version": 1,
                         "effects": [{"id": 0, "directions": [{"id": 0, "frames": [
                             {"sprite_id": 8, "x_offset": 3, "y_offset": -4, "light": 5,
                              "is_background": True},
                         ]}]}], "trailing_bytes": b""}
        self.assertEqual(effect_raw, encode_effect_frame_pack(semantic_only))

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

    def test_case_insensitive_sprite_index_pair_is_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "Data" / "Image"
            image.mkdir(parents=True)
            raw = encode_sprite_pack({"format": "darkeden-ispk", "version": 1, "pixel_encoding": "indexed",
                                     "sprites": [{"id": 0, "width": 1, "height": 1, "rows": [[0]]}],
                                     "trailing_bytes": b""})
            (image / "Creature2.ispk").write_bytes(raw)
            (image / "creature2.ispki").write_bytes(encode_offset_index({
                "format": "darkeden-ispki", "version": 1, "offsets": [2], "trailing_bytes": b""}))
            result = verify_visual_tree(Path(temp))
            self.assertEqual([], result["failures"])

    def test_requested_workers_are_not_silently_capped_by_reported_cpu_count(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "Data" / "Image"
            image.mkdir(parents=True)
            raw = encode_sprite_pack({"format": "darkeden-spk", "version": 1, "pixel_encoding": "rgb565",
                                     "sprites": [], "trailing_bytes": b""})
            (image / "One.spk").write_bytes(raw)
            (image / "Two.spk").write_bytes(raw)
            with patch("content_tools.visual.os.cpu_count", return_value=1), \
                    patch("content_tools.visual._available_memory_bytes", return_value=32 * (1024 ** 3)):
                result = verify_visual_tree(Path(temp), workers=2, memory_budget_gib=16,
                                            memory_per_worker_gib=6)
            self.assertEqual(1, result["cpu_count"])
            self.assertEqual(2, result["requested_workers"])
            self.assertEqual(2, result["workers"])
            self.assertEqual("requested", result["worker_caps"]["limiting_factor"])

    def test_indexed_sprite_pack_reconstructs_gaps_during_tree_verification(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "Data" / "Image"
            image.mkdir(parents=True)
            raw = encode_sprite_pack({"format": "darkeden-spk", "version": 1, "pixel_encoding": "rgb565",
                                     "sprites": [{"id": 0, "width": 1, "height": 1, "rows": [[0xF800]]},
                                                 {"id": 1, "width": 1, "height": 1, "rows": [[0x07E0]]}],
                                     "record_gaps": [b"gap"], "trailing_bytes": b""})
            second_offset = 2 + 4 + 2 + 2 + 3
            (image / "Gapped.spk").write_bytes(raw)
            (image / "Gapped.spki").write_bytes(encode_offset_index({
                "format": "darkeden-spki", "version": 1, "offsets": [2, second_offset], "trailing_bytes": b""}))
            result = verify_visual_tree(Path(temp))
            self.assertEqual([], result["failures"])
            self.assertEqual(2, result["sprites"])

    def test_invalid_animation_sidecar_does_not_invalidate_pack_and_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "Data" / "Image"
            image.mkdir(parents=True)
            doc = {"format": "darkeden-cfpk", "version": 1,
                   "creatures": [{"id": 0, "actions": []}], "trailing_bytes": b""}
            (image / "EmptyAction.cfpk").write_bytes(encode_creature_frame_pack(doc))
            (image / "EmptyAction.cfpki").write_bytes(b"")
            result = verify_visual_tree(Path(temp))
            self.assertEqual(1, result["verified"])
            self.assertTrue(any(f["classification"] == "invalid_index" for f in result["failures"]))
            self.assertTrue(any(f["classification"] == "invalid_relationship" and f["path"].endswith(".cfpki")
                                for f in result["failures"]))

    def test_zero_byte_resource_is_not_accepted_as_a_valid_placeholder(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "Data" / "Image"
            image.mkdir(parents=True)
            (image / "empty.sspk").write_bytes(b"")
            result = verify_visual_tree(Path(temp))
            self.assertEqual(0, result["verified"])
            self.assertEqual("empty_resource_candidate", result["failures"][0]["classification"])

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
            "file:client-install:Data/Image/creature.ispk": {
                "source": "Data/Image/creature.ispk",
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
