from __future__ import annotations

import sys
import tempfile
import unittest
import copy
from pathlib import Path
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent, QUndoStack, QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsRectItem, QGraphicsPixmapItem

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import (MAP_CELL_H, MAP_CELL_W, MapCanvas, pick_object_hit, scene_to_tile,
                 tile_to_scene, prepare_readable_maps, load_prepared_map_sources)
from content_tools.maps import encode_client_map, load_map_resource, save_map_document_source


class MapEditorCoordinateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tile_coordinate_transform_uses_pixel_stride_and_floor(self):
        self.assertEqual((3 * MAP_CELL_W, 5 * MAP_CELL_H),
                         (tile_to_scene(3, 5).x(), tile_to_scene(3, 5).y()))
        self.assertEqual((3, 5), scene_to_tile(tile_to_scene(3, 5)))
        self.assertEqual((2, 4), scene_to_tile(QPointF(3 * MAP_CELL_W - 1, 5 * MAP_CELL_H - 1)))

    def test_readable_save_keeps_map_binary_roundtrip(self):
        source = ROOT / "content/projects/project-mang/maps/source/client/MangHollow.map.json"
        doc = load_map_resource(source)
        original = encode_client_map(doc)
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "MangHollow.map.json"
            save_map_document_source(doc, target, "MangHollow.map")
            reloaded = load_map_resource(target)
        self.assertEqual(original, encode_client_map(reloaded))

    def test_preparation_continues_after_bad_resource_and_keeps_authored_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            server = root / "server"
            data = server / "data"
            data.mkdir(parents=True)
            client = root / "client"
            map_dir = client / "Data" / "Map"
            map_dir.mkdir(parents=True)
            (client / "Data" / "Info").mkdir()
            doc = {"format": "darkeden-client-map", "version": 1,
                   "header": {"version": b"=MAP_2000_05_10=", "zone_id": 1,
                              "zone_group_id": 0, "zone_name": b"test", "zone_type": 0,
                              "zone_level": 0, "description": b"", "type_width": 1},
                   "tile_file_position": 0, "object_file_position": 0, "width": 1,
                   "height": 1, "tiles": [{"x": 0, "y": 0, "sprite_id": 0,
                                             "properties": 0, "light": 0}],
                   "objects": [], "trailing_bytes": b""}
            good = map_dir / "good.map"
            good.write_bytes(encode_client_map(doc))
            bad = map_dir / "bad.map"
            bad.write_bytes(b"broken map")
            workspace = root / "workspace"
            authored = workspace / "projects" / "source.map.json"
            authored.parent.mkdir(parents=True)
            authored.write_text("authored content", encoding="utf-8")

            count, failures = prepare_readable_maps(server, [client], workspace)
            self.assertEqual(1, count)
            self.assertEqual(1, len(failures))
            self.assertEqual(str(bad), failures[0]["file"])
            prepared = load_prepared_map_sources(workspace)
            self.assertIn("file:client-install:Data/Map/good.map", prepared)
            self.assertEqual("authored content", authored.read_text(encoding="utf-8"))

            count, failures = prepare_readable_maps(server, [client], workspace)
            self.assertEqual(1, count)  # same two source resources were reused
            self.assertEqual(1, len(failures))
            self.assertEqual("authored content", authored.read_text(encoding="utf-8"))

            bad.unlink()
            prepare_readable_maps(server, [client], workspace)
            self.assertNotIn("file:client-install:Data/Map/bad.map", load_prepared_map_sources(workspace))
            self.assertEqual("authored content", authored.read_text(encoding="utf-8"))

    def test_map_canvas_does_not_create_hidden_grid_item_per_tile(self):
        source = ROOT / "content/projects/project-mang/maps/source/client/MangHollow.map.json"
        doc = load_map_resource(source)
        canvas = MapCanvas()
        canvas.load_document(doc)
        self.assertEqual(4096, len(canvas.base_layer_item.tiles))
        self.assertEqual([], canvas.grid_items)
        # 4096 base-tile graphics items and 4096 hidden grid items were the old
        # per-cell overhead. The base layer is now one viewport-painted item.
        self.assertLess(len(canvas.scene().items()), 3000)

    def test_object_placement_preserves_template_and_undoes(self):
        doc = {"format": "darkeden-client-map", "version": 1, "header": {"zone_id": 1},
               "tile_file_position": 0, "object_file_position": 0, "width": 4, "height": 4,
               "tiles": [{"x": x, "y": y, "sprite_id": 0xFFFF, "properties": 0, "light": 0}
                         for y in range(4) for x in range(4)],
               "objects": [{"type": 3, "inner_type": 3, "instance_id": 1, "sector_x": 0,
                            "sector_y": 0, "image_object_id": 7, "sprite_id": 42,
                            "pixel_x": 48, "pixel_y": 24, "viewpoint": 0, "is_animation": 0,
                            "trans_flags": 0, "extra": {}, "positions": [{"x": 1, "y": 1}]}],
               "trailing_bytes": b""}
        canvas = MapCanvas(); canvas.undo_stack = QUndoStack(); canvas.load_document(doc)
        canvas.place_template = doc["objects"][0]
        canvas.place_object_at(2, 2)
        placed = canvas.map_doc["objects"][1]
        self.assertEqual((96, 48), (placed["pixel_x"], placed["pixel_y"]))
        self.assertEqual([{"x": 2, "y": 2}], placed["positions"])
        self.assertEqual(7, placed["image_object_id"])
        canvas.undo_stack.undo()
        self.assertEqual(1, len(canvas.map_doc["objects"]))
        canvas.undo_stack.redo()
        self.assertEqual(2, len(canvas.map_doc["objects"]))

    def test_transparent_sprite_pixels_do_not_select_the_occupied_footprint(self):
        scene = QGraphicsScene()
        footprint = QGraphicsRectItem(0, 0, 16, 16)
        footprint.setData(0, {"kind": "object", "index": 4})
        scene.addItem(footprint)
        image = QImage(16, 16, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        image.setPixelColor(1, 1, QColor("white"))
        sprite = QGraphicsPixmapItem(QPixmap.fromImage(image))
        sprite.setShapeMode(QGraphicsPixmapItem.ShapeMode.MaskShape)
        sprite.setData(0, {"kind": "object", "index": 4})
        scene.addItem(sprite)
        self.assertIsNone(pick_object_hit(scene.items(QPointF(12, 12)), {4}))
        self.assertIs(sprite, pick_object_hit(scene.items(QPointF(1, 1)), {4}))

    def test_collision_paint_and_undo_preserve_independent_tile_properties(self):
        doc = {"format": "darkeden-client-map", "version": 1, "header": {"zone_id": 1},
               "tile_file_position": 0, "object_file_position": 0, "width": 2, "height": 2,
               "tiles": [{"x": x, "y": y, "sprite_id": 10, "properties": 0, "light": 0}
                         for y in range(2) for x in range(2)], "objects": [], "trailing_bytes": b""}
        canvas = MapCanvas(); canvas.undo_stack = QUndoStack(); canvas.load_document(doc)
        before = copy.deepcopy(canvas.map_doc)
        canvas.mode = "collision"; canvas.collision_brush = 2
        canvas._paint_tile(1, 0)
        after = canvas.map_doc
        canvas.map_doc = before
        canvas._push_change(before, after, "Paint collision")
        self.assertEqual(2, canvas.map_doc["tiles"][1]["properties"])
        canvas.undo_stack.undo()
        self.assertEqual(0, canvas.map_doc["tiles"][1]["properties"])

    def test_collision_paint_updates_paired_server_grid_and_undoes_as_one_edit(self):
        doc = {"format": "darkeden-client-map", "version": 1, "header": {"zone_id": 1},
               "tile_file_position": 0, "object_file_position": 0, "width": 2, "height": 2,
               "tiles": [{"x": x, "y": y, "sprite_id": 10, "properties": 0, "light": 0}
                         for y in range(2) for x in range(2)], "objects": [], "trailing_bytes": b""}
        paired = {"format": "darkeden-server-smp", "version": 1, "header": {"zone_id": 1},
                  "width": 2, "height": 2,
                  "cells": [{"x": x, "y": y, "flags": 0} for y in range(2) for x in range(2)],
                  "trailing_bytes": b""}
        canvas = MapCanvas(); canvas.undo_stack = QUndoStack(); canvas.load_document(doc, paired_collision_doc=paired)
        before, paired_before = copy.deepcopy(canvas.map_doc), copy.deepcopy(canvas.paired_collision_doc)
        canvas.mode = "collision"; canvas.collision_brush = 4
        canvas._paint_tile(1, 0)
        after, paired_after = copy.deepcopy(canvas.map_doc), copy.deepcopy(canvas.paired_collision_doc)
        canvas.map_doc, canvas.paired_collision_doc = before, paired_before
        canvas._push_change(before, after, "Paint paired collision", paired_before, paired_after)
        self.assertEqual(4, canvas.map_doc["tiles"][1]["properties"])
        self.assertEqual(4, canvas.paired_collision_doc["cells"][1]["flags"])
        canvas.undo_stack.undo()
        self.assertEqual(0, canvas.map_doc["tiles"][1]["properties"])
        self.assertEqual(0, canvas.paired_collision_doc["cells"][1]["flags"])
        canvas.undo_stack.redo()
        self.assertEqual(4, canvas.paired_collision_doc["cells"][1]["flags"])

    def test_drag_uses_scene_tile_delta_and_moves_the_anchor_and_footprint(self):
        doc = {"format": "darkeden-client-map", "version": 1, "header": {"zone_id": 1},
               "tile_file_position": 0, "object_file_position": 0, "width": 4, "height": 4,
               "tiles": [{"x": x, "y": y, "sprite_id": 0xFFFF, "properties": 0, "light": 0}
                         for y in range(4) for x in range(4)],
               "objects": [{"type": 3, "inner_type": 3, "instance_id": 1, "sector_x": 0,
                            "sector_y": 0, "image_object_id": 7, "sprite_id": 42,
                            "pixel_x": 48, "pixel_y": 24, "viewpoint": 0, "is_animation": 0,
                            "trans_flags": 0, "extra": {}, "positions": [{"x": 1, "y": 1}]}],
               "trailing_bytes": b""}
        canvas = MapCanvas(); canvas.resize(500, 400); canvas.undo_stack = QUndoStack()
        canvas.load_document(doc); canvas.show(); self.app.processEvents()
        initial_scene_items = len(canvas.scene().items())
        start = canvas.mapFromScene(QPointF(72, 36))
        end = canvas.mapFromScene(QPointF(120, 60))
        canvas.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(start),
                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier))
        canvas.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(end),
                                          Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                          Qt.KeyboardModifier.NoModifier))
        visual = canvas.object_visuals[0][0]
        self.assertEqual((96, 48), (visual.rect().x() + visual.pos().x(),
                                    visual.rect().y() + visual.pos().y()))
        self.assertEqual(initial_scene_items, len(canvas.scene().items()))
        canvas.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(end),
                                             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                             Qt.KeyboardModifier.NoModifier))
        obj = canvas.map_doc["objects"][0]
        self.assertEqual((96, 48), (obj["pixel_x"], obj["pixel_y"]))
        self.assertEqual([{"x": 2, "y": 2}], obj["positions"])
        canvas.undo_stack.undo()
        self.assertEqual((48, 24), (canvas.map_doc["objects"][0]["pixel_x"],
                                    canvas.map_doc["objects"][0]["pixel_y"]))
        self.assertEqual((48, 24), (visual.rect().x() + visual.pos().x(),
                                    visual.rect().y() + visual.pos().y()))
        canvas.undo_stack.redo()
        self.assertEqual((96, 48), (visual.rect().x() + visual.pos().x(),
                                    visual.rect().y() + visual.pos().y()))

    def test_missing_npc_marker_stays_on_its_tile_under_zoom(self):
        canvas = MapCanvas()
        canvas.resize(600, 400)
        canvas.map_doc = {"width": 64, "height": 64}
        canvas.scene().setSceneRect(0, 0, 64 * MAP_CELL_W, 64 * MAP_CELL_H)
        npc = {"name": "Guide", "position": {"x": 34, "y": 30},
               "visual_status": "placeholder: missing frame"}
        canvas.update_server_overlay({"npcs": [npc]})
        canvas.show()
        self.addCleanup(canvas.close)
        marker, label = canvas.npc_items
        center = tile_to_scene(34, 30) + QPointF(MAP_CELL_W / 2, MAP_CELL_H / 2)
        for zoom in (0.35, 1, 2.5):
            canvas.resetTransform()
            canvas.scale(zoom, zoom)
            canvas.centerOn(center)
            self.app.processEvents()
            view = canvas.viewportTransform()
            body = marker.deviceTransform(view).mapRect(marker.rect())
            text = label.deviceTransform(view).mapRect(label.boundingRect())
            self.assertEqual(view.map(center), body.bottomLeft() + QPointF(8, 0))
            self.assertLess(text.bottom(), body.top())
            self.assertIn(marker, canvas.items(body.center().toPoint()))

    def test_project_npc_drag_updates_overlay_position_for_project_save(self):
        doc = {"format": "darkeden-client-map", "version": 1, "header": {"zone_id": 8002},
               "tile_file_position": 0, "object_file_position": 0, "width": 4, "height": 4,
               "tiles": [{"x": x, "y": y, "sprite_id": 0xFFFF, "properties": 0, "light": 0}
                         for y in range(4) for x in range(4)], "objects": [], "trailing_bytes": b""}
        npc = {"kind": "npc", "resource_id": "project-resource:project-mang:npc:mangkeeper",
               "npc_id": 8002, "name": "MangKeeper", "display_name": "MangKeeper",
               "position": {"zone_id": 8002, "x": 1, "y": 1, "direction": 1}}
        canvas = MapCanvas(); canvas.resize(500, 400); canvas.mode = "select"
        canvas.load_document(doc, server_overlay={"npcs": [npc]})
        canvas.show(); self.app.processEvents()
        start = canvas.mapFromScene(QPointF(72, 27))  # placeholder body at tile (1, 1)
        end = canvas.mapFromScene(QPointF(120, 51))    # tile delta (+1, +1)
        selected = []
        canvas.selection_changed.connect(selected.append)
        canvas.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(start),
                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier))
        canvas.mouseMoveEvent(QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(end),
                                          Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                          Qt.KeyboardModifier.NoModifier))
        canvas.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(end),
                                             Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                             Qt.KeyboardModifier.NoModifier))
        self.assertTrue(selected)
        self.assertEqual((2, 2), (selected[-1]["position"]["x"], selected[-1]["position"]["y"]))
        self.assertEqual((2, 2), (canvas.server_overlay["npcs"][0]["position"]["x"],
                                  canvas.server_overlay["npcs"][0]["position"]["y"]))

    def test_server_overlay_refresh_keeps_existing_map_art_items(self):
        doc = {"format": "darkeden-client-map", "version": 1, "header": {"zone_id": 1},
               "tile_file_position": 0, "object_file_position": 0, "width": 2, "height": 2,
               "tiles": [{"x": x, "y": y, "sprite_id": 0xFFFF, "properties": 0, "light": 0}
                         for y in range(2) for x in range(2)], "objects": [], "trailing_bytes": b""}
        canvas = MapCanvas(); canvas.load_document(doc, server_overlay={"npcs": [
            {"kind": "npc", "resource_id": "project-resource:p:npc:one", "name": "Guide",
             "position": {"x": 0, "y": 0, "direction": 1}}]})
        base_layer = canvas.base_layer_item
        map_item_count = len(canvas.scene().items()) - len(canvas.npc_items) - len(canvas.monster_items)
        canvas.update_server_overlay({"npcs": [
            {"kind": "npc", "resource_id": "project-resource:p:npc:one", "name": "Renamed",
             "position": {"x": 1, "y": 1, "direction": 2}}]})
        self.assertIs(base_layer, canvas.base_layer_item)
        self.assertEqual(map_item_count,
                         len(canvas.scene().items()) - len(canvas.npc_items) - len(canvas.monster_items))
        self.assertEqual("Renamed", canvas.server_overlay["npcs"][0]["name"])


if __name__ == "__main__":
    unittest.main()
