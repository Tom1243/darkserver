from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtGui import QImage, QColor, QPixmapCache
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import MapCanvas
from rendering import IndexedSpriteSource, _decode_cached


class RenderingCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        _decode_cached.cache_clear()

    def test_sprite_decode_cache_is_shared_across_short_lived_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            pack = Path(temp) / "tile.spk"
            index = Path(temp) / "tile.spki"
            pack.write_bytes(b"pack")
            index.write_bytes(b"index")
            value = {"id": 7, "pixels": []}
            with patch("rendering.decode_sprite_record", return_value=value) as decode:
                first = IndexedSpriteSource(pack, index).get(7)
                second = IndexedSpriteSource(pack, index).get(7)
                self.assertIs(first, second)
                decode.assert_called_once()
                pack.write_bytes(b"changed pack")
                IndexedSpriteSource(pack, index).get(7)
                self.assertEqual(2, decode.call_count)

    def test_rendered_pixmaps_are_reused_until_resource_fingerprint_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            pack = Path(temp) / "tile.spk"
            index = Path(temp) / "tile.spki"
            pack.write_bytes(b"pack")
            index.write_bytes(b"index")
            provider = IndexedSpriteSource(pack, index)
            canvas = MapCanvas()
            image = QImage(2, 2, QImage.Format.Format_ARGB32)
            image.fill(QColor("white"))
            with patch.object(MapCanvas, "_qimage", return_value=image) as rasterize, \
                    patch("rendering.decode_sprite_record", return_value={"id": 7}):
                first = canvas._sprite_pixmap(provider, 7)
                second = canvas._sprite_pixmap(provider, 7)
                self.assertEqual(first.cacheKey(), second.cacheKey())
                rasterize.assert_called_once()
                pack.write_bytes(b"new resource bytes")
                refreshed_provider = IndexedSpriteSource(pack, index)
                canvas._sprite_pixmap(refreshed_provider, 7)
                self.assertEqual(2, rasterize.call_count)

    def test_prepared_raster_survives_application_cache_reset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pack, index = root / "tile.spk", root / "tile.spki"
            pack.write_bytes(b"pack")
            index.write_bytes(b"index")
            cache_dir = root / "persistent-render-cache"
            provider = IndexedSpriteSource(pack, index)
            image = QImage(2, 2, QImage.Format.Format_ARGB32)
            image.fill(QColor("white"))
            first_canvas = MapCanvas()
            first_canvas.persistent_render_cache = cache_dir
            with patch.object(MapCanvas, "_qimage", return_value=image) as rasterize, \
                    patch("rendering.decode_sprite_record", return_value={"id": 7}):
                first_canvas._sprite_pixmap(provider, 7)
                rasterize.assert_called_once()
            self.assertEqual(1, len(list(cache_dir.glob("*.png"))))

            QPixmapCache.clear()
            second_canvas = MapCanvas()
            second_canvas.persistent_render_cache = cache_dir
            with patch.object(MapCanvas, "_qimage", side_effect=AssertionError("decoded cached raster")):
                cached = second_canvas._sprite_pixmap(IndexedSpriteSource(pack, index), 7)
            self.assertFalse(cached.isNull())


if __name__ == "__main__":
    unittest.main()
