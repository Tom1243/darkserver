"""Dark Eden Studio desktop shell. Resource data is loaded by content_tools."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt, QRectF, Signal, QTimer
from PySide6.QtGui import QAction, QColor, QBrush, QPainter, QPen, QWheelEvent, QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDockWidget, QFileDialog,
    QGraphicsItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QSplitter, QTabWidget, QTextEdit, QToolBar, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget)

from core import (categorized_entities, discover_projects, load_catalog, load_map,
                  resolve_catalog_asset_path,
                  resolve_catalog_resource_path,
                  resource_neighbors, match_map_catalog_entity, resolve_map_visual_resources,
                  project_resource_roots)
from rendering import AnimationFrameSource, IndexedSpriteSource, sprite_rgba

DEFAULT_CATALOG = ROOT / "content/catalogs/resource-catalog.json.gz"
PROJECT_ROOT = ROOT / "content/projects"
# Project MAP object anchors use a 48x24-pixel tile stride (2:1), as confirmed
# by Mang Hollow's MAP object coordinates and the client's pixel-position path.
MAP_CELL_W, MAP_CELL_H = 48, 24


def app_settings_path() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return base / "DarkEdenStudio" / "settings.json"


class MapCanvas(QGraphicsView):
    selection_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.setBackgroundBrush(QColor("#10161d"))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.map_doc: dict[str, Any] | None = None
        self.layers = {"terrain": True, "objects": True, "collision": False}
        self.selected: tuple[str, int, int] | None = None
        self.selected_object_index: int | None = None
        self.cell_items: dict[tuple[int, int], QGraphicsRectItem] = {}
        self.object_items: list[QGraphicsRectItem] = []
        self.collision_items: list[QGraphicsRectItem] = []
        self.tile_sprite_items = []
        self.object_sprite_items = []
        self.object_animation_sources: dict[str, AnimationFrameSource] = {}
        self.authentic_tile_art = False
        self.render_warnings: list[str] = []

    def load_document(self, document: dict[str, Any], visual_resources: dict[str, Path] | None = None):
        self.map_doc = document
        self.selected = None
        self.selected_object_index = None
        self.cell_items.clear()
        self.object_items.clear()
        self.collision_items.clear()
        self.tile_sprite_items.clear()
        self.object_sprite_items.clear()
        self.object_animation_sources.clear()
        self.authentic_tile_art = False
        self.render_warnings.clear()
        scene = self.scene()
        scene.clear()
        width, height = int(document["width"]), int(document["height"])
        tiles = {(int(t["x"]), int(t["y"])): t for t in document["tiles"]}
        for (x, y), tile in tiles.items():
            sprite_id = int(tile["sprite_id"])
            if sprite_id == 0xFFFF:
                fill = QColor("#242d34")
            else:
                # Diagnostic tint indexed by real tile ID. Authentic artwork is
                # rendered once an installed-root catalog maps this tile to its pack.
                fill = QColor.fromHsv((sprite_id * 29) % 360, 34, 94 + ((sprite_id * 13) % 38))
            cell = QGraphicsRectItem(x * MAP_CELL_W, y * MAP_CELL_H, MAP_CELL_W, MAP_CELL_H)
            cell.setBrush(QBrush(fill))
            cell.setPen(QPen(QColor("#111820"), 0.5))
            cell.setData(0, {"kind": "tile", "x": x, "y": y, **tile})
            cell.setZValue(0)
            scene.addItem(cell)
            self.cell_items[(x, y)] = cell
            if int(tile["properties"]) & 0x07:
                overlay = QGraphicsRectItem(x * MAP_CELL_W, y * MAP_CELL_H, MAP_CELL_W, MAP_CELL_H)
                overlay.setBrush(QBrush(QColor(220, 72, 74, 125)))
                overlay.setPen(Qt.PenStyle.NoPen)
                overlay.setZValue(2)
                overlay.setData(0, {"kind": "collision", "x": x, "y": y, "properties": int(tile["properties"])})
                scene.addItem(overlay)
                self.collision_items.append(overlay)
        tile_provider = None
        object_provider = None
        shadow_provider = None
        if visual_resources and visual_resources.get("tile_pack") and visual_resources.get("tile_index"):
            tile_provider = IndexedSpriteSource(visual_resources["tile_pack"], visual_resources["tile_index"])
            self.authentic_tile_art = True
        if visual_resources and visual_resources.get("object_pack") and visual_resources.get("object_index"):
            object_provider = IndexedSpriteSource(visual_resources["object_pack"], visual_resources["object_index"])
        if visual_resources and visual_resources.get("shadow_pack") and visual_resources.get("shadow_index"):
            shadow_provider = IndexedSpriteSource(visual_resources["shadow_pack"], visual_resources["shadow_index"])
        for key in ("animation_pack", "shadow_animation_pack"):
            path = visual_resources.get(key) if visual_resources else None
            if path and path.is_file():
                try:
                    self.object_animation_sources[key] = AnimationFrameSource(path)
                except Exception as exc:
                    self.render_warnings.append(f"Active {key.replace('_', ' ')} could not be decoded: {exc}")
        if tile_provider:
            for (x, y), tile in tiles.items():
                sid = int(tile["sprite_id"])
                if sid == 0xFFFF:
                    continue
                try:
                    sprite = tile_provider.get(sid)
                    image = self._qimage(sprite)
                    pixmap_item = scene.addPixmap(QPixmap.fromImage(image))
                    pixmap_item.setOffset(x * MAP_CELL_W, y * MAP_CELL_H)
                    pixmap_item.setScale(min(MAP_CELL_W / max(1, sprite["width"]), MAP_CELL_H / max(1, sprite["height"])))
                    pixmap_item.setZValue(1)
                    pixmap_item.setData(0, {"kind": "tile", "x": x, "y": y, **tile})
                    self.tile_sprite_items.append(pixmap_item)
                    cell = self.cell_items[(x, y)]
                    cell.setBrush(Qt.BrushStyle.NoBrush)
                    cell.setPen(Qt.PenStyle.NoPen)
                except Exception:
                    self.render_warnings.append(f"Tile sprite {sid} at ({x}, {y}) could not be decoded.")
                    continue
        ordered_objects = sorted(enumerate(document["objects"]),
                                 key=lambda pair: (int(pair[1]["pixel_y"]), int(pair[1]["pixel_x"])))
        for draw_order, (index, obj) in enumerate(ordered_objects):
            positions = obj.get("positions", [])
            if not positions:
                continue
            left = min(int(p["x"]) for p in positions)
            top = min(int(p["y"]) for p in positions)
            right = max(int(p["x"]) for p in positions) + 1
            bottom = max(int(p["y"]) for p in positions) + 1
            item = QGraphicsRectItem(left * MAP_CELL_W, top * MAP_CELL_H,
                                     max(1, right-left) * MAP_CELL_W,
                                     max(1, bottom-top) * MAP_CELL_H)
            item.setBrush(Qt.BrushStyle.NoBrush)
            item.setPen(Qt.PenStyle.NoPen)
            item.setData(0, {"kind": "object", "index": index, **obj})
            item.setZValue(2)
            item.setToolTip(f"MAP object #{index} · sprite {obj['sprite_id']} · {len(positions)} occupied tiles")
            scene.addItem(item)
            self.object_items.append(item)
            object_type = int(obj["type"])
            frame_id = int(obj.get("extra", {}).get("frame_id", -1))
            base_x, base_y = int(obj["pixel_x"]), int(obj["pixel_y"])
            z = 3 + draw_order / max(1, len(document["objects"]))
            sprite_to_draw: list[tuple[IndexedSpriteSource | None, int, int, int, float]] = []
            if object_type in (5, 7):
                main_frames = self.object_animation_sources.get("animation_pack")
                main_frame = main_frames.first_frame(frame_id) if main_frames else None
                shadow_frames = self.object_animation_sources.get("shadow_animation_pack")
                shadow_frame = shadow_frames.first_frame(frame_id) if shadow_frames else None
                if main_frames and main_frame is None:
                    self.render_warnings.append(
                        f"MAP object #{index} references animation set {frame_id}, outside the active pack ({len(main_frames.document['animation_sets'])} sets)."
                    )
                if shadow_frame and shadow_provider:
                    sprite_to_draw.append((shadow_provider, int(shadow_frame["sprite_id"]),
                                           int(shadow_frame["x_offset"]), int(shadow_frame["y_offset"]), z - 0.1))
                if main_frame and object_provider:
                    sprite_to_draw.append((object_provider, int(main_frame["sprite_id"]),
                                           int(main_frame["x_offset"]), int(main_frame["y_offset"]), z))
                elif object_provider and int(obj["sprite_id"]) != 0xFFFF:
                    # Preserve a useful static preview when animation packs are unavailable.
                    sprite_to_draw.append((object_provider, int(obj["sprite_id"]), 0, 0, z))
            elif object_type == 6:
                frames = self.object_animation_sources.get("shadow_animation_pack")
                frame = frames.first_frame(frame_id) if frames else None
                if frames and frame is None:
                    self.render_warnings.append(
                        f"MAP object #{index} references shadow animation set {frame_id}, outside the active pack ({len(frames.document['animation_sets'])} sets)."
                    )
                if frame and shadow_provider:
                    sprite_to_draw.append((shadow_provider, int(frame["sprite_id"]),
                                           int(frame["x_offset"]), int(frame["y_offset"]), z))
            elif object_type == 4 and shadow_provider and int(obj["sprite_id"]) != 0xFFFF:
                sprite_to_draw.append((shadow_provider, int(obj["sprite_id"]), 0, 0, z))
            elif object_provider and object_type == 3 and int(obj["sprite_id"]) != 0xFFFF:
                sprite_to_draw.append((object_provider, int(obj["sprite_id"]), 0, 0, z))
            for provider, sprite_id, x_offset, y_offset, sprite_z in sprite_to_draw:
                if provider is None or sprite_id == 0xFFFF:
                    continue
                try:
                    sprite = provider.get(sprite_id)
                    pixmap_item = scene.addPixmap(QPixmap.fromImage(self._qimage(sprite)))
                    pixmap_item.setOffset(base_x + x_offset, base_y + y_offset)
                    pixmap_item.setZValue(sprite_z)
                    pixmap_item.setData(0, {"kind": "object", "index": index, **obj})
                    self.object_sprite_items.append(pixmap_item)
                except Exception as exc:
                    self.render_warnings.append(f"MAP object #{index} sprite {sprite_id} could not be decoded: {exc}")
                    pass
        scene.setSceneRect(0, 0, width * MAP_CELL_W, height * MAP_CELL_H)
        self._apply_layers()
        self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        QTimer.singleShot(0, lambda: self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio))

    @staticmethod
    def _qimage(sprite: dict[str, Any]) -> QImage:
        width, height = int(sprite["width"]), int(sprite["height"])
        raw = sprite_rgba(sprite)
        return QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()

    def _apply_layers(self):
        for cell in self.cell_items.values():
            cell.setVisible(self.layers["terrain"] or self.layers["collision"])
            info = cell.data(0) or {}
            if info.get("kind") == "tile":
                if self.layers["collision"] and (int(info.get("properties", 0)) & 0x07):
                    cell.setBrush(QBrush(QColor(220, 72, 74, 175)))
                elif int(info.get("sprite_id", 0xFFFF)) == 0xFFFF:
                    cell.setBrush(QBrush(QColor("#242d34")))
                elif self.authentic_tile_art:
                    cell.setBrush(Qt.BrushStyle.NoBrush)
                else:
                    sid = int(info["sprite_id"])
                    cell.setBrush(QBrush(QColor.fromHsv((sid * 29) % 360, 34, 94 + ((sid * 13) % 38))))
        for item in self.object_items:
            item.setVisible(self.layers["objects"])
        for item in self.collision_items:
            item.setVisible(self.layers["collision"])
        for item in self.tile_sprite_items:
            item.setVisible(self.layers["terrain"])
        for item in self.object_sprite_items:
            item.setVisible(self.layers["objects"])
        self.viewport().update()

    def set_layer(self, name: str, checked: bool):
        self.layers[name] = checked
        self._apply_layers()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        item = self.itemAt(event.position().toPoint())
        if item is not None and item.data(0):
            data = item.data(0)
            if data.get("kind") == "object":
                self.selected_object_index = int(data.get("index", -1))
                for outline in self.object_items:
                    is_selected = int((outline.data(0) or {}).get("index", -2)) == self.selected_object_index
                    outline.setBrush(QBrush(QColor(244, 215, 135, 38)) if is_selected else Qt.BrushStyle.NoBrush)
                    outline.setPen(QPen(QColor("#f4d787"), 1.5) if is_selected else Qt.PenStyle.NoPen)
                    outline.setZValue(4 if is_selected else 2)
            self.selection_changed.emit(data)
            return
        if self.map_doc:
            p = self.mapToScene(event.position().toPoint())
            x, y = int(p.x() // MAP_CELL_W), int(p.y() // MAP_CELL_H)
            if 0 <= x < self.map_doc["width"] and 0 <= y < self.map_doc["height"]:
                tile = next((t for t in self.map_doc["tiles"] if t["x"] == x and t["y"] == y), {})
                self.selection_changed.emit({"kind": "tile", "x": x, "y": y, **tile})

    def wheelEvent(self, event: QWheelEvent):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)


class CatalogPage(QWidget):
    resource_selected = Signal(str, dict)

    def __init__(self, title: str, catalog: dict[str, Any], parent=None):
        super().__init__(parent)
        self.title, self.catalog = title, catalog
        self.all_entities = categorized_entities(catalog, title)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {title.lower()}…")
        self.listing = QListWidget()
        layout.addWidget(self.search)
        layout.addWidget(self.listing, 1)
        self.search.textChanged.connect(self.populate)
        self.listing.currentItemChanged.connect(self._selected)
        self.populate()

    def populate(self):
        query = self.search.text().casefold().strip()
        rows = [(rid, ent) for rid, ent in self.all_entities
                if not query or query in (rid + " " + json.dumps(ent, ensure_ascii=False)).casefold()]
        self.listing.clear()
        for rid, ent in rows[:1500]:
            item = QListWidgetItem(f"{rid}   ·   {ent.get('kind','resource')}")
            item.setData(Qt.ItemDataRole.UserRole, rid)
            self.listing.addItem(item)
        if len(rows) > 1500:
            self.listing.addItem(QListWidgetItem(f"Showing first 1,500 of {len(rows)} matches; refine search."))

    def _selected(self, current, _previous):
        if current and current.data(Qt.ItemDataRole.UserRole):
            rid = current.data(Qt.ItemDataRole.UserRole)
            self.resource_selected.emit(rid, self.catalog["entities"].get(rid, {}))


class MapsPage(QWidget):
    map_selected = Signal(Path, dict)

    def __init__(self, projects: list[dict[str, Any]], catalog: dict[str, Any], client_root: Path | None, parent=None):
        super().__init__(parent)
        self.projects = projects
        self.catalog = catalog
        self.client_root = client_root
        self.sources: list[Path] = []
        self.source_labels: list[str] = []
        self.browser = QListWidget()
        for project in projects:
            for group, path in project["resolved_resources"].items():
                if group == "client_map":
                    candidates = [path] if path.is_file() else sorted(path.rglob("*.json"))
                    for candidate in candidates:
                        try:
                            if json.loads(candidate.read_text(encoding="utf-8")).get("format") == "darkeden-client-map":
                                self.sources.append(candidate)
                                self.source_labels.append(f"{project['name']}  /  {candidate.stem} · authored source")
                                self.browser.addItem(self.source_labels[-1])
                        except (OSError, json.JSONDecodeError):
                            continue
        if self.client_root:
            for resource_id, entity in sorted(catalog.get("entities", {}).items()):
                model = entity.get("map_model", {})
                if model.get("format") != "darkeden-client-map":
                    continue
                path = resolve_catalog_asset_path(entity, self.client_root)
                if path.is_file() and path.suffix.casefold() == ".map":
                    self.sources.append(path)
                    self.source_labels.append(f"Installed client  /  {path.stem} · Zone {model.get('zone_id')}")
                    self.browser.addItem(self.source_labels[-1])
        self.browser.currentRowChanged.connect(self._select_row)
        search = QLineEdit()
        search.setPlaceholderText("Search zones and projects…")
        search.textChanged.connect(self._filter_maps)
        self.canvas = MapCanvas()
        canvas_container = QWidget()
        cv = QVBoxLayout(canvas_container)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Select   ·   Pan: drag canvas   ·   Zoom: wheel"))
        toolbar.addStretch(1)
        self.layer_boxes = {}
        for name, caption in (("terrain", "Terrain / IDs"), ("objects", "Objects"), ("collision", "Collision")):
            check = QCheckBox(caption)
            check.setChecked(name != "collision")
            check.toggled.connect(lambda state, layer=name: self.canvas.set_layer(layer, state))
            self.layer_boxes[name] = check
            toolbar.addWidget(check)
        cv.addLayout(toolbar)
        cv.addWidget(self.canvas, 1)
        browser_panel = QWidget()
        browser_layout = QVBoxLayout(browser_panel)
        browser_layout.setContentsMargins(4, 4, 4, 4)
        browser_layout.addWidget(search)
        browser_layout.addWidget(self.browser, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(browser_panel)
        split.addWidget(canvas_container)
        split.setSizes([235, 900])
        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(split)
        self.browser.itemDoubleClicked.connect(lambda _item: self._select_row(self.browser.currentRow()))

    def _filter_maps(self, text: str):
        query = text.casefold().strip()
        for row in range(self.browser.count()):
            self.browser.item(row).setHidden(query not in self.browser.item(row).text().casefold())

    def _select_row(self, row: int):
        if not 0 <= row < len(self.sources):
            return
        path = self.sources[row]
        try:
            doc = load_map(path)
        except Exception as exc:
            QMessageBox.critical(self, "Map load failed", str(exc))
            return
        self.map_selected.emit(path, doc)


class MainWindow(QMainWindow):
    def __init__(self, options=None):
        super().__init__()
        self.setWindowTitle("Dark Eden Studio")
        self.resize(1500, 920)
        self.settings = self._read_settings()
        options = options or argparse.Namespace(catalog=None, client_root=None, client_source_root=None,
                                               server_root=None, projects_root=None)
        self.catalog_path = Path(options.catalog or self.settings.get("catalog", DEFAULT_CATALOG)).expanduser()
        saved_roots = self.settings.get("resource_roots", {})
        install_value = options.client_root or saved_roots.get("client-install") or self.settings.get("client_root")
        source_value = options.client_source_root or saved_roots.get("client-source")
        server_value = options.server_root or saved_roots.get("server")
        self.resource_roots = {key: Path(value).expanduser() for key, value in
                               (("server", server_value), ("client-source", source_value),
                                ("client-install", install_value)) if value}
        self.client_root = self.resource_roots.get("client-install")
        self.projects_root = Path(options.projects_root or self.settings.get("projects_root", PROJECT_ROOT)).expanduser()
        try:
            self.catalog = load_catalog(self.catalog_path)
        except Exception as exc:
            QMessageBox.critical(self, "Catalog load failed", f"{self.catalog_path}\n\n{exc}")
            self.catalog = {"entities": {}, "dependencies": [], "unresolved_references": []}
        self.projects = discover_projects(self.projects_root)
        # Logical project and generated roots come from each manifest. The
        # catalog stores paths relative to these roots, never checkout paths.
        self.resource_roots.update(project_resource_roots(self.projects))
        self._build_ui()
        self.statusBar().showMessage(f"Catalog: {len(self.catalog['entities']):,} resources · {len(self.projects)} project(s) loaded")
        self._select_default_map()

    def _read_settings(self):
        try:
            return json.loads(app_settings_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self):
        target = app_settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"catalog": str(self.catalog_path),
                                      "client_root": str(self.client_root) if self.client_root else "",
                                      "resource_roots": {key: str(path) for key, path in self.resource_roots.items()},
                                      "projects_root": str(self.projects_root)}, indent=2) + "\n", encoding="utf-8")

    def _build_ui(self):
        self._build_menus()
        top = QTabWidget()
        top.setDocumentMode(True)
        top.setMovable(False)
        self.tabs = top
        self.maps = MapsPage(self.projects, self.catalog, self.client_root)
        top.addTab(self.maps, "Maps")
        self.inspector = QTextEdit()
        self.inspector.setReadOnly(True)
        self.inspector.setPlaceholderText("Select a resource or map cell to inspect its decoded properties.")
        self.inspector.setMinimumWidth(300)
        for title in ("NPCs", "Monsters", "Items", "Quests", "Dialogue", "Assets"):
            page = CatalogPage(title, self.catalog)
            page.resource_selected.connect(self.show_resource)
            top.addTab(page, title)
        projects = QWidget()
        p_layout = QVBoxLayout(projects)
        self.project_list = QListWidget()
        for project in self.projects:
            self.project_list.addItem(f"{project['name']}   ·   {project['project_id']}   ·   {project['project_version']}")
        self.project_details = QTextEdit()
        self.project_details.setReadOnly(True)
        self.project_list.currentRowChanged.connect(self.show_project)
        p_layout.addWidget(self.project_list)
        p_layout.addWidget(self.project_details, 1)
        top.addTab(projects, "Projects")
        editor_split = QSplitter(Qt.Orientation.Horizontal)
        editor_split.addWidget(top)
        editor_split.addWidget(self.inspector)
        editor_split.setSizes([1120, 340])
        self.setCentralWidget(editor_split)

        dock = QDockWidget("Validation  |  Build output  |  Dependencies  |  Changes", self)
        dock.setObjectName("StudioOutputDock")
        self.output = QTabWidget()
        self.validation = QTextEdit(); self.validation.setReadOnly(True)
        self.build_output = QTextEdit(); self.build_output.setReadOnly(True)
        self.dependencies = QTreeWidget(); self.dependencies.setHeaderLabels(["Relationship", "Resource"])
        self.changes = QTextEdit("No edits are made by this inspection milestone."); self.changes.setReadOnly(True)
        for title, widget in (("Validation", self.validation), ("Build output", self.build_output),
                              ("Dependencies", self.dependencies), ("Changes", self.changes)):
            self.output.addTab(widget, title)
        dock.setWidget(self.output)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.maps.canvas.selection_changed.connect(self.show_map_selection)
        self.maps.map_selected.connect(self.show_map)

    def _build_menus(self):
        file_menu = self.menuBar().addMenu("File")
        open_map = QAction("Open map source…", self); open_map.triggered.connect(self.open_map)
        file_menu.addAction(open_map)
        file_menu.addSeparator()
        exit_action = QAction("Exit", self); exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)
        project_menu = self.menuBar().addMenu("Project")
        root_action = QAction("Set projects folder…", self); root_action.triggered.connect(self.choose_projects_root)
        project_menu.addAction(root_action)
        edit_menu = self.menuBar().addMenu("Edit")
        edit_menu.addAction("Undo", lambda: self.statusBar().showMessage("No pending edits in the inspection milestone."))
        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction("Fit map", lambda: self.maps.canvas.fitInView(self.maps.canvas.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio))
        tools_menu = self.menuBar().addMenu("Tools")
        catalog_action = QAction("Set resource catalog…", self); catalog_action.triggered.connect(self.choose_catalog)
        client_action = QAction("Set installed client root…", self); client_action.triggered.connect(self.choose_client_root)
        source_action = QAction("Set client source root…", self); source_action.triggered.connect(self.choose_client_source_root)
        server_action = QAction("Set server root…", self); server_action.triggered.connect(self.choose_server_root)
        tools_menu.addAction(catalog_action); tools_menu.addAction(client_action)
        tools_menu.addAction(source_action); tools_menu.addAction(server_action)
        tools_menu.addAction("Inspect dependencies for selected resource", self.inspect_current_dependencies)
        self.menuBar().addMenu("Help").addAction("About Dark Eden Studio", self.about)

    def _select_default_map(self):
        for i, path in enumerate(self.maps.sources):
            if path.stem.casefold() == "manghollow":
                self.maps.browser.setCurrentRow(i)
                break
        if self.maps.sources and self.maps.browser.currentRow() < 0:
            self.maps.browser.setCurrentRow(0)

    def show_map(self, path: Path, doc: dict[str, Any]):
        facts = {"source": str(path.relative_to(ROOT) if ROOT in path.parents else path),
                 "zone_id": doc["header"]["zone_id"], "width": doc["width"], "height": doc["height"],
                 "tile_count": len(doc["tiles"]), "object_count": len(doc["objects"]),
                 "nonempty_tile_count": sum(int(t["sprite_id"]) != 0xFFFF for t in doc["tiles"]),
                 "occupied_cells": sum(len(o.get("positions", [])) for o in doc["objects"]),
                 "render_mode": "diagnostic IDs / geometry; authentic sprite packs require catalog-linked installed assets"}
        map_resource_id = self._show_map_catalog_relationships(int(doc["header"]["zone_id"]), path)
        visuals = resolve_map_visual_resources(self.catalog, map_resource_id, self.resource_roots) if map_resource_id else {}
        self.maps.canvas.load_document(doc, visuals)
        if visuals:
            facts["render_mode"] = "active catalog-linked client sprites"
            install_root = self.resource_roots.get("client-install")
            facts["resolved_visual_resources"] = {
                name: (resource.relative_to(install_root).as_posix() if install_root and resource.is_relative_to(install_root)
                       else resource.name)
                for name, resource in visuals.items()
            }
        facts["render_warnings"] = list(self.maps.canvas.render_warnings)
        if map_resource_id:
            facts["catalog_compatibility_warnings"] = [
                {"field": item.get("field"), "reference": item.get("reference"), "reason": item.get("reason")}
                for item in self.catalog.get("unresolved_references", [])
                if item.get("source") == map_resource_id
            ]
        self.validation.setPlainText("MAP decoded with content_tools.maps.load_map_resource.\n\n" +
                                     json.dumps(facts, indent=2))
        self.build_output.setPlainText(f"Loaded {path.name} through the shared MAP codec. This milestone is read-only; no artifacts generated.")
        self.inspector.setPlainText(json.dumps(facts, indent=2))
        self.current_resource_id = None

    def _show_map_catalog_relationships(self, zone_id: int, path: Path):
        self.dependencies.clear()
        matches = []
        preferred = match_map_catalog_entity(self.catalog, zone_id, path.name)
        if not preferred:
            row = QTreeWidgetItem(["Catalog coverage", f"No client MAP asset for ZoneID {zone_id} in this catalog"])
            self.dependencies.addTopLevelItem(row)
            row = QTreeWidgetItem(["Next step", "Generate combined catalog with the installed client root"])
            self.dependencies.addTopLevelItem(row)
            return None
        self.current_resource_id = preferred
        neighbors = resource_neighbors(self.catalog, preferred)
        for group, key in (("Selected MAP dependencies", "dependencies"), ("Resources depending on MAP", "dependents")):
            parent = QTreeWidgetItem([group, preferred]); self.dependencies.addTopLevelItem(parent)
            for edge in neighbors[key]:
                child = QTreeWidgetItem([f"{edge.get('relation')} · {edge.get('status')}", str(edge.get("resource"))])
                child.setToolTip(0, self._dependency_tooltip(edge)); parent.addChild(child)
            parent.setExpanded(True)
        return preferred

    def show_map_selection(self, data: dict[str, Any]):
        self.inspector.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))

    def show_resource(self, rid: str, entity: dict[str, Any]):
        self.current_resource_id = rid
        self.inspector.setPlainText(json.dumps({"resource_id": rid, **entity}, ensure_ascii=False, indent=2))
        self.dependencies.clear()
        neighbors = resource_neighbors(self.catalog, rid)
        for group, key in (("Dependencies", "dependencies"), ("Dependents", "dependents")):
            parent = QTreeWidgetItem([group, ""]); self.dependencies.addTopLevelItem(parent)
            for edge in neighbors[key]:
                child = QTreeWidgetItem([f"{edge.get('relation')} · {edge.get('status')}", edge["resource"]])
                child.setToolTip(0, self._dependency_tooltip(edge)); parent.addChild(child)
            parent.setExpanded(True)
        self.validation.setPlainText(f"Selected {rid}\nKind: {entity.get('kind')}\nApplicable dependencies are listed in the Dependencies panel.")

    def show_project(self, row: int):
        if 0 <= row < len(self.projects):
            project = self.projects[row]
            data = {k: str(v) if isinstance(v, Path) else v for k, v in project.items() if k != "resolved_resources"}
            data["resolved_resources"] = {k: str(v) for k, v in project["resolved_resources"].items()}
            self.project_details.setPlainText(json.dumps(data, indent=2))

    def inspect_current_dependencies(self):
        if not getattr(self, "current_resource_id", None):
            self.statusBar().showMessage("Select a catalog resource or map that has a catalog match first.")
        else:
            self.output.setCurrentWidget(self.dependencies)

    def _dependency_tooltip(self, edge: dict[str, Any]) -> str:
        parts = [str(edge.get("evidence", ""))]
        resource_id = str(edge.get("resource", ""))
        entity = edge.get("entity", {})
        try:
            path = resolve_catalog_resource_path(resource_id, entity, self.resource_roots)
            parts.append(f"Configured path: {path}" if path.is_file() else f"Expected at: {path} (missing)")
        except ValueError:
            pass
        return "\n".join(part for part in parts if part)

    def open_map(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open client MAP source", str(PROJECT_ROOT), "Map source (*.json)")
        if not path:
            return
        try:
            doc = load_map(Path(path))
            self.show_map(Path(path), doc)
        except Exception as exc:
            QMessageBox.critical(self, "Map load failed", str(exc))

    def choose_projects_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose projects folder", str(self.projects_root))
        if path:
            self.projects_root = Path(path); self.projects = discover_projects(self.projects_root); self._save_settings()
            QMessageBox.information(self, "Projects", "Projects folder saved. Restart Studio to reload project manifests.")

    def choose_catalog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose unified resource catalog", str(self.catalog_path), "Catalog (*.json *.json.gz)")
        if path:
            try:
                catalog = load_catalog(Path(path))
            except Exception as exc:
                QMessageBox.critical(self, "Catalog load failed", str(exc)); return
            self.catalog_path, self.catalog = Path(path), catalog; self._save_settings()
            QMessageBox.information(self, "Catalog", "Catalog path saved. Restart Studio to reload all resource browsers.")

    def choose_client_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose installed client root (contains Data)", str(self.client_root or Path.home()))
        if path:
            self.client_root = Path(path)
            self.resource_roots["client-install"] = self.client_root
            self._save_settings()
            QMessageBox.information(self, "Client root", "Client root saved. Studio uses catalog source-relative paths beneath this root.")

    def choose_client_source_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose client source checkout root", str(self.resource_roots.get("client-source", Path.home())))
        if path:
            self.resource_roots["client-source"] = Path(path); self._save_settings()
            QMessageBox.information(self, "Client source root", "Client source root saved for resolving file:client-source catalog resources.")

    def choose_server_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose server checkout root", str(self.resource_roots.get("server", Path.home())))
        if path:
            self.resource_roots["server"] = Path(path); self._save_settings()
            QMessageBox.information(self, "Server root", "Server root saved for resolving file:server catalog resources.")

    def about(self):
        QMessageBox.information(self, "Dark Eden Studio", "Initial development milestone\n\nLoads real map sources and the unified resource catalog through shared content_tools codecs. Map texture preview requires active client asset relationships in the selected catalog.")

    def closeEvent(self, event):
        self._save_settings(); super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="Dark Eden Studio")
    parser.add_argument("--catalog", help="unified resource catalog JSON or gzip JSON")
    parser.add_argument("--client-root", help="installed client root containing Data/")
    parser.add_argument("--client-source-root", help="client source checkout root")
    parser.add_argument("--server-root", help="server checkout root")
    parser.add_argument("--projects-root", help="content project manifests root")
    options, qt_args = parser.parse_known_args()
    app = QApplication([sys.argv[0], *qt_args])
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QMainWindow, QWidget { background: #20252d; color: #e6e9ed; }
        QMenuBar, QMenu, QToolBar { background: #272e38; color: #e6e9ed; }
        QTabBar::tab { background: #2a313b; padding: 10px 20px; }
        QTabBar::tab:selected { background: #3b4b5e; border-bottom: 2px solid #d4b36b; }
        QLineEdit, QTextEdit, QListWidget, QTreeWidget { background: #141a21; border: 1px solid #39424e; }
        QDockWidget::title { background: #303945; padding: 6px; }
        QCheckBox { spacing: 5px; }
    """)
    window = MainWindow(options); window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
