from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from content_tools.visual import decode_sprite_record, encode_offset_index, encode_sprite_pack
from rendering import IndexedSpriteSource, provider_sprite_rgba


class SpriteProviderTests(unittest.TestCase):
    def test_provider_uses_sspk_shadow_codec_for_active_shadow_pack(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pack, index = root / "shadow.sspk", root / "shadow.sspki"
            document = {"format": "darkeden-sspk", "version": 1, "pixel_encoding": "shadow",
                        "sprites": [{"id": 0, "width": 2, "height": 1, "rows": [[1, 0, 2]]}],
                        "trailing_bytes": b""}
            pack.write_bytes(encode_sprite_pack(document))
            index.write_bytes(encode_offset_index({"format": "darkeden-sspki", "version": 1,
                                                   "offsets": [2], "trailing_bytes": b""}))
            provider = IndexedSpriteSource(pack, index)
            sprite = decode_sprite_record(pack, index, 0)
            self.assertEqual(bytes((0, 0, 0, 112, 0, 0, 0, 112)),
                             provider_sprite_rgba(provider, sprite))


if __name__ == "__main__":
    unittest.main()
