"""Dark Eden Studio desktop shell. Resource data is loaded by content_tools."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt, QRectF, Signal, QTimer, QPointF, QThread
from PySide6.QtGui import (QAction, QColor, QBrush, QPainter, QPen, QWheelEvent, QPixmapCache,
                           QImage, QPixmap, QUndoCommand, QUndoStack, QMouseEvent, QIcon)
from PySide6.QtWidgets import (QApplication, QCheckBox, QDockWidget, QFileDialog,
    QGraphicsItem, QGraphicsRectItem, QGraphicsEllipseItem, QGraphicsSimpleTextItem,
    QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QSplitter, QTabWidget, QTextEdit, QToolBar, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QComboBox, QInputDialog, QPushButton, QProgressBar,
    QPlainTextEdit, QTableWidget, QScrollArea, QFormLayout, QGroupBox, QSpinBox, QDialog, QStackedWidget, QDialogButtonBox)

from core import (dialogue_branches, quest_item_names, categorized_entities, discover_projects, load_catalog, load_map,
                  resolve_catalog_asset_path,
                  resolve_catalog_resource_path,
                  resource_neighbors, map_graph_for_source, resolve_map_visual_resources,
                  project_resource_roots, map_server_overlay, catalog_entity_label,
                  resolve_creature_animation_directions, preview_creature_id, load_project_authored_resources,
                  save_project_authored_resource, _display_text_is_mojibake)
from story_canvas import StoryCanvas
from rendering import AnimationFrameSource, IndexedSpriteSource, sprite_rgba, provider_sprite_rgba
from resource_inspector import (ProjectResourceDialog, ResourceDetailsPanel,
                                MissionQuestEditorDialog, DynamicDialogueEditorDialog)
from content_tools.visual import rasterize_indexed_sprite
from content_tools.story_links import matches_translation
from content_tools.maps import save_map_document_source
from content_tools.visual import decode_offset_index
from content_tools.resources import write_resource_catalog
from content_tools.update_store import compile_checkpoint, export_checkpoint, read_checkpoint
from content_tools.maps import export_map_source
from content_tools.text_encoding import decode_legacy_text

DEFAULT_CATALOG = ROOT / "content/catalogs/resource-catalog.json.gz"
PROJECT_ROOT = ROOT / "content/projects"
# Project MAP object anchors use a 48x24-pixel tile stride (2:1), as confirmed
# by Mang Hollow's MAP object coordinates and the client's pixel-position path.
MAP_CELL_W, MAP_CELL_H = 48, 24


def tile_to_scene(x: int, y: int) -> QPointF:
    """Top-left of a MAP tile in the canvas' 2:1 pixel coordinate space."""
    return QPointF(int(x) * MAP_CELL_W, int(y) * MAP_CELL_H)


def scene_to_tile(point: QPointF) -> tuple[int, int]:
    """Map scene pixel coordinates to a tile by its half-open cell bounds."""
    return int(point.x() // MAP_CELL_W), int(point.y() // MAP_CELL_H)


class _DocumentEdit(QUndoCommand):
    def __init__(self, canvas: "MapCanvas", before: dict[str, Any], after: dict[str, Any], label: str,
                 paired_before: dict[str, Any] | None = None,
                 paired_after: dict[str, Any] | None = None):
        super().__init__(label)
        self.canvas = canvas
        self.before, self.after = copy.deepcopy(before), copy.deepcopy(after)
        self.paired_before = copy.deepcopy(paired_before if paired_before is not None else canvas.paired_collision_doc)
        self.paired_after = copy.deepcopy(paired_after if paired_after is not None else canvas.paired_collision_doc)

    def undo(self):
        self.canvas.paired_collision_doc = copy.deepcopy(self.paired_before)
        self.canvas.replace_document(self.before)

    def redo(self):
        self.canvas.paired_collision_doc = copy.deepcopy(self.paired_after)
        self.canvas.replace_document(self.after)


class _ObjectMoveEdit(QUndoCommand):
    """Undo record for an incremental drag; it never rebuilds the map scene."""
    def __init__(self, canvas: "MapCanvas", index: int, before: dict[str, Any],
                 after: dict[str, Any], dx: int, dy: int):
        super().__init__("Move map object")
        self.canvas, self.index = canvas, index
        self.before, self.after = copy.deepcopy(before), copy.deepcopy(after)
        self.dx, self.dy = dx * MAP_CELL_W, dy * MAP_CELL_H
        self.first_redo = True

    def undo(self):
        self.canvas._set_object_record(self.index, self.before, -self.dx, -self.dy)

    def redo(self):
        if self.first_redo:
            self.first_redo = False
            self.canvas._set_object_record(self.index, self.after, 0, 0)
            return
        self.canvas._set_object_record(self.index, self.after, self.dx, self.dy)


class _MapBaseLayerItem(QGraphicsItem):
    """Paint diagnostic tile fills on demand instead of one scene item per cell."""
    def __init__(self, document: dict[str, Any], tiles: dict[tuple[int, int], dict[str, Any]] | None = None):
        super().__init__()
        self.width, self.height = int(document["width"]), int(document["height"])
        self.tiles = tiles if tiles is not None else {
            (int(tile["x"]), int(tile["y"])): tile for tile in document["tiles"]}
        self.art_cells: set[tuple[int, int]] = set()
        self.bounds = QRectF(0, 0, self.width * MAP_CELL_W, self.height * MAP_CELL_H)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setZValue(0)
        self.setData(0, {"kind": "tile_layer"})

    def boundingRect(self):
        return self.bounds

    def paint(self, painter, option, widget=None):
        exposed = option.exposedRect.intersected(self.bounds)
        if exposed.isEmpty():
            return
        x0 = max(0, int(exposed.left() // MAP_CELL_W))
        y0 = max(0, int(exposed.top() // MAP_CELL_H))
        x1 = min(self.width, int(exposed.right() // MAP_CELL_W) + 1)
        y1 = min(self.height, int(exposed.bottom() // MAP_CELL_H) + 1)
        for y in range(y0, y1):
            for x in range(x0, x1):
                tile = self.tiles.get((x, y))
                if tile is None:
                    continue
                if (x, y) in self.art_cells:
                    continue
                sid = int(tile["sprite_id"])
                fill = QColor("#242d34") if sid == 0xFFFF else QColor.fromHsv(
                    (sid * 29) % 360, 34, 94 + ((sid * 13) % 38))
                painter.fillRect(QRectF(x * MAP_CELL_W, y * MAP_CELL_H,
                                        MAP_CELL_W, MAP_CELL_H), fill)


class _MapCollisionLayerItem(QGraphicsItem):
    """Draw collision tint in one exposed-region pass, independent of terrain."""
    def __init__(self, document: dict[str, Any], tiles: dict[tuple[int, int], dict[str, Any]] | None = None):
        super().__init__()
        self.width, self.height = int(document["width"]), int(document["height"])
        self.tiles = tiles if tiles is not None else {
            (int(tile["x"]), int(tile["y"])): tile for tile in document["tiles"]}
        self.bounds = QRectF(0, 0, self.width * MAP_CELL_W, self.height * MAP_CELL_H)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setZValue(2)
        self.setData(0, {"kind": "collision_layer"})

    def boundingRect(self):
        return self.bounds

    def paint(self, painter, option, widget=None):
        exposed = option.exposedRect.intersected(self.bounds)
        if exposed.isEmpty():
            return
        x0 = max(0, int(exposed.left() // MAP_CELL_W))
        y0 = max(0, int(exposed.top() // MAP_CELL_H))
        x1 = min(self.width, int(exposed.right() // MAP_CELL_W) + 1)
        y1 = min(self.height, int(exposed.bottom() // MAP_CELL_H) + 1)
        tint = QColor(220, 72, 74, 125)
        for y in range(y0, y1):
            for x in range(x0, x1):
                tile = self.tiles.get((x, y))
                if tile and int(tile.get("properties", 0)) & 0x07:
                    painter.fillRect(QRectF(x * MAP_CELL_W, y * MAP_CELL_H,
                                            MAP_CELL_W, MAP_CELL_H), tint)


def pick_object_hit(hits: list[QGraphicsItem], visible_sprite_indices: set[int]):
    """Return an opaque artwork hit, or an unavailable-art footprint fallback."""
    object_hits = [item for item in hits if item.data(0)
                   and item.data(0).get("kind") == "object"
                   and item.data(0).get("index") is not None]
    sprite = next((item for item in object_hits if isinstance(item, QGraphicsPixmapItem)), None)
    if sprite is not None:
        return sprite
    return next((item for item in object_hits
                 if int(item.data(0)["index"]) not in visible_sprite_indices), None)


def app_settings_path() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return base / "DarkEdenStudio" / "settings.json"


class ResourcePreparationWorker(QThread):
    progress = Signal(dict)
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, server_root: Path, client_roots: list[Path], workspace: Path,
                 export_maps: bool, force_rebuild: bool = False,
                 localization_root: Path | None = None):
        super().__init__()
        self.server_root, self.client_roots = Path(server_root), list(client_roots)
        self.workspace, self.export_maps = Path(workspace), bool(export_maps)
        self.force_rebuild = bool(force_rebuild)
        self.localization_root = Path(localization_root) if localization_root else None

    def run(self):
        try:
            workspace_resolved = self.workspace.expanduser().resolve()
            for source_root in [self.server_root, *self.client_roots,
                                *([self.localization_root] if self.localization_root else [])]:
                source_resolved = source_root.expanduser().resolve()
                if workspace_resolved == source_resolved or source_resolved in workspace_resolved.parents:
                    raise ValueError(f"resource workspace must be outside original resource root: {source_root}")
            self.workspace.mkdir(parents=True, exist_ok=True)
            self.progress.emit({"phase": "catalog", "message": "Building resource catalog"})
            catalog_path = self.workspace / "resource-catalog.json.gz"
            previous_catalog_hash = (_file_sha256(catalog_path)
                                     if catalog_path.is_file() and not self.force_rebuild else None)
            inventory = self.workspace / "cache" / "client-inventory.jsonl"
            map_models = self.workspace / "cache" / "decoded-map-models.jsonl"
            if self.force_rebuild:
                inventory.unlink(missing_ok=True)
                inventory.with_name(inventory.stem + ".relationships.jsonl").unlink(missing_ok=True)
                map_models.unlink(missing_ok=True)
                prepared = self.workspace / "prepared"
                if prepared.exists():
                    import shutil
                    shutil.rmtree(prepared)
                rendered_cache = self.workspace / "cache" / "rendered-sprites"
                if rendered_cache.exists():
                    import shutil
                    shutil.rmtree(rendered_cache)
            reused_hashes = 0
            def report_progress(event):
                nonlocal reused_hashes
                reused_hashes = max(reused_hashes, int(event.get("reused_hashes", 0)))
                self.progress.emit(dict(event))
            catalog = write_resource_catalog(
                self.server_root, catalog_path,
                self.client_roots or None,
                inspect_client_visuals=False,
                inventory_checkpoint=inventory if self.client_roots else None,
                inventory_batch_size=64,
                progress_callback=report_progress,
                map_model_checkpoint=map_models,
                localization_root=self.localization_root)
            catalog_hash = _file_sha256(catalog_path)
            exported, export_failures = (prepare_readable_maps(
                self.server_root, self.client_roots, self.workspace,
                force_rebuild=self.force_rebuild, progress_callback=self.progress.emit)
                if self.export_maps else (0, []))
            errors = list(export_failures)
            for resource_id, entity in catalog.get("entities", {}).items():
                model = entity.get("map_model", {})
                if model.get("decode_status") == "unresolved":
                    errors.append({"resource": resource_id,
                                   "file": entity.get("source", resource_id),
                                   "reason": model.get("reason", "map codec could not decode resource")})
            error_path = self.workspace / "preparation-errors.json"
            error_path.write_text(json.dumps(errors, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            summary = catalog.get("summary", {})
            inventory_summary = catalog.get("generated_from", {}).get("client_inventory", {})
            self.completed.emit({"catalog": str(catalog_path), "inventory": str(inventory),
                                 "entities": summary.get("entities", 0),
                                 "dependencies": summary.get("verified_dependencies", 0) + summary.get("inferred_dependencies", 0),
                                 "client_files": inventory_summary.get("entities", 0),
                                 "reused_hashes": reused_hashes,
                                 "readable_maps": exported,
                                 "map_export_failures": len(export_failures),
                                 "resource_failures": len(errors), "errors": str(error_path),
                                 "force_rebuild": self.force_rebuild,
                                 "catalog_changed": previous_catalog_hash != catalog_hash})
        except Exception as exc:
            self.failed.emit(str(exc))


def _map_resource_roots(server_root: Path, client_roots: list[Path]):
    """Yield the established root-relative map inputs, without decoding them."""
    yield "server", server_root, server_root / "data"
    for number, root in enumerate(client_roots, 1):
        if (root / "VS_UI" / "src" / "header" / "VS_UI_filepath.h").is_file():
            logical_root = "client-source"
            content_roots = [root / "English" / "Data", root / "DarkEden" / "Data"]
        elif root.name.casefold() == "data" and (root / "Info").is_dir():
            logical_root = "client-install"
            resource_root = root.parent
            content_roots = [root]
        else:
            data_dir = next((root / rel for rel in ("Data", "DARKEDEN/Data", "DARKEDEN/DARKEDEN/Data")
                             if (root / rel / "Info").is_dir()), None)
            logical_root = "client-install"
            resource_root = root
            content_roots = [data_dir] if data_dir else []
        if logical_root == "client-source":
            resource_root = root
        for content_root in content_roots:
            if content_root.is_dir():
                yield f"{logical_root}-{number}", resource_root, content_root


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_readable_maps(server_root: Path, client_roots: list[Path], workspace: Path,
                          force_rebuild: bool = False, progress_callback=None):
    """Incrementally decode supported map files into an isolated generated cache.

    The cache is deliberately outside project/source directories, so refreshes
    cannot overwrite authored edits. A manifest reconciles references globally
    and removes stale generated entries when their original files disappear.
    """
    workspace = Path(workspace)
    output_root = workspace / "prepared" / "readable"
    manifest_path = workspace / "prepared" / "map-cache-manifest.json"
    previous = {}
    if not force_rebuild and manifest_path.is_file():
        try:
            prior_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if prior_manifest.get("version") == 2:
                previous = prior_manifest.get("maps", {})
        except (OSError, ValueError):
            previous = {}
    jobs = []
    for label, root, content_root in _map_resource_roots(Path(server_root), list(client_roots)):
        for source in content_root.rglob("*"):
            if source.is_file() and source.suffix.casefold() in {".map", ".smp", ".ssi"}:
                relative = source.relative_to(root).as_posix()
                resource_id = f"file:{label.rsplit('-', 1)[0]}:{relative}"
                target_relative = (Path(label) / relative).as_posix() + ".json"
                jobs.append((resource_id, source, target_relative))
    current = {}
    errors = []
    exported = reused = 0
    total = len(jobs)
    for number, (resource_id, source, target_relative) in enumerate(jobs, 1):
        target = output_root / target_relative
        try:
            digest = _file_sha256(source)
            old = previous.get(resource_id, {})
            if (old.get("sha256") == digest and target.is_file() and
                    old.get("output_sha256") == _file_sha256(target)):
                reused += 1
            else:
                export_map_source(source, target)
                exported += 1
            current[resource_id] = {"sha256": digest, "output": target_relative,
                                    "output_sha256": _file_sha256(target)}
        except Exception as exc:
            reason = str(exc)
            try:
                target.unlink(missing_ok=True)
            except OSError as cleanup_error:
                reason += f"; stale generated output could not be removed: {cleanup_error}"
            errors.append({"resource": resource_id, "file": str(source), "reason": reason})
        if progress_callback:
            progress_callback({"phase": "readable_export", "files": number, "total": total,
                               "message": f"Prepared supported map resource {number:,} of {total:,}"})
    # Delete only paths recorded as generated by this cache, never user project files.
    for resource_id, row in previous.items():
        if resource_id not in current:
            stale = output_root / str(row.get("output", ""))
            try:
                stale.resolve().relative_to(output_root.resolve())
            except ValueError:
                continue
            if stale.is_file():
                try:
                    stale.unlink(missing_ok=True)
                except OSError as exc:
                    errors.append({"resource": resource_id, "file": str(stale),
                                   "reason": f"source was removed, but stale generated cache could not be removed: {exc}"})
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps({"format": "darkeden-prepared-map-cache", "version": 2,
                                         "maps": current}, sort_keys=True, indent=2) + "\n",
                             encoding="utf-8")
    for folder in sorted(output_root.rglob("*"), reverse=True):
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass
    return exported + reused, errors


def load_prepared_map_sources(workspace: Path) -> dict[str, Path]:
    manifest = Path(workspace) / "prepared" / "map-cache-manifest.json"
    root = Path(workspace) / "prepared" / "readable"
    try:
        rows = json.loads(manifest.read_text(encoding="utf-8")).get("maps", {})
    except (OSError, ValueError):
        return {}
    result = {}
    for resource_id, row in rows.items():
        relative = Path(str(row.get("output", "")))
        if relative.is_absolute() or ".." in relative.parts:
            continue
        candidate = root / relative
        if candidate.is_file():
            result[resource_id] = candidate
    return result


class RpkExtractionWorker(QThread):
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, archive: Path, unrar: Path, output: Path):
        super().__init__()
        self.archive, self.unrar, self.output = Path(archive), Path(unrar), Path(output)

    def run(self):
        import subprocess
        command = [sys.executable, "-m", "content_tools", "extract-rpk", str(self.archive),
                   "--unrar", str(self.unrar), "--output-dir", str(self.output)]
        try:
            result = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
            self.completed.emit(result.stdout.strip() or f"Extracted {self.archive.name} to {self.output}")
        except subprocess.CalledProcessError as exc:
            self.failed.emit((exc.stderr or exc.stdout or str(exc)).strip())


class MapCanvas(QGraphicsView):
    portal_requested = Signal(int, int)
    selection_changed = Signal(dict)
    hovered_tile = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.setBackgroundBrush(QColor("#10161d"))
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.map_doc: dict[str, Any] | None = None
        self.paired_collision_doc: dict[str, Any] | None = None
        self.visual_resources: dict[str, Path] = {}
        self.layers = {"terrain": True, "objects": True, "collision": False, "grid": False,
                       "npc": True, "monsters": True, "animations": True}
        self.mode = "select"
        self.undo_stack: QUndoStack | None = None
        self.terrain_brush = 0xFFFF
        self.collision_brush = 1
        self.selected: tuple[str, int, int] | None = None
        self.selected_object_index: int | None = None
        self._npc_drag_state: dict[str, Any] | None = None
        self.cell_items: dict[tuple[int, int], QGraphicsRectItem] = {}
        self.base_layer_item: _MapBaseLayerItem | None = None
        self.object_items: list[QGraphicsRectItem] = []
        self.collision_items: list[QGraphicsRectItem] = []
        self.tile_sprite_items = []
        self.object_sprite_items = []
        self.object_visuals: dict[int, list[QGraphicsItem]] = {}
        self.selection_art: QGraphicsRectItem | None = None
        self.footprint_items: list[QGraphicsRectItem] = []
        self.grid_items: list[QGraphicsRectItem] = []
        self.npc_items: list[QGraphicsItem] = []
        self.monster_items: list[QGraphicsItem] = []
        self.animation_items: list[QGraphicsItem] = []
        self.hover_item: QGraphicsRectItem | None = None
        self.object_animation_sources: dict[str, AnimationFrameSource] = {}
        self.authentic_tile_art = False
        self.render_warnings: list[str] = []
        self.persistent_render_cache: Path | None = None

    def load_document(self, document: dict[str, Any], visual_resources: dict[str, Path] | None = None,
                      server_overlay: dict[str, Any] | None = None,
                      paired_collision_doc: dict[str, Any] | None = None):
        self.map_doc = copy.deepcopy(document)
        self.paired_collision_doc = copy.deepcopy(paired_collision_doc)
        self.visual_resources = dict(visual_resources or {})
        self.server_overlay = copy.deepcopy(server_overlay or {})
        self.render_document(preserve_view=False)

    def replace_document(self, document: dict[str, Any]):
        self.map_doc = copy.deepcopy(document)
        self.render_document(preserve_view=True)

    def render_document(self, preserve_view: bool = True):
        document = self.map_doc
        if document is None:
            return
        old_transform = self.transform() if preserve_view else None
        old_center = self.mapToScene(self.viewport().rect().center()) if preserve_view else None
        self.selected = None
        self.selected_object_index = None
        self.cell_items.clear()
        self.object_items.clear()
        self.collision_items.clear()
        self.tile_sprite_items.clear()
        self.object_sprite_items.clear()
        self.object_visuals.clear()
        self.grid_items.clear()
        self.npc_items.clear(); self.monster_items.clear(); self.animation_items.clear()
        self.selection_art = None
        self.hover_item = None
        self.object_animation_sources.clear()
        self.authentic_tile_art = False
        self.render_warnings.clear()
        scene = self.scene()
        scene.clear()
        width, height = int(document["width"]), int(document["height"])
        tiles = {(int(t["x"]), int(t["y"])): t for t in document["tiles"]}
        self.base_layer_item = _MapBaseLayerItem(document, tiles)
        scene.addItem(self.base_layer_item)
        self.collision_layer_item = _MapCollisionLayerItem(document, tiles)
        scene.addItem(self.collision_layer_item)
        tile_provider = None
        object_provider = None
        shadow_provider = None
        visual_resources = self.visual_resources
        if visual_resources.get("tile_pack") and visual_resources.get("tile_index"):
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
                    pixmap_item = scene.addPixmap(self._sprite_pixmap(tile_provider, sid))
                    pixmap_item.setOffset(x * MAP_CELL_W, y * MAP_CELL_H)
                    # MAP tile records already define the artwork's pixel origin.
                    # Do not squash larger multi-cell tiles into a single cell.
                    pixmap_item.setZValue(1)
                    pixmap_item.setData(0, {"kind": "tile", "x": x, "y": y, **tile})
                    self.tile_sprite_items.append(pixmap_item)
                    self.base_layer_item.art_cells.add((x, y))
                except Exception:
                    self.render_warnings.append(f"Tile sprite {sid} at ({x}, {y}) could not be decoded.")
                    continue
            expected_art = sum(int(tile["sprite_id"]) != 0xFFFF for tile in tiles.values())
            self.authentic_tile_art = len(self.base_layer_item.art_cells) >= expected_art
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
            # Keep an invisible, non-empty hit shape for maps whose sprite pack
            # is unavailable; artwork-backed objects still use alpha hits.
            item.setBrush(QBrush(QColor(0, 0, 0, 0)))
            item.setPen(Qt.PenStyle.NoPen)
            item.setData(0, {"kind": "object", "index": index, **obj})
            item.setZValue(2)
            item.setToolTip(f"MAP object #{index} · sprite {obj['sprite_id']} · {len(positions)} occupied tiles")
            scene.addItem(item)
            self.object_items.append(item)
            self.object_visuals[index] = [item]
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
                    pixmap_item = scene.addPixmap(self._sprite_pixmap(provider, sprite_id))
                    pixmap_item.setOffset(base_x + x_offset, base_y + y_offset)
                    pixmap_item.setShapeMode(QGraphicsPixmapItem.ShapeMode.MaskShape)
                    pixmap_item.setZValue(sprite_z)
                    pixmap_item.setData(0, {"kind": "object", "index": index, **obj})
                    self.object_sprite_items.append(pixmap_item)
                    self.object_visuals[index].append(pixmap_item)
                    if object_type in (5, 6, 7):
                        self.animation_items.append(pixmap_item)
                except Exception as exc:
                    self.render_warnings.append(f"MAP object #{index} sprite {sprite_id} could not be decoded: {exc}")
                    pass
        self._add_server_overlay_items()
        scene.setSceneRect(0, 0, width * MAP_CELL_W, height * MAP_CELL_H)
        self.hover_item = QGraphicsRectItem(0, 0, MAP_CELL_W, MAP_CELL_H)
        self.hover_item.setBrush(QBrush(QColor(255, 231, 128, 45)))
        self.hover_item.setPen(QPen(QColor("#ffe780"), 1.5))
        self.hover_item.setZValue(20)
        self.hover_item.setVisible(False)
        scene.addItem(self.hover_item)
        self._apply_layers()
        if preserve_view and old_transform is not None and old_center is not None:
            self.setTransform(old_transform)
            self.centerOn(old_center)
        else:
            self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            QTimer.singleShot(0, lambda: self.fitInView(scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio))

    def update_server_overlay(self, server_overlay: dict[str, Any]):
        """Refresh NPC/population overlays without rebuilding map art and tile layers."""
        scene = self.scene()
        for item in self.npc_items + self.monster_items:
            if item.scene() is scene:
                scene.removeItem(item)
        self.npc_items.clear()
        self.monster_items.clear()
        self.server_overlay = copy.deepcopy(server_overlay or {})
        if self.map_doc is not None:
            self._add_server_overlay_items()
            self._apply_layers()

    def _add_server_overlay_items(self):
        document = self.map_doc
        if document is None:
            return
        scene = self.scene()
        width, height = int(document["width"]), int(document["height"])
        for npc in self.server_overlay.get("npcs", []):
            position = npc.get("position")
            if not position:
                continue
            x, y = int(position["x"]), int(position["y"])
            center = tile_to_scene(x, y) + QPointF(MAP_CELL_W / 2, MAP_CELL_H / 2)
            sprite_bounds = None
            frames = npc.get("visual_frames", [])
            if frames:
                for frame in frames:
                    try:
                        provider = IndexedSpriteSource(Path(frame["pack"]), Path(frame["index"]))
                        pixmap = scene.addPixmap(self._sprite_pixmap(
                            provider, int(frame["sprite_id"]), None,
                            tuple(frame["color_set_ids"])))
                        anchor = tile_to_scene(x, y) + QPointF(MAP_CELL_W / 2, MAP_CELL_H)
                        pixmap.setOffset(anchor.x() + int(frame["x_offset"]),
                                         anchor.y() + int(frame["y_offset"]))
                        pixmap.setShapeMode(QGraphicsPixmapItem.ShapeMode.MaskShape)
                        pixmap.setZValue(16); pixmap.setData(0, {"kind": "npc", **npc})
                        self.npc_items.append(pixmap)
                        bounds = pixmap.sceneBoundingRect()
                        sprite_bounds = bounds if sprite_bounds is None else sprite_bounds.united(bounds)
                    except Exception as exc:
                        self.render_warnings.append(f"NPC {npc.get('name')} preview could not be rendered: {exc}")
            if sprite_bounds is None:
                marker = QGraphicsEllipseItem(-8, -18, 16, 18)
                marker.setPos(center)
                reason = self.render_warnings[-1] if frames else npc.get("visual_status", "Missing NPC artwork")
                marker.setToolTip(str(reason))
                marker.setBrush(QBrush(QColor("#dc72bd"))); marker.setPen(QPen(QColor("#ffd5f1"), 1))
                marker.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
                marker.setZValue(15); marker.setData(0, {"kind": "npc", **npc})
                scene.addItem(marker); self.npc_items.append(marker)
            label = QGraphicsSimpleTextItem(str(npc.get("display_name") or npc.get("name", "NPC")))
            label.setBrush(QBrush(QColor("#ffd5f1")))
            if sprite_bounds is None:
                label.setPos(center)
            else:
                label.setPos(sprite_bounds.center().x(), sprite_bounds.top())
            # Keep the text and its gap in screen pixels, anchored to the artwork.
            gap = 21 if sprite_bounds is None else 3
            label.setTransform(label.transform().translate(
                -label.boundingRect().width() / 2, -label.boundingRect().height() - gap))
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            label.setZValue(17); label.setData(0, {"kind": "npc", **npc})
            scene.addItem(label); self.npc_items.append(label)
        if self.server_overlay.get("monsters"):
            region = QGraphicsRectItem(2, 2, max(0, width * MAP_CELL_W - 4), max(0, height * MAP_CELL_H - 4))
            region.setBrush(Qt.BrushStyle.NoBrush)
            region.setPen(QPen(QColor("#8fe2a1"), 2, Qt.PenStyle.DashLine))
            region.setZValue(5)
            region.setData(0, {"kind": "monster_spawn_region", "configured": self.server_overlay["monsters"],
                               "note": "Configured spawn population; not live monster positions."})
            scene.addItem(region); self.monster_items.append(region)
            grouped: dict[int, dict[str, Any]] = {}
            for entry in self.server_overlay["monsters"]:
                mtype = int(entry["mtype"])
                group = grouped.setdefault(mtype, {"name": entry["name"], "count": 0, "records": 0})
                group["count"] += int(entry.get("count", 0)); group["records"] += 1
            text = "Configured zone spawn population (not live positions) · " + ", ".join(
                f"{entry['count']} × {entry['name']} (MType {mtype})"
                for mtype, entry in sorted(grouped.items()))
            label = QGraphicsSimpleTextItem(text)
            label.setBrush(QBrush(QColor("#b7f0c4"))); label.setPos(8, 6); label.setZValue(15)
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            label.setData(0, {"kind": "monster_spawn_region", "configured": self.server_overlay["monsters"],
                              "note": "Configured spawn population; not live monster positions."})
            scene.addItem(label); self.monster_items.append(label)

    @staticmethod
    def _qimage(sprite: dict[str, Any]) -> QImage:
        width, height = int(sprite["width"]), int(sprite["height"])
        raw = sprite_rgba(sprite)
        return QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()

    def _sprite_pixmap(self, provider: IndexedSpriteSource, sprite_id: int,
                       sprite: dict[str, Any] | None = None,
                       color_set_ids: tuple[int, ...] | None = None) -> QPixmap:
        # Bump the raster namespace when pixel-format dispatch changes so a
        # persistent preview produced by an older renderer cannot mask fixes.
        key = (f"darkeden-raster-v2:{provider.pack_fingerprint}:{provider.index_fingerprint}:"
               f"{int(sprite_id)}:{tuple(color_set_ids or ())}")
        cached = QPixmapCache.find(key)
        if cached is not None:
            return cached
        persistent = None
        if self.persistent_render_cache is not None:
            cache_name = hashlib.sha256(key.encode("utf-8")).hexdigest() + ".png"
            persistent = self.persistent_render_cache / cache_name
            if persistent.is_file():
                pixmap = QPixmap(str(persistent))
                if not pixmap.isNull():
                    try:
                        os.utime(persistent, None)
                    except OSError:
                        pass
                    QPixmapCache.insert(key, pixmap)
                    return pixmap
        sprite = sprite or provider.get(sprite_id)
        if color_set_ids is None:
            if provider.pack_path.suffix.casefold() == ".sspk":
                raw = provider_sprite_rgba(provider, sprite)
                image = QImage(raw, int(sprite["width"]), int(sprite["height"]),
                               int(sprite["width"]) * 4, QImage.Format.Format_RGBA8888).copy()
            else:
                image = self._qimage(sprite)
        else:
            raw = rasterize_indexed_sprite(sprite, tuple(color_set_ids))
            image = QImage(raw, int(sprite["width"]), int(sprite["height"]),
                           int(sprite["width"]) * 4, QImage.Format.Format_RGBA8888).copy()
        pixmap = QPixmap.fromImage(image)
        QPixmapCache.insert(key, pixmap)
        if persistent is not None:
            persistent.parent.mkdir(parents=True, exist_ok=True)
            temp = persistent.with_suffix(".partial.png")
            if pixmap.save(str(temp), "PNG"):
                temp.replace(persistent)
                self._persistent_cache_write_count = getattr(self, "_persistent_cache_write_count", 0) + 1
                if self._persistent_cache_write_count % 128 == 0:
                    self._trim_persistent_render_cache()
        return pixmap

    def _trim_persistent_render_cache(self, max_bytes: int = 512 * 1024 * 1024):
        """Bound persistent raster thumbnails; source packs remain authoritative."""
        if self.persistent_render_cache is None:
            return
        try:
            entries = sorted((path.stat().st_mtime_ns, path, path.stat().st_size)
                             for path in self.persistent_render_cache.glob("*.png"))
            total = sum(size for _, _, size in entries)
            for _mtime, path, size in entries:
                if total <= max_bytes:
                    break
                path.unlink(missing_ok=True)
                total -= size
        except OSError:
            return

    def drawForeground(self, painter: QPainter, rect: QRectF):
        if self.mode == "portal" and self.paired_collision_doc:
            painter.save()
            painter.setPen(QPen(QColor("#77ffef"), 2))
            for cell in self.paired_collision_doc["cells"]:
                if "portal" in cell:
                    painter.drawEllipse(QRectF(cell["x"] * MAP_CELL_W, cell["y"] * MAP_CELL_H,
                                               MAP_CELL_W, MAP_CELL_H))
            painter.restore()
        if not self.layers.get("grid", False) or not self.map_doc:
            return
        painter.save()
        painter.setPen(QPen(QColor(210, 220, 230, 75), 0))
        exposed = rect.intersected(self.sceneRect())
        left = max(0, int(exposed.left() // MAP_CELL_W))
        top = max(0, int(exposed.top() // MAP_CELL_H))
        right = min(int(self.map_doc["width"]), int(exposed.right() // MAP_CELL_W) + 1)
        bottom = min(int(self.map_doc["height"]), int(exposed.bottom() // MAP_CELL_H) + 1)
        for x in range(left, right + 1):
            painter.drawLine(x * MAP_CELL_W, top * MAP_CELL_H, x * MAP_CELL_W, bottom * MAP_CELL_H)
        for y in range(top, bottom + 1):
            painter.drawLine(left * MAP_CELL_W, y * MAP_CELL_H, right * MAP_CELL_W, y * MAP_CELL_H)
        painter.restore()

    def _apply_layers(self):
        if self.base_layer_item:
            self.base_layer_item.setVisible(self.layers["terrain"])
        if getattr(self, "collision_layer_item", None):
            self.collision_layer_item.setVisible(self.layers["collision"])
        for item in self.object_items:
            item.setVisible(self.layers["objects"])
        for item in self.collision_items:
            item.setVisible(self.layers["collision"])
        for item in self.tile_sprite_items:
            item.setVisible(self.layers["terrain"])
        for item in self.object_sprite_items:
            item.setVisible(self.layers["objects"])
        for item in self.npc_items:
            item.setVisible(self.layers.get("npc", True))
        for item in self.monster_items:
            item.setVisible(self.layers.get("monsters", True))
        for item in self.animation_items:
            item.setVisible(self.layers.get("animations", True))
        self.viewport().update()

    def set_layer(self, name: str, checked: bool):
        self.layers[name] = checked
        self._apply_layers()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton or (event.button() == Qt.MouseButton.LeftButton and self.mode == "pan"):
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            forwarded = QMouseEvent(event.type(), event.position(), Qt.MouseButton.LeftButton,
                                    event.buttons() | Qt.MouseButton.LeftButton, event.modifiers())
            super().mousePressEvent(forwarded)
            return
        if event.button() != Qt.MouseButton.LeftButton or not self.map_doc:
            return
        point = self.mapToScene(event.position().toPoint())
        x, y = scene_to_tile(point)
        if not (0 <= x < self.map_doc["width"] and 0 <= y < self.map_doc["height"]):
            return
        if self.mode == "portal":
            self.portal_requested.emit(x, y)
            return
        if self.mode in {"terrain", "collision", "collision_erase"}:
            self._stroke_before = copy.deepcopy(self.map_doc)
            self._stroke_paired_before = copy.deepcopy(self.paired_collision_doc)
            self._stroke_mode = self.mode
            self._stroke_changed = False
            self._paint_tile(x, y)
            self._stroke_changed = True
            self.viewport().grabMouse()
            return
        if self.mode == "place_object" and getattr(self, "place_template", None):
            self.place_object_at(x, y)
            return
        scene_hits = self.items(event.position().toPoint())
        server_hit = next((item for item in scene_hits
                           if item.data(0) and (item.data(0).get("kind") == "npc" or
                              (item.data(0).get("kind") == "monster_spawn_region" and
                               isinstance(item, QGraphicsSimpleTextItem)))), None)
        if server_hit is not None:
            self.selected_object_index = None
            hit_data = server_hit.data(0)
            if (self.mode in {"select", "move"} and hit_data.get("kind") == "npc" and
                    str(hit_data.get("resource_id", "")).startswith("project-resource:") and
                    hit_data.get("position")):
                self._npc_drag_state = {"resource_id": str(hit_data["resource_id"]),
                                         "start": point,
                                         "start_position": copy.deepcopy(hit_data["position"]),
                                         "applied": (0, 0), "moved": False}
            else:
                self._npc_drag_state = None
            self.selection_changed.emit(server_hit.data(0))
            return
        hits = scene_hits
        # Occupied cells are not the visible artwork. Prefer sprite alpha masks;
        # use the footprint only where the corresponding sprite is unavailable.
        visible_indices = {int(item.data(0)["index"]) for item in self.object_sprite_items if item.isVisible()}
        clicked = pick_object_hit(hits, visible_indices)
        if clicked is not None:
            data = clicked.data(0)
            index = int(data["index"])
            self.select_object(index, clicked)
            self._drag_start = point
            self._drag_moved = False
            self._drag_applied = (0, 0)
            return
        tile = next((t for t in self.map_doc["tiles"] if int(t["x"]) == x and int(t["y"]) == y), {})
        self.selected_object_index = None
        self.selection_changed.emit({"kind": "tile", "x": x, "y": y, **tile})

    def select_object(self, index: int, hit_item=None):
        self.selected_object_index = index
        for outline in self.object_items:
            is_selected = int((outline.data(0) or {}).get("index", -2)) == index
            outline.setPen(QPen(QColor("#f4d787"), 1.5, Qt.PenStyle.DashLine) if is_selected else Qt.PenStyle.NoPen)
            outline.setBrush(QBrush(QColor(244, 215, 135, 24)) if is_selected else Qt.BrushStyle.NoBrush)
        if self.selection_art and self.selection_art.scene():
            self.scene().removeItem(self.selection_art)
        self.selection_art = None
        if hit_item and isinstance(hit_item, QGraphicsPixmapItem):
            # Outline only nontransparent pixels, instead of the sprite's full
            # storage rectangle; the occupied tile footprint remains separate.
            rect = hit_item.mapToScene(hit_item.shape().boundingRect()).boundingRect()
            self.selection_art = QGraphicsRectItem(rect)
            self.selection_art.setBrush(Qt.BrushStyle.NoBrush)
            self.selection_art.setPen(QPen(QColor("#ffe780"), 1.5))
            self.selection_art.setZValue(19)
            self.scene().addItem(self.selection_art)
        obj = self.map_doc["objects"][index]
        self.selection_changed.emit({"kind": "object", "index": index, **obj,
                                     "visible_bounds": self.selection_art.rect().getRect() if self.selection_art else None,
                                     "occupied_cells": obj.get("positions", [])})

    def _translate_object_visuals(self, index: int, dx: float, dy: float):
        for item in self.object_visuals.get(index, []):
            item.moveBy(dx, dy)
        if self.selected_object_index == index and self.selection_art is not None:
            self.selection_art.moveBy(dx, dy)

    def _set_object_record(self, index: int, record: dict[str, Any], dx: float, dy: float):
        if self.map_doc is None or not 0 <= index < len(self.map_doc["objects"]):
            return
        self._translate_object_visuals(index, dx, dy)
        self.map_doc["objects"][index] = copy.deepcopy(record)
        for item in self.object_visuals.get(index, []):
            data = dict(item.data(0) or {})
            data.update(record)
            item.setData(0, data)

    def _paint_tile(self, x: int, y: int):
        tile = next((item for item in self.map_doc["tiles"]
                     if int(item["x"]) == x and int(item["y"]) == y), None)
        if tile is None:
            return
        if self.mode == "terrain":
            tile["sprite_id"] = int(self.terrain_brush)
        elif self.mode == "collision":
            tile["properties"] = int(tile.get("properties", 0)) | int(self.collision_brush)
        elif self.mode == "collision_erase":
            tile["properties"] = int(tile.get("properties", 0)) & ~int(self.collision_brush)
        if self.mode in {"collision", "collision_erase"} and self.paired_collision_doc:
            paired_cell = next((cell for cell in self.paired_collision_doc.get("cells", [])
                                if int(cell["x"]) == x and int(cell["y"]) == y), None)
            if paired_cell is not None:
                paired_cell["flags"] = int(tile["properties"])
        self.selection_changed.emit({"kind": "tile", **tile})

    def mouseMoveEvent(self, event):
        if self.mode == "pan" or (event.buttons() & Qt.MouseButton.MiddleButton):
            super().mouseMoveEvent(event)
            return
        if self.map_doc:
            point = self.mapToScene(event.position().toPoint())
            x, y = scene_to_tile(point)
            if 0 <= x < self.map_doc["width"] and 0 <= y < self.map_doc["height"]:
                self.hover_item.setRect(x * MAP_CELL_W, y * MAP_CELL_H, MAP_CELL_W, MAP_CELL_H)
                self.hover_item.setVisible(True)
                self.hovered_tile.emit(x, y)
                if self.mode in {"terrain", "collision", "collision_erase"} and event.buttons() & Qt.MouseButton.LeftButton:
                    self._paint_tile(x, y)
                    self._stroke_changed = True
                elif event.buttons() & Qt.MouseButton.LeftButton and self._npc_drag_state is not None:
                    drag = self._npc_drag_state
                    if (point - drag["start"]).manhattanLength() > 5:
                        drag["moved"] = True
                    if drag["moved"]:
                        start_x, start_y = scene_to_tile(drag["start"])
                        target = (x - start_x, y - start_y)
                        position = drag["start_position"]
                        target_x, target_y = int(position["x"]) + target[0], int(position["y"]) + target[1]
                        if 0 <= target_x < self.map_doc["width"] and 0 <= target_y < self.map_doc["height"]:
                            prior_x, prior_y = drag["applied"]
                            dx, dy = target[0] - prior_x, target[1] - prior_y
                            for item in self.npc_items:
                                item_data = item.data(0) or {}
                                if str(item_data.get("resource_id", "")) == drag["resource_id"]:
                                    item.moveBy(dx * MAP_CELL_W, dy * MAP_CELL_H)
                            drag["applied"] = target
                elif event.buttons() & Qt.MouseButton.LeftButton and self.selected_object_index is not None:
                    if (point - self._drag_start).manhattanLength() > 5:
                        self._drag_moved = True
                    if self._drag_moved:
                        start_x, start_y = scene_to_tile(self._drag_start)
                        target_x, target_y = x - start_x, y - start_y
                        obj = self.map_doc["objects"][self.selected_object_index]
                        points = obj.get("positions", [])
                        valid = points and all(0 <= int(p["x"]) + target_x < self.map_doc["width"] and
                                               0 <= int(p["y"]) + target_y < self.map_doc["height"]
                                               for p in points)
                        if valid:
                            prior_x, prior_y = getattr(self, "_drag_applied", (0, 0))
                            self._translate_object_visuals(self.selected_object_index,
                                (target_x - prior_x) * MAP_CELL_W,
                                (target_y - prior_y) * MAP_CELL_H)
                            self._drag_applied = (target_x, target_y)
                self.setToolTip(f"Tile ({x}, {y})")
            else:
                self.hover_item.setVisible(False)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton or self.dragMode() == QGraphicsView.DragMode.ScrollHandDrag:
            super().mouseReleaseEvent(event)
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            return
        if event.button() == Qt.MouseButton.LeftButton and self.map_doc:
            if self._npc_drag_state is not None:
                drag = self._npc_drag_state
                if drag["moved"]:
                    npc = next((row for row in self.server_overlay.get("npcs", [])
                                if str(row.get("resource_id")) == drag["resource_id"]), None)
                    if npc is not None:
                        updated = copy.deepcopy(npc)
                        dx, dy = drag["applied"]
                        updated_position = dict(updated.get("position") or drag["start_position"])
                        updated_position["x"] = int(drag["start_position"]["x"]) + dx
                        updated_position["y"] = int(drag["start_position"]["y"]) + dy
                        updated["position"] = updated_position
                        self.server_overlay["npcs"] = [updated if row is npc else row
                                                        for row in self.server_overlay.get("npcs", [])]
                        for item in self.npc_items:
                            item_data = dict(item.data(0) or {})
                            if str(item_data.get("resource_id", "")) == drag["resource_id"]:
                                item_data.update(updated)
                                item.setData(0, item_data)
                        self.selection_changed.emit({"kind": "npc", **updated})
                self._npc_drag_state = None
                return
            if getattr(self, "_stroke_changed", False):
                self.viewport().releaseMouse()
                before = self._stroke_before
                after = copy.deepcopy(self.map_doc)
                paired_after = copy.deepcopy(self.paired_collision_doc)
                self.map_doc = before
                self.paired_collision_doc = self._stroke_paired_before
                self._push_change(before, after, "Paint map tiles",
                                  self._stroke_paired_before, paired_after)
                self._stroke_changed = False
                return
            if self.selected_object_index is not None and getattr(self, "_drag_moved", False):
                index = self.selected_object_index
                dx, dy = getattr(self, "_drag_applied", (0, 0))
                if dx or dy:
                    before = copy.deepcopy(self.map_doc["objects"][index])
                    after = copy.deepcopy(before)
                    after["pixel_x"] = int(after["pixel_x"]) + dx * MAP_CELL_W
                    after["pixel_y"] = int(after["pixel_y"]) + dy * MAP_CELL_H
                    after["positions"] = [{**p, "x": int(p["x"]) + dx, "y": int(p["y"]) + dy}
                                           for p in after.get("positions", [])]
                    self.map_doc["objects"][index] = after
                    if self.undo_stack is not None:
                        self.undo_stack.push(_ObjectMoveEdit(self, index, before, after, dx, dy))
                    self.selection_changed.emit({"kind": "object", "index": index, **after,
                                                 "occupied_cells": after.get("positions", [])})
            self._drag_moved = False

    def leaveEvent(self, event):
        if self.hover_item:
            self.hover_item.setVisible(False)
        super().leaveEvent(event)

    def _push_change(self, before, after, label, paired_before=None, paired_after=None):
        if self.undo_stack is not None:
            self.undo_stack.push(_DocumentEdit(self, before, after, label, paired_before, paired_after))
        else:
            if paired_after is not None:
                self.paired_collision_doc = copy.deepcopy(paired_after)
            self.replace_document(after)

    def duplicate_selected(self):
        if self.map_doc is None or self.selected_object_index is None:
            return
        before = copy.deepcopy(self.map_doc)
        duplicate = copy.deepcopy(self.map_doc["objects"][self.selected_object_index])
        points = duplicate.get("positions", [])
        if not points:
            return
        dx, dy = 1, 1
        while any(not (0 <= int(p["x"]) + dx < self.map_doc["width"] and
                       0 <= int(p["y"]) + dy < self.map_doc["height"]) for p in points):
            dx, dy = -1, -1
            break
        if any(not (0 <= int(p["x"]) + dx < self.map_doc["width"] and
                    0 <= int(p["y"]) + dy < self.map_doc["height"]) for p in points):
            return
        duplicate["pixel_x"] += dx * MAP_CELL_W
        duplicate["pixel_y"] += dy * MAP_CELL_H
        duplicate["positions"] = [{**p, "x": int(p["x"]) + dx, "y": int(p["y"]) + dy} for p in points]
        duplicate["instance_id"] = max((int(o["instance_id"]) for o in self.map_doc["objects"]), default=0) + 1
        self.map_doc["objects"].append(duplicate)
        self._push_change(before, self.map_doc, "Duplicate map object")

    def delete_selected(self):
        if self.map_doc is None or self.selected_object_index is None:
            return
        before = copy.deepcopy(self.map_doc)
        self.map_doc["objects"].pop(self.selected_object_index)
        self._push_change(before, self.map_doc, "Delete map object")

    def place_object_at(self, x: int, y: int):
        if self.map_doc is None or not getattr(self, "place_template", None):
            return
        template = self.place_template
        footprint = template.get("positions", [])
        if not footprint:
            return
        left = min(int(p["x"]) for p in footprint)
        top = min(int(p["y"]) for p in footprint)
        dx, dy = x - left, y - top
        moved = [{**p, "x": int(p["x"]) + dx, "y": int(p["y"]) + dy} for p in footprint]
        if any(not (0 <= p["x"] < self.map_doc["width"] and 0 <= p["y"] < self.map_doc["height"]) for p in moved):
            return
        before = copy.deepcopy(self.map_doc)
        placed = copy.deepcopy(template)
        placed["pixel_x"] = int(placed["pixel_x"]) + dx * MAP_CELL_W
        placed["pixel_y"] = int(placed["pixel_y"]) + dy * MAP_CELL_H
        placed["positions"] = moved
        placed["instance_id"] = max((int(o["instance_id"]) for o in self.map_doc["objects"]), default=0) + 1
        self.map_doc["objects"].append(placed)
        self._push_change(before, self.map_doc, "Place map object")

    def wheelEvent(self, event: QWheelEvent):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)


class CatalogPage(QWidget):
    resource_selected = Signal(str, dict)
    create_requested = Signal(str)
    duplicate_requested = Signal(str, str, dict)

    def __init__(self, title: str, catalog: dict[str, Any],
                 project_entities: list[tuple[str, dict[str, Any]]] | None = None,
                 parent=None, defer_load: bool = False):
        super().__init__(parent)
        self.title, self.catalog = title, catalog
        self.project_entities = list(project_entities or [])
        self.display_language = "English"
        self.all_entities = []
        self._search_rows: list[tuple[str, dict[str, Any], str, str]] = []
        self._initialized = not defer_load
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {title.lower()}…")
        self.result_count = QLabel()
        self.listing = QListWidget()
        actions = QHBoxLayout()
        self.create_button = QPushButton(f"New {title[:-1] if title.endswith('s') else title}")
        self.duplicate_button = QPushButton("Duplicate selected into project")
        self._supports_authoring = title in {"NPCs", "Monsters", "Items", "Quests", "Dialogue"}
        self.create_button.setEnabled(self._supports_authoring)
        self.duplicate_button.setEnabled(False)
        actions.addWidget(self.create_button); actions.addWidget(self.duplicate_button)
        layout.addWidget(self.search)
        actions.addWidget(self.result_count, 1)
        layout.addLayout(actions)
        layout.addWidget(self.listing, 1)
        self.search.textChanged.connect(self.populate)
        self.listing.currentItemChanged.connect(self._selected)
        self.create_button.clicked.connect(lambda: self.create_requested.emit(self.title))
        self.duplicate_button.clicked.connect(self._duplicate_selected)
        if self._initialized:
            self._load_index()

    def _load_index(self):
        self.all_entities = categorized_entities(self.catalog, self.title, self.project_entities)
        self._reindex()
        self.populate()

    def ensure_loaded(self):
        if not self._initialized:
            self._initialized = True
            self._load_index()

    def _reindex(self):
        """Build the searchable display index once per catalog/language update."""
        self._search_rows = []
        for rid, entity in self.all_entities:
            label = catalog_entity_label(self.catalog, rid, entity, self.display_language)
            search_text = f"{rid} {label} {json.dumps(entity, ensure_ascii=False, default=str)}".casefold()
            self._search_rows.append((rid, entity, label, search_text))

    def populate(self):
        if not self._initialized:
            return
        query = self.search.text().casefold().strip()
        rows = [row for row in self._search_rows if not query or query in row[3]]
        self.listing.clear()
        for rid, ent, label, _search_text in rows[:1500]:
            # The stable identity remains in UserRole and the advanced details
            # view. Avoid exposing legacy-encoded identity suffixes as the
            # primary label; they can be unreadable even when a locale name is
            # available.
            provenance = ent.get("_studio_resource", {})
            origin = f" · Project: {provenance['project_name']}" if provenance else ""
            item = QListWidgetItem(f"{label}   ·   {ent.get('kind','resource')}{origin}")
            item.setToolTip(f"Resource identity: {rid}")
            item.setData(Qt.ItemDataRole.UserRole, rid)
            self.listing.addItem(item)
        self.result_count.setText(f"{len(rows):,} resources" +
                                  (f" · showing first 1,500" if len(rows) > 1500 else ""))
        if len(rows) > 1500:
            self.listing.addItem(QListWidgetItem(f"Showing first 1,500 of {len(rows)} matches; refine search."))

    def set_display_language(self, language: str):
        self.display_language = language
        if self._initialized:
            self._reindex()
            self.populate()

    def _selected(self, current, _previous):
        self.duplicate_button.setEnabled(self._supports_authoring and
                                         bool(current and current.data(Qt.ItemDataRole.UserRole)))
        if current and current.data(Qt.ItemDataRole.UserRole):
            rid = current.data(Qt.ItemDataRole.UserRole)
            entity = self.catalog.get("entities", {}).get(rid)
            if entity is None:
                entity = next((item for item_id, item in self.project_entities if item_id == rid), {})
            self.resource_selected.emit(rid, entity)

    def _duplicate_selected(self):
        current = self.listing.currentItem()
        if not current or not current.data(Qt.ItemDataRole.UserRole):
            return
        rid = str(current.data(Qt.ItemDataRole.UserRole))
        entity = self.catalog.get("entities", {}).get(rid)
        if entity is None:
            entity = next((item for item_id, item in self.project_entities if item_id == rid), None)
        if entity:
            self.duplicate_requested.emit(self.title, rid, entity)

    def set_project_entities(self, project_entities: list[tuple[str, dict[str, Any]]]):
        self.project_entities = list(project_entities)
        if self._initialized:
            self._load_index()


def mission_flow(title, giver, eligibility, objective, reward, target_field="target", count=None):
    steps = [(title or "Quest", "title_edit"),
             ("Talk to " + (giver or "quest giver"), "npc"),
             ("Check eligibility · " + eligibility, "race"),
             ("Offer mission · player selects quest", "start_dialogue"),
             ("Complete objective · " + objective, target_field)]
    if count is not None:
        steps.append((f"Required count · {count}", "goal"))
    steps.extend([("Turn in · check active quest is complete", "turn_in"),
                  ("Grant reward · " + reward, "reward_item")])
    return [(i - 1 if i else None, label, field) for i, (label, field) in enumerate(steps)]




class StoryPage(CatalogPage):
    """Searchable shelf with a flow outline and an in-place project editor."""
    open_step = Signal(str, str, dict, str)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        shelf = QWidget()
        shelf.setLayout(self.layout())
        root = QVBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split)
        split.addWidget(shelf)
        self.shelf = shelf
        if self.title == "Quests":
            self.mission_type = QComboBox()
            for label, table in (("Hunt monsters", "MonsterKillQuestInfo"),
                                 ("Gather items", "GatherItemQuestInfo"),
                                 ("Meet an NPC", "MeetNPCQuestInfo"),
                                 ("Play a mini-game", "MiniGameQuestInfo")):
                self.mission_type.addItem(label, table)
            self.mission_type.setToolTip("Objective for a new quest")
            shelf.layout().insertWidget(1, self.mission_type)
        self.duplicate_button.hide()
        self.outline = QWidget()
        split.addWidget(self.outline)
        split.setStretchFactor(1, 1)
        split.setSizes([290, 720])
        layout = QVBoxLayout(self.outline)
        self.heading = QLabel("Select a resource")
        self.heading.setWordWrap(True)
        self.heading.setStyleSheet("font-size:20px;font-weight:bold;padding:8px")
        layout.addWidget(self.heading)
        self.flow = StoryCanvas()
        self.editor = None
        self.saving = False
        self.filter_text = self.search.text()
        layout.addWidget(self.flow)
        self.step_note = QLabel()
        self.step_note.setWordWrap(True)
        self.step_note.hide()
        layout.addWidget(self.step_note)
        self.action = QPushButton("Edit selected step")
        layout.addWidget(self.action)
        self.selection = None
        self.action.setEnabled(False)
        self.action.clicked.connect(self.edit_step)
        self.flow.activated.connect(self.edit_step)
        self.resource_selected.connect(self.describe)
        self.listing.currentItemChanged.connect(self._clear_flow_if_empty)

    def leave_editor(self):
        if not self.editor or self.saving:
            return True
        if self.editor_dirty and QMessageBox.question(self, "Unsaved draft",
                "Discard your changes to this draft and continue?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Discard:
            return False
        self.editor.reject()
        return True

    def _selected(self, current, previous):
        if current != previous and self.editor and not self.leave_editor():
            blocked = self.listing.blockSignals(True)
            self.listing.setCurrentItem(previous)
            self.listing.blockSignals(blocked)
            return
        super()._selected(current, previous)

    def populate(self):
        if getattr(self, "editor", None) and not self.leave_editor():
            blocked = self.search.blockSignals(True)
            self.search.setText(self.filter_text)
            self.search.blockSignals(blocked)
            return
        self.filter_text = self.search.text()
        super().populate()

    def _clear_flow_if_empty(self, current, previous):
        if current is None:
            self.selection = None
            self.step_note.hide()
            self.heading.setText("Select a resource")
            self.flow.clear()
            self.action.setEnabled(False)

    def describe(self, rid, entity):
        self.step_note.hide()
        self.selection = (rid, entity)
        self.action.setEnabled(True)
        self.heading.setText(catalog_entity_label(self.catalog, rid, entity, self.display_language))
        self.flow.clear()
        nodes = []
        def node(parent, label, field):
            nodes.append((None if parent is self.flow else parent, str(label), field))
            return len(nodes) - 1
        data = entity.get("data", {})
        if self.title == "Dialogue":
            model = entity.get("dialogue_model", {})
            source = entity.get("_studio_resource", {}).get("source_resource_id") or rid
            self.english = {}
            edges = (self.catalog["_outgoing"].get(source, []) if "_outgoing" in self.catalog
                     else self.catalog.get("dependencies", []))
            for edge in edges:
                if edge.get("from") != source or edge.get("relation") != "has_script_translation_candidate":
                    continue
                row = self.catalog["entities"].get(edge.get("to"), {}).get("data", {})
                key = "choice_index" if "choice_index" in row else "dialogue_index"
                if row.get("english") and row.get(key) is not None:
                    self.english[(key, str(row[key]))] = row
            def caption(raw, key, index):
                native = decode_legacy_text(raw)
                candidate = self.english.get((key, str(index)), {})
                if self.display_language == "English" and candidate and (
                        not entity.get("_studio_resource") or matches_translation(native, candidate.get("source"))):
                    exact = matches_translation(native, candidate.get("source"))
                    return candidate["english"] + ("" if exact else "  (English candidate)")
                return native
            parts = model.get("subject_segments") or [data.get("Subject") or ""]
            prompt = node(self.flow, "\n".join(caption(t, "dialogue_index", i) for i,t in enumerate(parts)) or "NPC greeting", "prompt")
            branches = dialogue_branches(self.catalog, entity)
            for index, choice in enumerate(model.get("content_segments", [])):
                answer = node(prompt, caption(choice, "choice_index", index), f"answer_{index}")
                if index < len(branches):
                    branch = branches[index]
                    node(answer, DynamicDialogueEditorDialog.action_label(branch.get("action", ""), branch.get("target", "")), f"action_{index}")
            node(prompt, "+ Add response", "add_choice")
        else:
            model = entity.get("quest_model", {})
            giver = model.get("starting_npc", {})
            owner = data.get("NPC") or (giver.get("name") if isinstance(giver, dict) else "")
            owner_label = decode_legacy_text(owner)
            owner_id = giver.get("entity_id") if isinstance(giver, dict) else None
            if owner_id in self.catalog.get("entities", {}):
                owner_label = catalog_entity_label(self.catalog, owner_id, self.catalog["entities"][owner_id], self.display_language)
            if model.get("format") == "database_mission_quest":
                objective = (model.get("objectives") or [{}])[0]
                target = objective.get("type", "Objective").replace("_", " ").capitalize()
                if objective.get("type") == "gather_item":
                    key = f"{data.get('TargetIClass')}:{data.get('TargetIType')}"
                    target = "Gather " + quest_item_names(self.catalog).get(key, key)
                elif objective.get("type") == "kill_monster":
                    target = f"Hunt monster appearance {data.get('TargetSType')}"
                elif objective.get("type") == "meet_npc":
                    target = f"Meet NPC {data.get('TargetNPCID')}"
                race = {"0": "Slayer", "1": "Vampire", "2": "Ousters"}.get(str(data.get("Race")), "Unknown race")
                reward = entity.get("related_records", {}).get("item_reward", {})
                key = f"{reward.get('IClass')}:{reward.get('IType')}"
                nodes = mission_flow(self.heading.text(), owner_label,
                    f"{race} · Grades {data.get('MinGrade', '?')}–{data.get('MaxGrade', '?')}",
                    target, quest_item_names(self.catalog).get(key, f"Reward group {data.get('RewardClass', '?')}"),
                    count=data.get("Goal"))
            else:
                start = node(self.flow, "Quest giver   ·   " + (owner_label or "Unspecified"), "npc")
                eligibility = model.get("eligibility", {})
                if isinstance(eligibility, dict) and "Race" in eligibility:
                    race = {"0": "Slayer", "1": "Vampire", "2": "Ousters"}.get(str(eligibility["Race"]), "Unknown race")
                    node(start, f"{race}  ·  Grades {eligibility.get('MinGrade', '?')}–{eligibility.get('MaxGrade', '?')}", "race")
                for step in model.get("objectives", []):
                    if isinstance(step, dict):
                        objective = step.get("type", step.get("tag", "Objective"))
                        title = {"kill_monster": "Hunt monsters", "gather_item": "Gather items",
                                 "meet_npc": "Meet an NPC", "mini_game": "Play a mini-game"}.get(objective, objective)
                        card = node(start, title, "target")
                        for key, value in step.items():
                            if key not in {"type", "tag"} and value is not None:
                                node(card, f"{key.replace('_', ' ').capitalize()}   {value}", "goal" if key == "count" else "target")
                reward = node(start, "Reward", "reward_item")
                if "RewardClass" in data:
                    node(reward, f"Reward group   {data['RewardClass']}", "reward_item")
        self.flow.draw(nodes, sequential=self.title == "Quests" and model.get("format") == "database_mission_quest")
        self.action.setText("Edit properties" if entity.get("_studio_resource") else "Copy to project and edit")

    def edit_step(self, field=""):
        field = field if isinstance(field, str) else ""
        notes = {
            "start_dialogue": "The client shows this NPC’s eligible missions. Selecting one requests acceptance. The server checks that the player can start another mission.",
            "turn_in": "The reward interaction checks the player’s active mission and its success condition. This mission definition has no separate turn-in text field.",
        }
        self.step_note.setText(notes.get(field, ""))
        self.step_note.setVisible(field in notes)
        if field in notes:
            return
        if self.editor:
            self.focus_field(self.editor, field)
        elif self.selection:
            self.open_step.emit(self.title, *self.selection, field)

    def embed(self, dialog, save, field):
        self.editor = dialog
        self.action.setText("All properties")
        self.action.setEnabled(True)
        timer = QTimer(dialog)
        timer.setSingleShot(True)
        def redraw():
            if self.editor is not dialog:
                return
            if isinstance(dialog, DynamicDialogueEditorDialog):
                nodes = [(None, dialog.prompt.toPlainText() or "NPC greeting", "prompt")]
                for row in range(dialog.choices.rowCount()):
                    choice = dialog.choices.item(row, 1)
                    action = dialog.choices.cellWidget(row, 2)
                    target = dialog.choices.cellWidget(row, 3)
                    if choice and action and target:
                        field = f"answer_{row}"
                        branch = len(nodes)
                        nodes.append((0, choice.text() or "New response", field))
                        caption = dialog.action_label(action.currentText(), target.currentData() or target.currentText())
                        nodes.append((branch, caption, f"action_{row}"))
                nodes.append((0, "+ Add response", "add_choice"))
            elif isinstance(dialog, MissionQuestEditorDialog):
                objective = dialog.target.currentText() if dialog.target else f"Mini-game {dialog.game_type.value()}"
                nodes = mission_flow(dialog.title_edit.text(), dialog.npc.currentText(),
                    f"{dialog.race.currentText()} · Grades {dialog.min_grade.value()}–{dialog.max_grade.value()}",
                    objective or "Choose an objective", dialog.reward_item.currentText() or f"Reward group {dialog.reward_class.value()}",
                    "target" if dialog.target else "game_type",
                    dialog.goal.value() if "Goal" in dialog.original["data"] else None)
            else:
                return
            self.flow.draw(nodes, sequential=isinstance(dialog, MissionQuestEditorDialog))
            self.heading.setText(dialog.windowTitle())
        timer.timeout.connect(redraw)
        self.editor_dirty = False
        def changed(*_):
            self.editor_dirty = True
            timer.start(150)
        for cls, signal in ((QLineEdit, "textChanged"), (QPlainTextEdit, "textChanged"),
                            (QComboBox, "currentTextChanged"), (QSpinBox, "valueChanged"),
                            (QCheckBox, "toggled"), (QTableWidget, "cellChanged")):
            for widget in dialog.findChildren(cls):
                getattr(widget, signal).connect(changed)
        if hasattr(dialog, "choices"):
            dialog.choices.model().rowsInserted.connect(changed)
            dialog.choices.model().rowsRemoved.connect(changed)
        timer.start(0)
        self.create_button.setEnabled(False)
        dialog.setWindowFlags(Qt.WindowType.Widget)
        self.properties.setWidget(dialog)
        self.properties.show()
        self.show_properties()
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.accepted.disconnect()
        def finish():
            self.editor = None
            self.properties.takeWidget()
            dialog.deleteLater()
            self.create_button.setEnabled(True)
            self.show_properties()
            if self.selection:
                self.describe(*self.selection)
            else:
                self._clear_flow_if_empty(None, None)
        def commit():
            self.saving = True
            try:
                if save():
                    finish()
            finally:
                self.saving = False
        buttons.accepted.connect(commit)
        dialog.rejected.connect(finish)
        dialog.show()
        self.focus_field(dialog, field)

    def focus_field(self, dialog, field):
        if field.startswith("action_") and hasattr(dialog, "choices"):
            row = int(field.split("_")[1])
            if 0 <= row < dialog.choices.rowCount():
                dialog.choices.setCurrentCell(row, 2)
                action = dialog.choices.cellWidget(row, 2)
                action.setFocus()
                self.properties.ensureWidgetVisible(dialog.choices)
        if field.startswith("answer_") and hasattr(dialog, "choices"):
            row = int(field.split("_")[1])
            dialog.choices.setCurrentCell(row, 1)
            if dialog.choices.item(row, 1):
                dialog.choices.editItem(dialog.choices.item(row, 1))
        target = getattr(dialog, field, None)
        if isinstance(dialog, MissionQuestEditorDialog):
            for group in dialog.findChildren(QGroupBox):
                group.setVisible(not field or (target is not None and group.isAncestorOf(target)))
        if isinstance(target, QWidget):
            target.setFocus()
            if field == "add_choice":
                target.click()
            scroll = dialog.findChild(QScrollArea)
            if scroll:
                scroll.ensureWidgetVisible(target)
            self.properties.ensureWidgetVisible(target)


class MapsPage(QWidget):
    map_selected = Signal(Path, dict)
    display_language_changed = Signal(str)
    MAX_ASSET_ROWS = 300

    def __init__(self, projects: list[dict[str, Any]], catalog: dict[str, Any], client_root: Path | None,
                 prepared_sources: dict[str, Path] | None = None, render_cache: Path | None = None, parent=None):
        super().__init__(parent)
        self.projects = projects
        self.catalog = catalog
        self.client_root = client_root
        self.prepared_sources = dict(prepared_sources or {})
        self.prepared_for_path: dict[Path, Path] = {}
        self.sources: list[Path] = []
        self.source_labels: list[str] = []
        self.current_path: Path | None = None
        self.current_paired_path: Path | None = None
        self.before_map_change = None
        self.display_language = "English"
        self.current_source_root: Path | None = None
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
                    prepared = self.prepared_sources.get(resource_id)
                    suffix = " · prepared cache" if prepared and prepared.is_file() else ""
                    self.source_labels.append(f"Installed client  /  {path.stem} · Zone {model.get('zone_id')}{suffix}")
                    if prepared and prepared.is_file():
                        self.prepared_for_path[path.resolve()] = prepared
                    self.browser.addItem(self.source_labels[-1])
        self.browser.currentRowChanged.connect(self._select_row)
        search = QLineEdit()
        search.setPlaceholderText("Search zones and projects…")
        search.textChanged.connect(self._filter_maps)
        self.canvas = MapCanvas()
        self.canvas.persistent_render_cache = Path(render_cache) if render_cache else None
        canvas_container = QWidget()
        cv = QVBoxLayout(canvas_container)
        toolbar = QHBoxLayout()
        self.tool_select = QComboBox()
        for label, mode in (("Select / Move", "select"), ("Paint terrain", "terrain"),
                            ("Paint collision", "collision"), ("Erase collision", "collision_erase"),
                            ("Place object", "place_object"),
                            ("Pan canvas", "pan"), ("Edit portal", "portal")):
            self.tool_select.addItem(label, mode)
        self.tool_select.currentIndexChanged.connect(lambda: self.canvas.viewport().update())
        self.tool_select.currentIndexChanged.connect(lambda i: setattr(self.canvas, "mode", self.tool_select.itemData(i)))
        toolbar.addWidget(self.tool_select)
        toolbar.addWidget(QLabel("Drag objects to move · Wheel to zoom"))
        self.coordinate_label = QLabel("Tile: —")
        self.canvas.hovered_tile.connect(lambda x, y: self.coordinate_label.setText(f"Tile: ({x}, {y})"))
        toolbar.addWidget(self.coordinate_label)
        toolbar.addWidget(QLabel("Names:"))
        self.display_language_select = QComboBox()
        self.display_language_select.addItem("English", "English")
        self.display_language_select.addItem("Source", "Source")
        self.display_language_select.currentIndexChanged.connect(self._change_display_language)
        toolbar.addWidget(self.display_language_select)
        self.grid_box = QCheckBox("Tile grid")
        self.grid_box.toggled.connect(lambda state: self.canvas.set_layer("grid", state))
        toolbar.addWidget(self.grid_box)
        duplicate_button = QPushButton("Duplicate")
        duplicate_button.clicked.connect(self.canvas.duplicate_selected)
        delete_button = QPushButton("Delete")
        delete_button.clicked.connect(self.canvas.delete_selected)
        toolbar.addWidget(duplicate_button); toolbar.addWidget(delete_button)
        place_button = QPushButton("Place selected asset")
        place_button.clicked.connect(self._begin_object_placement)
        toolbar.addWidget(place_button)
        collision_bits = QPushButton("Collision flags…")
        collision_bits.clicked.connect(self._choose_collision_flags)
        toolbar.addWidget(collision_bits)
        toolbar.addStretch(1)
        self.layer_boxes = {}
        for name, caption in (("terrain", "Terrain / IDs"), ("objects", "Objects"), ("collision", "Collision")):
            check = QCheckBox(caption)
            check.setChecked(name != "collision")
            check.toggled.connect(lambda state, layer=name: self.canvas.set_layer(layer, state))
            self.layer_boxes[name] = check
            toolbar.addWidget(check)
        for name, caption in (("npc", "NPCs"), ("monsters", "Monster spawns")):
            check = QCheckBox(caption); check.setChecked(True)
            check.toggled.connect(lambda state, layer=name: self.canvas.set_layer(layer, state))
            self.layer_boxes[name] = check; toolbar.addWidget(check)
        animations = QCheckBox("Animations"); animations.setChecked(True)
        animations.toggled.connect(lambda state: self.canvas.set_layer("animations", state))
        self.layer_boxes["animations"] = animations; toolbar.addWidget(animations)
        cv.addLayout(toolbar)
        cv.addWidget(self.canvas, 1)
        browser_panel = QWidget()
        browser_layout = QVBoxLayout(browser_panel)
        browser_layout.setContentsMargins(4, 4, 4, 4)
        browser_layout.addWidget(search)
        self.zone_button = QPushButton("Zone settings…")
        self.zone_button.setEnabled(False)
        browser_layout.addWidget(self.zone_button)
        browser_layout.addWidget(self.browser, 2)
        browser_layout.addWidget(QLabel("Map asset IDs"))
        self.asset_category = QComboBox()
        for label, kind in (("All categories", "all"), ("Terrain tiles", "terrain"),
                            ("Static objects", "object"), ("Animated objects", "animation"),
                            ("NPCs", "npc"), ("Monsters", "monster")):
            self.asset_category.addItem(label, kind)
        self.asset_category.currentIndexChanged.connect(self._populate_asset_list)
        browser_layout.addWidget(self.asset_category)
        self.asset_search = QLineEdit(); self.asset_search.setPlaceholderText("Filter map assets…")
        self.asset_list = QListWidget()
        self.asset_search.textChanged.connect(self._populate_asset_list)
        browser_layout.addWidget(self.asset_search)
        browser_layout.addWidget(self.asset_list, 1)
        self.asset_list.currentItemChanged.connect(self._asset_selected)
        self.asset_list.itemDoubleClicked.connect(lambda _item: self._begin_object_placement())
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

    def _change_display_language(self, index: int):
        self.display_language = str(self.display_language_select.itemData(index) or "English")
        self.display_language_changed.emit(self.display_language)
        if 0 <= self.browser.currentRow() < len(self.sources):
            self._select_row(self.browser.currentRow())

    def _select_row(self, row: int):
        if not 0 <= row < len(self.sources):
            return
        path = self.sources[row]
        if (self.current_path is not None and path.resolve() != self.current_path.resolve() and
                self.before_map_change is not None and not self.before_map_change()):
            return
        try:
            prepared = self.prepared_for_path.get(path.resolve())
            doc = load_map(prepared if prepared and prepared.is_file() else path)
        except Exception as exc:
            QMessageBox.critical(self, "Map load failed", str(exc))
            return
        self.current_path = path
        self.current_paired_path = None
        self.current_source_root = path.parent
        for project in self.projects:
            client_group = project.get("resolved_resources", {}).get("client_map")
            server_group = project.get("resolved_resources", {}).get("server_maps")
            if not client_group or not server_group:
                continue
            try:
                path.resolve().relative_to(Path(client_group).resolve())
            except ValueError:
                continue
            client_group, server_group = Path(client_group), Path(server_group)
            self.current_source_root = client_group.parent if client_group.name.casefold() == "client" else client_group
            if path.name.casefold().endswith(".map.json"):
                paired_name = path.name[:-len(".map.json")] + ".smp.json"
                candidate = next((item for item in server_group.rglob("*.json")
                                  if item.name.casefold() == paired_name.casefold()), None)
                if candidate:
                    self.current_paired_path = candidate
            break
        self.asset_ids = sorted({int(t["sprite_id"]) for t in doc["tiles"] if int(t["sprite_id"]) != 0xFFFF})
        self.object_asset_ids = sorted({int(o["sprite_id"]) for o in doc["objects"] if int(o["sprite_id"]) != 0xFFFF})
        self.map_selected.emit(path, doc)
        self.asset_sources = {}
        for role, pack_key, index_key in (("terrain", "tile_pack", "tile_index"),
                                         ("object", "object_pack", "object_index")):
            pack, index = self.canvas.visual_resources.get(pack_key), self.canvas.visual_resources.get(index_key)
            if pack and index and pack.is_file() and index.is_file():
                try:
                    count = len(decode_offset_index(index.read_bytes(), index.suffix[1:])["offsets"])
                    self.asset_sources[role] = (pack, index, range(count))
                except Exception:
                    pass
        self._populate_asset_list()

    def _populate_asset_list(self, _text=""):
        if not hasattr(self, "asset_ids"):
            return
        query = self.asset_search.text().casefold().strip()
        selected_category = self.asset_category.currentData() if hasattr(self, "asset_category") else "all"
        self.asset_list.clear()
        terrain_ids = self.asset_sources.get("terrain", (None, None, self.asset_ids))[2]
        object_ids = self.asset_sources.get("object", (None, None, self.object_asset_ids))[2]
        rows: list[tuple[str, Any, str]] = (
            [("terrain", sid, f"Terrain tile · sprite {sid}") for sid in terrain_ids] +
            [("object", sid, f"Static object · sprite {sid}") for sid in object_ids]
        )
        if self.canvas.map_doc:
            animations = sorted({(int(obj.get("type", -1)), int(obj.get("extra", {}).get("frame_id", -1)))
                                 for obj in self.canvas.map_doc.get("objects", [])
                                 if int(obj.get("type", -1)) in (5, 6, 7)
                                 and int(obj.get("extra", {}).get("frame_id", -1)) >= 0})
            rows.extend(("animation", {"object_type": obj_type, "frame_id": frame_id},
                         f"Animated object · frame set {frame_id}")
                        for obj_type, frame_id in animations)
        overlay = getattr(self.canvas, "server_overlay", {})
        rows.extend(("npc", npc, f"NPC · {npc.get('display_name') or npc.get('name')} · identity {npc.get('npc_id')}")
                    for npc in overlay.get("npcs", []))
        monster_groups: dict[int, dict[str, Any]] = {}
        for monster in overlay.get("monsters", []):
            mtype = int(monster["mtype"])
            item = monster_groups.setdefault(mtype, {**monster, "count": 0, "source_groups": []})
            item["count"] += int(monster.get("count", 0)); item["source_groups"].append(monster)
        rows.extend(("monster", monster,
                     f"{monster.get('name')} · configured {monster.get('count')} · MType {mtype} · "
                     f"{len(monster.get('source_groups', []))} spawn record(s)")
                    for mtype, monster in sorted(monster_groups.items()))
        matches = [row for row in rows
                   if (selected_category == "all" or row[0] == selected_category)
                   and (not query or query in row[2].casefold())]
        for kind, value, label in matches[:self.MAX_ASSET_ROWS]:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, (kind, value))
            self.asset_list.addItem(item)
        if len(matches) > self.MAX_ASSET_ROWS:
            more = QListWidgetItem(f"Showing {self.MAX_ASSET_ROWS} of {len(matches)} matches; refine search.")
            more.setFlags(Qt.ItemFlag.NoItemFlags)
            self.asset_list.addItem(more)

    def _asset_selected(self, current, previous):
        if previous:
            previous.setIcon(QIcon())
        if not current:
            return
        kind, value = current.data(Qt.ItemDataRole.UserRole)
        image = None
        if kind in {"terrain", "object"}:
            source = self.asset_sources.get(kind)
            if source:
                sprite = IndexedSpriteSource(source[0], source[1]).get(int(value))
                image = QImage(sprite_rgba(sprite), int(sprite["width"]), int(sprite["height"]),
                               int(sprite["width"]) * 4, QImage.Format.Format_RGBA8888).copy()
        elif kind == "animation":
            object_type, frame_id = int(value["object_type"]), int(value["frame_id"])
            pack_key = "shadow_animation_pack" if object_type == 6 else "animation_pack"
            sprite_key = "shadow_pack" if object_type == 6 else "object_pack"
            source = self.canvas.object_animation_sources.get(pack_key)
            resources = self.canvas.visual_resources
            frame = source.first_frame(frame_id) if source else None
            if frame and resources.get(sprite_key) and resources.get("shadow_index" if object_type == 6 else "object_index"):
                index_key = "shadow_index" if object_type == 6 else "object_index"
                sprite = IndexedSpriteSource(resources[sprite_key], resources[index_key]).get(int(frame["sprite_id"]))
                image = QImage(sprite_rgba(sprite), int(sprite["width"]), int(sprite["height"]),
                               int(sprite["width"]) * 4, QImage.Format.Format_RGBA8888).copy()
        elif kind in {"npc", "monster"}:
            frames = value.get("visual_frames", [])
            if frames:
                frame = frames[0]
                sprite = IndexedSpriteSource(Path(frame["pack"]), Path(frame["index"])).get(int(frame["sprite_id"]))
                raw = rasterize_indexed_sprite(sprite, tuple(frame["color_set_ids"]))
                image = QImage(raw, int(sprite["width"]), int(sprite["height"]),
                               int(sprite["width"]) * 4, QImage.Format.Format_RGBA8888).copy()
        if image is not None:
            current.setIcon(QIcon(QPixmap.fromImage(image).scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio,
                                                                  Qt.TransformationMode.SmoothTransformation)))
        if kind == "terrain":
            self.canvas.terrain_brush = int(value)
            self.tool_select.setCurrentIndex(self.tool_select.findData("terrain"))
        elif kind == "object":
            self.canvas.place_template = next((copy.deepcopy(o) for o in self.canvas.map_doc.get("objects", [])
                                               if int(o.get("sprite_id", -1)) == int(value)), None) if self.canvas.map_doc else None

    def _begin_object_placement(self):
        if getattr(self.canvas, "place_template", None) is None:
            QMessageBox.information(self, "Choose an object asset", "Select an Object sprite ID from the map asset list first.")
            return
        self.tool_select.setCurrentIndex(self.tool_select.findData("place_object"))

    def _choose_collision_flags(self):
        value, accepted = QInputDialog.getInt(self, "Collision flags", "Properties byte (decimal):",
                                              int(self.canvas.collision_brush), 1, 255)
        if accepted:
            self.canvas.collision_brush = value


class MainWindow(QMainWindow):
    def __init__(self, options=None):
        super().__init__()
        self.setWindowTitle("Dark Eden Studio")
        self.resize(1500, 920)
        self.current_map_path: Path | None = None
        self.settings = self._read_settings()
        options = options or argparse.Namespace(catalog=None, client_root=None, client_source_root=None,
                                               server_root=None, projects_root=None)
        self.resource_workspace = Path(self.settings.get(
            "resource_workspace", Path.home() / "DarkEdenStudioWorkspace")).expanduser()
        self.configuration = options if getattr(options, "managed", False) else None
        self.change_folders = False
        self.restart_configuration = False
        self.resume_configuration = None
        if self.configuration:
            self.resource_workspace = options.workspace / "prepared-configurations" / options.foundation / options.key
        prepared_catalog = self.resource_workspace / "resource-catalog.json.gz"
        default_catalog = (prepared_catalog if prepared_catalog.is_file()
                           else self.settings.get("catalog", DEFAULT_CATALOG))
        self.catalog_path = Path(prepared_catalog if self.configuration else options.catalog or default_catalog).expanduser()
        saved_roots = self.settings.get("resource_roots", {})
        install_value = options.client_root or saved_roots.get("client-install") or self.settings.get("client_root")
        source_value = options.client_source_root or saved_roots.get("client-source")
        server_value = options.server_root or saved_roots.get("server")
        localization_value = saved_roots.get("localization") or (ROOT / "localization" if (ROOT / "localization").is_dir() else None)
        self.resource_roots = {key: Path(value).expanduser() for key, value in
                               (("server", server_value), ("client-source", source_value),
                                ("client-install", install_value), ("localization", localization_value)) if value}
        if self.configuration:
            self.resource_roots = {"server": options.server_root, "client-install": options.client_root}
            if (ROOT / "localization").is_dir():
                self.resource_roots["localization"] = ROOT / "localization"
        self.client_root = self.resource_roots.get("client-install")
        self.projects_root = Path(options.projects_root or self.settings.get("projects_root", PROJECT_ROOT)).expanduser()
        self.prepared_maps_enabled = bool(self.settings.get("prepared_maps", True))
        self.pending_project_edits: dict[str, dict[str, Any]] = {}
        try:
            self.catalog = ({"entities": {}, "dependencies": [], "unresolved_references": []}
                            if self.configuration and not prepared_catalog.exists() else load_catalog(self.catalog_path))
        except Exception as exc:
            QMessageBox.critical(self, "Catalog load failed", f"{self.catalog_path}\n\n{exc}")
            self.catalog = {"entities": {}, "dependencies": [], "unresolved_references": []}
        self.projects = discover_projects(self.projects_root)
        if self.configuration:
            self.projects = [p for p in self.projects if p["project_id"] == options.active]
        try:
            self.project_authored_resources = load_project_authored_resources(self.projects)
            self.project_resource_errors = []
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.project_authored_resources = []
            self.project_resource_errors = [str(exc)]
        self.authored_resource_by_id = dict(self.project_authored_resources)
        # Logical project and generated roots come from each manifest. The
        # catalog stores paths relative to these roots, never checkout paths.
        self.resource_roots.update(project_resource_roots(self.projects))
        self.undo_stack = QUndoStack(self)
        self._build_ui()
        self.statusBar().showMessage(f"Catalog: {len(self.catalog['entities']):,} resources · {len(self.projects)} project(s) loaded")
        self._select_default_map()
        if not options.catalog and (self.configuration or prepared_catalog.is_file()) and self.resource_roots.get("server", ROOT).is_dir():
            QTimer.singleShot(0, lambda: self._start_preparation(
                export_maps=self.prepared_maps_enabled, force_rebuild=False, automatic=True))

    def _read_settings(self):
        try:
            return json.loads(app_settings_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self):
        target = app_settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        if self.configuration:
            fields = {k: self.settings[k] for k in ("studio_locations", "export_checkpoint") if k in self.settings}
            fields["prepared_maps"] = self.prepared_maps_enabled
            target.write_text(json.dumps(fields, indent=2), encoding="utf-8")
            return
        target.write_text(json.dumps({**self.settings, "catalog": str(self.catalog_path),
                                      "client_root": str(self.client_root) if self.client_root else "",
                                      "resource_roots": {key: str(path) for key, path in self.resource_roots.items()},
                                      "projects_root": str(self.projects_root),
                                      "resource_workspace": str(self.resource_workspace),
                                      "prepared_maps": self.prepared_maps_enabled}, indent=2) + "\n", encoding="utf-8")

    def _build_ui(self):
        self._build_menus()
        top = QTabWidget()
        top.setDocumentMode(True)
        top.setMovable(False)
        self.tabs = top
        top.currentChanged.connect(self._activate_catalog_tab)
        self.maps = self._make_maps_page()
        self.undo_stack.cleanChanged.connect(self._update_window_title)
        top.addTab(self.maps, "Maps")
        self.inspector = QTextEdit()
        self.inspector.setReadOnly(True)
        self.inspector.setPlaceholderText("Select a resource or map cell to inspect its decoded properties.")
        self.inspector.setMinimumWidth(300)
        self.details_panel = ResourceDetailsPanel()
        self.inspector_tabs = QTabWidget()
        self.property_stack = QStackedWidget()
        self.property_stack.addWidget(self.details_panel)
        self.inspector_tabs.addTab(self.property_stack, "Properties")
        self.inspector_tabs.addTab(self.inspector, "Advanced JSON")
        self.details_panel.set_projects(self.projects)
        self.details_panel.edit_requested.connect(self.edit_current_resource)
        self.details_panel.duplicate_requested.connect(self.duplicate_current_resource)
        self.details_panel.create_requested.connect(self.create_current_resource)
        self.details_panel.inline_save_requested.connect(self.save_inline_resource)
        self.details_panel.inline_discarded.connect(self._discard_pending_inline_resource)
        for title in ("NPCs", "Monsters", "Items", "Quests", "Dialogue", "Assets"):
            page_type = StoryPage if title in {"Quests", "Dialogue"} else CatalogPage
            page = page_type(title, self.catalog, self.project_authored_resources, defer_load=True)
            if isinstance(page, StoryPage):
                page.properties = QScrollArea()
                page.properties.setWidgetResizable(True)
                self.property_stack.addWidget(page.properties)
                page.show_properties = self._sync_story_properties
                page.open_step.connect(self._open_story_step)
            page.resource_selected.connect(self.show_resource)
            page.create_requested.connect(self.create_resource_for_category)
            page.duplicate_requested.connect(self.duplicate_resource)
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
        editor_split.addWidget(self.inspector_tabs)
        editor_split.setSizes([1120, 340])
        self.setCentralWidget(editor_split)
        dock = QDockWidget("Validation  |  Build output  |  Dependencies  |  Changes", self)
        dock.setObjectName("StudioOutputDock")
        self.output = QTabWidget()
        self.validation = QTextEdit(); self.validation.setReadOnly(True)
        self.build_output = QTextEdit(); self.build_output.setReadOnly(True)
        self.dependencies = QTreeWidget(); self.dependencies.setHeaderLabels(["Relationship", "Resource"])
        self.dependencies.itemDoubleClicked.connect(self._navigate_dependency)
        self.changes = QTextEdit("No edits are made by this inspection milestone."); self.changes.setReadOnly(True)
        for title, widget in (("Validation", self.validation), ("Build output", self.build_output),
                              ("Dependencies", self.dependencies), ("Changes", self.changes)):
            self.output.addTab(widget, title)
        dock.setWidget(self.output)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.preparation_status = QLabel("Resource workspace not prepared")
        self.preparation_bar = QProgressBar()
        self.preparation_bar.setMaximumWidth(210)
        self.preparation_bar.setRange(0, 1)
        self.preparation_bar.setValue(0)
        self.preparation_bar.setTextVisible(False)
        self.preparation_bar.hide()
        self.statusBar().addPermanentWidget(self.preparation_status, 1)
        self.statusBar().addPermanentWidget(self.preparation_bar)

    def _sync_story_properties(self):
        page = self.tabs.currentWidget()
        self.property_stack.setCurrentWidget(page.properties if isinstance(page, StoryPage) and page.editor else self.details_panel)
        self.inspector_tabs.setCurrentIndex(0)

    def _activate_catalog_tab(self, index: int):
        if not hasattr(self, "tabs") or index < 0:
            return
        page = self.tabs.widget(index)
        if hasattr(self, "property_stack"):
            self._sync_story_properties()
        if isinstance(page, CatalogPage):
            page.ensure_loaded()
            if isinstance(page, StoryPage) and page.editor:
                if page.selection:
                    self.show_resource(*page.selection)
                return
            if page.listing.count():
                if page.listing.currentRow() < 0:
                    page.listing.setCurrentRow(0)
                else:
                    page._selected(page.listing.currentItem(), None)

    def _make_maps_page(self):
        page = MapsPage(self.projects, self.catalog, self.client_root,
                        prepared_sources=load_prepared_map_sources(self.resource_workspace),
                        render_cache=self.resource_workspace / "cache" / "rendered-sprites")
        page.canvas.undo_stack = self.undo_stack
        page.before_map_change = self._confirm_pending_project_changes
        page.canvas.selection_changed.connect(self.show_map_selection)
        page.map_selected.connect(self.show_map)
        page.zone_button.clicked.connect(self.edit_zone_settings)
        page.canvas.portal_requested.connect(self.edit_portal)
        page.display_language_changed.connect(self._set_catalog_display_language)
        return page

    def _set_catalog_display_language(self, language: str):
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, CatalogPage):
                page.set_display_language(language)

    def _activate_prepared_catalog(self, catalog_path: Path):
        """Switch browsers and map resolution to the prepared shared catalog."""
        catalog = load_catalog(catalog_path)
        self.catalog_path, self.catalog = Path(catalog_path), catalog
        self.resource_roots.update(project_resource_roots(self.projects))
        try:
            self.project_authored_resources = load_project_authored_resources(self.projects)
            self.project_resource_errors = []
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.project_authored_resources = []
            self.project_resource_errors = [str(exc)]
        self.authored_resource_by_id = dict(self.project_authored_resources)
        if self.undo_stack.isClean():
            old_maps = self.maps
            old_path = old_maps.current_path
            old_scale = old_maps.canvas.transform().m11()
            old_layers = dict(old_maps.canvas.layers)
            new_maps = self._make_maps_page()
            index = self.tabs.indexOf(old_maps)
            self.tabs.removeTab(index)
            self.tabs.insertTab(index, new_maps, "Maps")
            self.maps = new_maps
            old_maps.deleteLater()
            for name, enabled in old_layers.items():
                if name in new_maps.layer_boxes:
                    new_maps.layer_boxes[name].setChecked(enabled)
                elif name == "grid":
                    new_maps.grid_box.setChecked(enabled)
            selected = next((i for i, path in enumerate(new_maps.sources)
                             if old_path and path.resolve() == old_path.resolve()), -1)
            if selected >= 0:
                new_maps.browser.setCurrentRow(selected)
                if old_scale > 0:
                    new_maps.canvas.scale(old_scale, old_scale)
            else:
                self._select_default_map()
        else:
            # Keep the live editable scene and its undo history intact. Updated
            # decoded map sources are used next time an installed map is opened.
            self.maps.catalog = catalog
            self.maps.prepared_sources = load_prepared_map_sources(self.resource_workspace)
            self.maps.prepared_for_path.clear()
            for resource_id, entity in catalog.get("entities", {}).items():
                if entity.get("map_model", {}).get("format") != "darkeden-client-map" or not self.client_root:
                    continue
                prepared = self.maps.prepared_sources.get(resource_id)
                if prepared and prepared.is_file():
                    try:
                        resolved = resolve_catalog_asset_path(entity, self.client_root)
                    except ValueError:
                        continue
                    self.maps.prepared_for_path[resolved.resolve()] = prepared
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, CatalogPage):
                page.catalog = catalog
                page.set_project_entities(self.project_authored_resources)
        self._save_settings()
        self.statusBar().showMessage(
            f"Prepared workspace active · {len(catalog['entities']):,} resources · {len(self.projects)} project(s)")

    def _build_menus(self):
        file_menu = self.menuBar().addMenu("File")
        open_map = QAction("Open map source…", self); open_map.triggered.connect(self.open_map)
        file_menu.addAction(open_map)
        self.save_action = QAction("Save map source", self); self.save_action.setShortcut("Ctrl+S")
        self.save_action.triggered.connect(self.save_map_source)
        file_menu.addAction(self.save_action)
        save_as = QAction("Save map source as…", self); save_as.setShortcut("Ctrl+Shift+S")
        save_as.triggered.connect(self.save_map_source_as)
        file_menu.addAction(save_as)
        export_action = QAction("Compile to staging…", self); export_action.triggered.connect(self.export_map_staging)
        file_menu.addAction(export_action)
        file_menu.addSeparator()
        exit_action = QAction("Exit", self); exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)
        project_menu = self.menuBar().addMenu("Project")
        root_action = QAction("Set projects folder…", self); root_action.triggered.connect(self.choose_projects_root)
        if self.configuration:
            project_menu.addAction("Open foundation or project…", self.reopen_configuration)
        else:
            project_menu.addAction(root_action)
            project_menu.addAction("Set clean client for compilation…", self.choose_compile_client)
        project_menu.addAction("Compile saved project…", self.compile_saved_project)
        project_menu.addAction("Export compiled update…", self.export_compiled_update)
        if self.configuration:
            self.menuBar().addMenu("Settings").addAction("Studio folders…", self.choose_studio_folders)
        edit_menu = self.menuBar().addMenu("Edit")
        edit_menu.addAction(self.undo_stack.createUndoAction(self, "Undo"))
        edit_menu.addAction(self.undo_stack.createRedoAction(self, "Redo"))
        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction("Fit map", lambda: self.maps.canvas.fitInView(self.maps.canvas.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio))
        tools_menu = self.menuBar().addMenu("Tools")
        catalog_action = QAction("Set resource catalog…", self); catalog_action.triggered.connect(self.choose_catalog)
        client_action = QAction("Set installed client root…", self); client_action.triggered.connect(self.choose_client_root)
        source_action = QAction("Set client source root…", self); source_action.triggered.connect(self.choose_client_source_root)
        localization_action = QAction("Set English localization root…", self); localization_action.triggered.connect(self.choose_localization_root)
        server_action = QAction("Set server root…", self); server_action.triggered.connect(self.choose_server_root)
        prepare_action = QAction("Prepare resource workspace…", self)
        prepare_action.triggered.connect(self.prepare_resource_workspace)
        self.prepare_action = prepare_action
        extract_action = QAction("Extract RPK archive…", self)
        extract_action.triggered.connect(self.extract_rpk_archive)
        if not self.configuration:
            for action in (catalog_action, client_action, source_action, localization_action, server_action):
                tools_menu.addAction(action)
        tools_menu.addSeparator()
        tools_menu.addAction(prepare_action)
        tools_menu.addAction(extract_action)
        tools_menu.addAction("Inspect dependencies for selected resource", self.inspect_current_dependencies)
        self.menuBar().addMenu("Help").addAction("About Dark Eden Studio", self.about)

    def _select_default_map(self):
        # The browser places the active project's sources before installed maps.
        if self.maps.sources and self.maps.browser.currentRow() < 0:
            self.maps.browser.setCurrentRow(0)

    def edit_portal(self, x, y):
        from zone_editor import portal_target
        from content_tools.zone_authoring import set_portal
        canvas = self.maps.canvas
        if not canvas.paired_collision_doc:
            self.statusBar().showMessage("Open a paired project map to edit portals.")
            return
        tile = canvas.paired_collision_doc["cells"][y * canvas.map_doc["width"] + x]
        if tile.get("portal", {}).get("type", 0) != 0:
            QMessageBox.information(self, "Special portal", "This portal has special rules and is preserved.")
            return
        zones = {int(e["data"]["ZoneID"]): e["data"]["SmpFileName"]
                 for e in self.catalog.get("entities", {}).values()
                 if e.get("table") == "ZoneInfo" and e.get("data", {}).get("SmpFileName")}
        zones[canvas.map_doc["header"]["zone_id"]] = self.current_map_path.name
        target = portal_target(self, zones, tile)
        if target is False:
            return
        client, server = copy.deepcopy(canvas.map_doc), copy.deepcopy(canvas.paired_collision_doc)
        try:
            set_portal(client, server, x, y, target)
            canvas._push_change(canvas.map_doc, client, "Edit portal", canvas.paired_collision_doc, server)
        except ValueError as exc:
            QMessageBox.warning(self, "Portal", str(exc))

    def edit_zone_settings(self):
        from zone_editor import ZoneEditor
        from content_tools.zone_authoring import edit_zone
        from content_tools.project_update import document, within
        from core import load_project
        if not self._confirm_pending_project_changes("editing zone settings"):
            return
        if not self.undo_stack.isClean():
            if QMessageBox.question(self, "Save map", "Save your map edits before changing zone settings?") != QMessageBox.Yes:
                return
            self.save_map_source()
            if not self.undo_stack.isClean():
                return
        project = self.zone_project
        root = project["project_root"]
        try:
            recipe = document(within(root, project["update_recipe"]))
            row, = document(project["resolved_resources"]["server_sql"] / "ZoneInfo.json")["rows"]
            editor = ZoneEditor(self.configuration.view, self.maps.canvas.map_doc, row["FullName"],
                                point=recipe.get("test_position"), parent=self, projects=root.parent, current=root)
            if editor.exec():
                edit_zone(root, self.configuration.view, **editor.settings())
                project.update(load_project(project["manifest_path"]))
                self._reload_project_authored_resources()
                self.maps._select_row(self.maps.sources.index(self.current_map_path))
                self.statusBar().showMessage("Zone saved to project. Compile to include it in an update.")
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Zone settings", str(exc))

    def show_map(self, path: Path, doc: dict[str, Any]):
        if (self._requires_map_change_confirmation(path) and
                not self._confirm_pending_project_changes()):
            return
        self.current_map_path = Path(path)
        zid = doc["header"]["zone_id"]
        self.zone_project = next((p for p in self.projects if self.configuration and
                                  "client_zone_registration" in p["resolved_resources"] and
                                  path.resolve().is_relative_to(p["resolved_resources"]["client_map"])), None)
        conflict = self.zone_project and any(c["namespace"] == "zone" and str(c["id"]) == str(zid)
                                             for c in self.zone_project["overrides"])
        button = self.maps.zone_button
        button.setEnabled(bool(self.zone_project))
        button.setText(f"Zone {zid}" + (" · Replacement" if conflict else "") +
                       (" · Settings…" if self.zone_project else " · Fixed ID"))
        button.setStyleSheet("color: #ff7777" if conflict else "")
        button.setToolTip("Edit name, ID and local test point" if self.zone_project else
                          "Use Create new zone from template to assign a different ID.")
        self.undo_stack.clear()
        self.undo_stack.setClean()
        facts = {"source": str(path.relative_to(ROOT) if ROOT in path.parents else path),
                 "zone_id": doc["header"]["zone_id"], "width": doc["width"], "height": doc["height"],
                 "tile_count": len(doc["tiles"]), "object_count": len(doc["objects"]),
                 "nonempty_tile_count": sum(int(t["sprite_id"]) != 0xFFFF for t in doc["tiles"]),
                 "occupied_cells": sum(len(o.get("positions", [])) for o in doc["objects"]),
                 "render_mode": "diagnostic IDs / geometry; authentic sprite packs require catalog-linked installed assets"}
        graph, map_resource_id = map_graph_for_source(self.catalog, Path(path), doc, self.projects, self.resource_roots)
        self._show_map_catalog_relationships(graph, map_resource_id, doc["header"]["zone_id"])
        visuals = resolve_map_visual_resources(graph, map_resource_id, self.resource_roots) if map_resource_id else {}
        overlay = map_server_overlay(self.catalog, self.projects, int(doc["header"]["zone_id"]),
                                     self.resource_roots, self.maps.display_language)
        paired_doc, paired_error = None, None
        if self.maps.current_paired_path:
            try:
                paired_doc = load_map(self.maps.current_paired_path)
            except Exception as exc:
                paired_error = str(exc)
                self.maps.current_paired_path = None
        self.maps.canvas.paired_collision_path = self.maps.current_paired_path
        self.maps.canvas.load_document(doc, visuals, overlay, paired_doc)
        facts["configured_npc_count"] = len(overlay.get("npcs", []))
        facts["configured_monster_groups"] = [
            {key: group.get(key) for key in ("mtype", "count", "name", "definition_found",
                                             "position_status", "visual_status")}
            for group in overlay.get("monsters", [])
        ]
        facts["server_overlay_evidence"] = overlay.get("evidence", [])
        facts["paired_server_collision_source"] = str(self.maps.current_paired_path) if paired_doc else None
        if paired_error:
            facts["paired_server_collision_error"] = paired_error
        if visuals:
            if self.maps.canvas.tile_sprite_items or self.maps.canvas.object_sprite_items:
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
                for item in graph.get("unresolved_references", [])
                if item.get("source") == map_resource_id
            ]
        warning_lines = []
        for warning in facts["render_warnings"]:
            warning_lines.append(f"Rendering · {warning}")
        for warning in facts.get("catalog_compatibility_warnings", []):
            warning_lines.append(f"Resource link · {warning.get('field')}: {warning.get('reason')}")
        validation_text = [f"Map validation · Zone {doc['header']['zone_id']}",
                           f"{len(facts['render_warnings'])} rendering warning(s) · "
                           f"{len(facts.get('catalog_compatibility_warnings', []))} catalog warning(s)"]
        if warning_lines:
            validation_text.extend(["", *warning_lines])
        else:
            validation_text.extend(["", "No rendering or catalog compatibility warnings."])
        self.validation.setPlainText("\n".join(validation_text))
        self.build_output.setPlainText(f"Loaded {path.name} through the shared MAP codec. Edits remain in memory until saved as readable source.")
        self.inspector.setPlainText(json.dumps(facts, indent=2))
        population_groups: dict[int, dict[str, Any]] = {}
        for group in overlay.get("monsters", []):
            mtype = int(group["mtype"])
            entry = population_groups.setdefault(mtype, {"name": group["name"], "count": 0, "records": 0})
            entry["count"] += int(group.get("count", 0)); entry["records"] += 1
        population = ", ".join(f"{group['count']} × {group['name']} (MType {mtype})"
                                for mtype, group in sorted(population_groups.items())) or "No configured monster population found"
        self.details_panel.set_content(
            path.stem,
            f"Zone {doc['header']['zone_id']} · {doc['width']} × {doc['height']} tiles · {facts['render_mode']}",
            [("Client map", path.name), ("Terrain tiles", f"{len(doc['tiles']):,}"),
             ("Placed objects", f"{len(doc['objects']):,}"),
             ("Configured NPCs", facts["configured_npc_count"]),
             ("Configured monster population", population),
             ("Collision pairing", str(facts.get("paired_server_collision_source") or "No paired server collision source")),
             ("Warnings", f"{len(facts['render_warnings'])} rendering · "
                           f"{len(facts.get('catalog_compatibility_warnings', []))} catalog")])
        self.inspector_tabs.setCurrentIndex(0)
        self.current_resource_id = None
        self.current_resource_entity = None
        self.current_resource_context = None
        self._current_resource_kind = "npc"
        self.details_panel.set_edit_target(project_owned=False, duplicable=False)

    def _show_map_catalog_relationships(self, graph, preferred, zone_id):
        self.dependencies.clear()
        if not preferred:
            row = QTreeWidgetItem(["Catalog coverage", f"No client MAP asset for ZoneID {zone_id} in this catalog"])
            self.dependencies.addTopLevelItem(row)
            row = QTreeWidgetItem(["Next step", "Generate combined catalog with the installed client root"])
            self.dependencies.addTopLevelItem(row)
            return None
        self.current_resource_id = preferred
        neighbors = resource_neighbors(graph, preferred)
        for group, key in (("Selected MAP dependencies", "dependencies"), ("Resources depending on MAP", "dependents")):
            parent = QTreeWidgetItem([group, preferred]); self.dependencies.addTopLevelItem(parent)
            for edge in neighbors[key]:
                child = QTreeWidgetItem([f"{edge.get('relation')} · {edge.get('status')}", str(edge.get("resource"))])
                child.setToolTip(0, self._dependency_tooltip(edge)); parent.addChild(child)
            parent.setExpanded(True)
        return preferred

    def show_map_selection(self, data: dict[str, Any]):
        if self.tabs.currentWidget() and self.tabs.currentWidget() is not self.maps:
            return
        if data.get("kind") == "npc":
            npc_id = str(data.get("npc_id", ""))
            resource_id = str(data.get("resource_id", ""))
            entity = self.authored_resource_by_id.get(resource_id)
            if entity is None:
                match = next(((rid, item) for rid, item in self.catalog.get("entities", {}).items()
                              if item.get("table") == "NPC" and
                              str(item.get("data", {}).get("NPCID", "")) == npc_id), None)
                if match:
                    resource_id, entity = match
            if entity is None:
                definition = data.get("definition") or {"NPCID": data.get("npc_id"), "Name": data.get("name"),
                    "SpriteType": data.get("sprite_type"), "Race": data.get("race"),
                    "MainColor": data.get("main_color", 0), "SubColor": data.get("sub_color", 0)}
                entity = {"kind": "npc", "table": "NPC", "data": definition}
                resource_id = f"map-npc:{data.get('resource_id') or npc_id}:{data.get('name', '')}"
            self.show_resource(resource_id, entity, context=data)
            return
        self._stash_inline_changes()
        self.current_resource_id = None
        self.current_resource_entity = None
        self.current_resource_context = None
        self.details_panel.set_inline_resource(None)
        self.details_panel.set_edit_target(project_owned=False, duplicable=False)
        self.dependencies.clear()
        if data.get("kind") == "monster_spawn_region":
            self._current_resource_kind = "monster"
        else:
            self._current_resource_kind = None
        if data.get("kind") == "monster_spawn_region":
            grouped: dict[int, dict[str, Any]] = {}
            for monster in data.get("configured", []):
                entry = grouped.setdefault(int(monster["mtype"]), {**monster, "total": 0, "records": 0})
                entry["total"] += int(monster.get("count", 0)); entry["records"] += 1
            fields = [(f"{monster['name']} · MType {mtype}",
                       f"Configured total {monster['total']} across {monster['records']} zone record(s) · "
                       f"definition {'found' if monster.get('definition_found') else 'unresolved'}")
                      for mtype, monster in sorted(grouped.items())]
            self.details_panel.set_content("Configured monster population",
                "These are server-configured spawn counts, not simulated live positions.", fields)
            self.inspector.setPlainText("Configured monster spawn populations\n\n" +
                "\n".join(f"MType {m['mtype']} · {m['name']} · configured count: {m['count']} · definition: "
                           f"{'found' if m['definition_found'] else 'unresolved'}" for m in data.get("configured", [])) +
                "\n\nExact live positions are not encoded in this static map view; this is not a simulation.")
        elif data.get("kind") == "object":
            occupied = data.get("occupied_cells", [])
            anchor = (data.get("pixel_x"), data.get("pixel_y"))
            info = ["MAP object", f"Resource sprite ID: {data.get('sprite_id')}",
                    f"Image object ID: {data.get('image_object_id')}", f"Position anchor (pixels): {anchor}",
                    f"Placement origin (map tile): {scene_to_tile(QPointF(*anchor))}",
                    f"Occupied map cells: {len(occupied)}", f"Collision: edited independently in the collision layer"]
            if data.get("extra"):
                info.append("Animation data: " + json.dumps(data["extra"], ensure_ascii=False))
            info.append("Raw decoded properties:\n" + json.dumps(data, ensure_ascii=False, indent=2))
            self.details_panel.set_content("Map object", f"Static map object · sprite {data.get('sprite_id')}",
                [("Sprite resource ID", data.get("sprite_id")), ("Image object ID", data.get("image_object_id")),
                 ("Placement anchor", f"{anchor[0]}, {anchor[1]} px · tile {scene_to_tile(QPointF(*anchor))}"),
                 ("Occupied map cells", len(occupied)), ("Collision", "Stored independently on map cells"),
                 ("Animation values", ", ".join(f"{k}={v}" for k, v in data.get("extra", {}).items()) or "Static")])
            self.inspector.setPlainText("\n".join(info))
        elif data.get("kind") == "tile":
            paired = getattr(self.maps.canvas, "paired_collision_doc", None)
            paired_cell = next((cell for cell in paired.get("cells", [])
                                if int(cell["x"]) == int(data.get("x", -1))
                                and int(cell["y"]) == int(data.get("y", -1))), None) if paired else None
            server_flags = f"0x{int(paired_cell['flags']):02X}" if paired_cell else "No paired server SMP source"
            self.inspector.setPlainText(
                f"Map tile ({data.get('x')}, {data.get('y')})\nTerrain sprite ID: {data.get('sprite_id')}\n"
                f"Client collision properties: 0x{int(data.get('properties', 0)):02X}\n"
                f"Server collision flags: {server_flags}\nLight: {data.get('light')}\n\n"
                "Collision footprint is stored on the tile and is independent of nearby object artwork.\n\n"
                + json.dumps(data, ensure_ascii=False, indent=2))
            self.details_panel.set_content(f"Map tile ({data.get('x')}, {data.get('y')})",
                "Terrain and collision are separate tile properties.",
                [("Terrain sprite", data.get("sprite_id")), ("Client collision flags", f"0x{int(data.get('properties', 0)):02X}"),
                 ("Server collision flags", server_flags), ("Light", data.get("light"))])
        else:
            self.details_panel.set_content(str(data.get("kind", "Map detail")).replace("_", " ").title(),
                                           "Selected map content", [("Details", data.get("name", ""))])
            self.inspector.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
        self.inspector_tabs.setCurrentIndex(0)
        if data.get("kind") == "monster_spawn_region":
            self.validation.setPlainText("Selected configured monster population\n"
                "Counts are sourced from zone configuration; live monster positions are not simulated.")
        elif data.get("kind") == "object":
            self.validation.setPlainText(f"Selected map object · sprite {data.get('sprite_id')} · "
                                         f"{len(data.get('occupied_cells', []))} occupied cell(s).")
        elif data.get("kind") == "tile":
            self.validation.setPlainText(f"Selected tile ({data.get('x')}, {data.get('y')}) · "
                                         "terrain, collision, and light properties are shown in Properties.")
        else:
            self.validation.setPlainText(f"Selected {str(data.get('kind', 'map content')).replace('_', ' ')}.")

    def _update_window_title(self, _clean=False):
        dirty = "*" if not self.undo_stack.isClean() else ""
        self.setWindowTitle(f"Dark Eden Studio{dirty}")

    def save_map_source(self):
        canvas = self.maps.canvas
        if canvas.map_doc is None:
            return
        path = self.current_map_path
        if path is None or path.suffix.casefold() != ".json" or (self.configuration and
                not any(path.resolve().is_relative_to(p["project_root"]) for p in self.projects)):
            self.save_map_source_as(); return
        try:
            source_file = json.loads(path.read_text(encoding="utf-8"))["source_file"]
            paired_path = getattr(self.maps, "current_paired_path", None)
            if self.configuration and paired_path and not any(Path(paired_path).resolve().is_relative_to(p["project_root"]) for p in self.projects):
                raise ValueError("The collision source must belong to the active project.")
            save_map_document_source(canvas.map_doc, path, source_file)
            if paired_path and canvas.paired_collision_doc is not None:
                paired_name = json.loads(paired_path.read_text(encoding="utf-8"))["source_file"]
                save_map_document_source(canvas.paired_collision_doc, paired_path, paired_name)
            self.undo_stack.setClean()
            saved = f"Saved editable source: {path}"
            if paired_path and canvas.paired_collision_doc is not None:
                saved += f"\nSaved paired collision source: {paired_path}"
            self.build_output.setPlainText(saved + "\nOriginal binary game resources were not changed.")
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))

    def save_map_source_as(self):
        canvas = self.maps.canvas
        if canvas.map_doc is None:
            return
        default = f"{self.current_map_path.stem if self.current_map_path else 'map'}.map.json"
        if self.configuration and not self.projects:
            QMessageBox.information(self, "Save map", "Open or create a map project first.")
            return
        filename, _ = QFileDialog.getSaveFileName(self, "Save readable map source", str((self.projects[0]["project_root"] if self.projects else self.projects_root) / default),
                                                  "Map source (*.map.json)")
        if not filename:
            return
        path = Path(filename)
        if not path.name.casefold().endswith(".map.json"):
            path = path.with_name(path.name + ".map.json")
        try:
            if self.configuration and not any(path.resolve().is_relative_to(p["project_root"]) for p in self.projects):
                raise ValueError("Save the readable map inside the active project.")
            save_map_document_source(canvas.map_doc, path, path.name[:-5])
            self.current_map_path = path
            self.maps.current_paired_path = None
            canvas.paired_collision_doc = None
            canvas.paired_collision_path = None
            self.maps.current_source_root = path.parent
            self.undo_stack.setClean()
            self.build_output.setPlainText(f"Saved editable source: {path}\nOriginal binary game resources were not changed.")
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))

    def export_map_staging(self):
        if not self.undo_stack.isClean():
            reply = QMessageBox.question(self, "Unsaved map", "Save the readable source before compiling the staging copy?",
                                         QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel)
            if reply != QMessageBox.StandardButton.Save:
                return
            self.save_map_source()
            if not self.undo_stack.isClean():
                return
        source = self.current_map_path
        if source is None or source.suffix.casefold() != ".json":
            QMessageBox.information(self, "Readable source required", "Use Save As to create a project .map.json source first.")
            return
        from core import compile_map_project_to_staging
        output = QFileDialog.getExistingDirectory(self, "Choose empty staging output folder", str(source.parent.parent / "build" / "studio-staging"))
        if not output:
            return
        try:
            output_path = Path(output)
            self.check_output_folder(output_path)
            if output_path.exists() and any(output_path.iterdir()):
                raise ValueError("Choose an empty staging folder so existing files cannot be overwritten.")
            source_root = self.maps.current_source_root or source.parent
            report = compile_map_project_to_staging(source_root, output_path)
            lines = ["Compiled files:", *report["files"]]
            if report["collision_checks"]:
                lines += ["", "Client/server collision validation:"]
                lines.extend(f"{check['map']} ↔ {check['server_collision']}: PASS ({check['cells']} cells)"
                             for check in report["collision_checks"])
            if report["client_only_maps"]:
                lines += ["", "Client maps without a paired server SMP:"]
                lines.extend(report["client_only_maps"])
            self.build_output.setPlainText("Compiled to isolated staging output with shared map codecs:\n" +
                                           "\n".join(lines) + f"\n\nStaging directory: {output}\nNo server or client installation was modified.")
            self.output.setCurrentWidget(self.build_output)
        except Exception as exc:
            QMessageBox.critical(self, "Compile failed", str(exc))

    def _selected_authoring_project(self):
        project_id = self.details_panel.project_select.currentData()
        return next((project for project in self.projects if project["project_id"] == project_id), None)

    @staticmethod
    def _category_kind(category: str) -> str | None:
        return {"NPCs": "npc", "Monsters": "monster", "Items": "item",
                "Quests": "quest", "Dialogue": "dialogue"}.get(category)

    @staticmethod
    def _identity_field(entity: dict[str, Any], kind: str) -> str | None:
        data = entity.get("data", {})
        table = str(entity.get("table", ""))
        preferred = ("NPCID",) if table == "NPC" or kind == "npc" else (
            ("MType",) if table == "MonsterInfo" or kind == "monster" else
            ("QuestID",) if kind == "quest" else ("ScriptID",) if kind == "dialogue" else
            ("ItemID", "ID") if kind == "item" else ())
        return next((field for field in preferred if field in data),
                    next((field for field in data if field.casefold().endswith("id")), None))

    def _next_native_id(self, kind: str, field: str, template: dict[str, Any]) -> int:
        values = []
        records = list(self.catalog.get("entities", {}).values()) + [entity for _, entity in self.project_authored_resources]
        for entity in records:
            table = str(entity.get("table", ""))
            template_table = str(template.get("table", ""))
            if table and template_table and table != template_table:
                continue
            if not table and entity.get("kind") != kind:
                continue
            value = entity.get("data", {}).get(field)
            try:
                values.append(int(value))
            except (TypeError, ValueError):
                continue
        return max(values, default=0) + 1

    def _default_resource(self, kind: str, category: str) -> dict[str, Any]:
        page = next((self.tabs.widget(i) for i in range(self.tabs.count())
                     if isinstance(self.tabs.widget(i), CatalogPage) and self.tabs.widget(i).title == category), None)
        if page:
            page.ensure_loaded()
        if kind == "quest":
            template = {"kind": "quest", "table": "MonsterKillQuestInfo", "data": {
                "QuestID": 0, "NPC": "", "TargetSType": 0, "IsChief": 0, "Goal": 1,
                "TimeLimitSec": 3600, "Race": 0, "MinGrade": 1, "MaxGrade": 255,
                "RewardClass": 0, "EventQuest": 0, "QuestLevel": 0}}
            template.pop("_studio_resource", None)
            template["kind"] = "quest"
            if isinstance(page, StoryPage):
                table = page.mission_type.currentData()
                template["table"] = table
                data = template["data"]
                if table != "MonsterKillQuestInfo":
                    del data["TargetSType"], data["IsChief"]
                    if table == "GatherItemQuestInfo":
                        data.update(TargetIClass=0, TargetIType=0)
                    elif table == "MeetNPCQuestInfo":
                        del data["Goal"]
                        data.update(TargetNPCID=0, SecondNPCID=0)
                    else:
                        del data["Goal"]
                        data["GameType"] = 0
            template["presentation"] = {"title": "New quest", "description": ""}
            return template
        if kind == "dialogue":
            template = {"kind": "dialogue", "table": "Script", "data": {
                "ScriptID": 0, "OwnerID": "", "Subject": "", "Content": ""},
                "presentation": {"title": "New conversation"},
                "studio_dialogue": {"branches": []}}
            return template
        template = next((copy.deepcopy(entity) for rid, entity in (page.all_entities if page else [])
                         if entity.get("data") or entity.get("quest_model") or entity.get("dialogue_model")), {})
        template.pop("_studio_resource", None)
        template.setdefault("kind", kind)
        data = template.setdefault("data", {})
        if kind == "npc":
            data.update({"Name": "New NPC", "NPCID": 0, "SpriteType": 0, "Race": 4,
                         "MainColor": 1, "SubColor": 1, "ZoneID": 0, "ClanType": 0,
                         "ShowInMinimap": 1, "Description": "", "TaxingCastleZoneID": 0})
        elif not data:
            data.update({"Name": f"New {kind.title()}"})
        if kind == "npc" and self.maps.canvas.map_doc:
            doc = self.maps.canvas.map_doc
            zone = int(doc["header"].get("zone_id", 0))
            data["ZoneID"] = zone
            template["placement"] = {"zone_id": zone, "x": int(doc["width"]) // 2,
                                     "y": int(doc["height"]) // 2, "direction": 1}
        return template

    def create_resource_for_category(self, category: str):
        kind = self._category_kind(category)
        if kind:
            self._launch_resource_editor(kind, self._default_resource(kind, category), None,
                                         duplicate=False, create=True)

    def create_current_resource(self):
        kind = getattr(self, "_current_resource_kind", None)
        if not kind:
            current = self.tabs.currentWidget() if hasattr(self, "tabs") else None
            kind = self._category_kind(current.title) if isinstance(current, CatalogPage) else None
        if kind:
            category = next((name for name in ("NPCs", "Monsters", "Items", "Quests", "Dialogue")
                             if self._category_kind(name) == kind), kind.title())
            self.create_resource_for_category(category)

    def duplicate_resource(self, category: str, source_id: str, entity: dict[str, Any]):
        kind = self._category_kind(category)
        if kind:
            self._launch_resource_editor(kind, copy.deepcopy(entity), source_id, duplicate=True)

    def duplicate_current_resource(self):
        if self.current_resource_entity and self._current_resource_kind:
            self._launch_resource_editor(self._current_resource_kind,
                                         copy.deepcopy(self.current_resource_entity),
                                         self.current_resource_id, duplicate=True)

    def edit_current_resource(self):
        meta = (self.current_resource_entity or {}).get("_studio_resource", {})
        if not meta:
            self.duplicate_current_resource()
            return
        project = next((item for item in self.projects if item["project_id"] == meta.get("project_id")), None)
        if not project:
            QMessageBox.warning(self, "Project source unavailable", "The owning project could not be resolved.")
            return
        source = Path(project["resolved_resources"]["studio_resources"])
        document = json.loads(source.read_text(encoding="utf-8"))
        record = next((row for row in document["resources"] if row.get("resource_id") == self.current_resource_id), None)
        if record:
            self._launch_resource_editor(str(record.get("kind", self._current_resource_kind)),
                                         copy.deepcopy(record), self.current_resource_id,
                                         project=project, duplicate=False)

    def _npc_appearance_choices(self) -> list[tuple[int, str]]:
        candidates = []
        for rid, entity in list(self.catalog.get("entities", {}).items()) + getattr(self, "project_authored_resources", []):
            if entity.get("kind") != "npc" and entity.get("table") != "NPC":
                continue
            data = entity.get("data", {})
            try:
                npc_id = int(data.get("NPCID"))
            except (TypeError, ValueError):
                continue
            label = catalog_entity_label(self.catalog, rid, entity, "English")
            if entity.get("_studio_resource"):
                label += f" · {entity['_studio_resource']['project_name']}"
            candidates.append((npc_id, label))
        return sorted(set(candidates), key=lambda item: (item[1].casefold(), item[0]))

    def _quest_editor_choices(self):
        records = list(self.catalog.get("entities", {}).items()) + getattr(self, "project_authored_resources", [])
        npcs, monsters, items, npc_ids = {}, {}, dict(quest_item_names(self.catalog)), {}
        for rid, entity in records:
            data = entity.get("data", {}) if isinstance(entity.get("data"), dict) else {}
            table = str(entity.get("table", ""))
            project = entity.get("_studio_resource", {}).get("project_name")
            suffix = f" · {project}" if project else ""
            if entity.get("kind") == "npc" or table == "NPC":
                name = str(data.get("Name", ""))
                if name:
                    npcs.setdefault(name, []).append(f"{catalog_entity_label(self.catalog, rid, entity, 'English')} · NPC {data.get('NPCID', '?')} · zone {data.get('ZoneID', '?')}{suffix}")
                    try:
                        npc_id = str(int(data.get("NPCID")))
                        npc_ids.setdefault(npc_id, []).append(f"{decode_legacy_text(name)} · NPC {npc_id} · zone {data.get('ZoneID', '?')}{suffix}")
                    except (TypeError, ValueError):
                        pass
            if entity.get("kind") == "monster" or table == "MonsterInfo":
                try: stype = str(int(data.get("SType")))
                except (TypeError, ValueError): continue
                name = decode_legacy_text(str(data.get('EName') or data.get('HName') or data.get('Name') or 'Monster'))
                monsters.setdefault(stype, []).append(f"{name} (MType {data.get('MType', '?')}){suffix}")
            if entity.get("kind") == "item" and project:
                if data.get("IClass") is not None and data.get("IType") is not None:
                    key = f"{data['IClass']}:{data['IType']}"
                    items[key] = f"{decode_legacy_text(str(data.get('EName') or data.get('Name') or key))} · {key}{suffix}"
        return ([(name, "; ".join(sorted(set(ids), key=str.casefold)))
                 for name, ids in sorted(npcs.items(), key=lambda item: decode_legacy_text(item[0]).casefold())],
                [(value, f"SType {value} · {', '.join(sorted(set(names), key=str.casefold))}"
                  + (" · shared target; native quest checks SType, not MType" if len(set(names)) > 1 else ""))
                 for value, names in sorted(monsters.items(), key=lambda item: int(item[0]))],
                [(value, label) for value, label in sorted(items.items(), key=lambda item: item[0])],
                [(value, "; ".join(sorted(set(labels), key=str.casefold)))
                 for value, labels in sorted(npc_ids.items(), key=lambda item: int(item[0]))])

    def _dialogue_editor_choices(self, source_id: str | None = None):
        npc_choices, _monsters, _items, _npc_ids = self._quest_editor_choices()
        quests, scripts = [], []
        for rid, entity in list(self.catalog.get("entities", {}).items()) + self.project_authored_resources:
            model = entity.get("quest_model", {})
            identity = model.get("identity", {}).get("id", entity.get("data", {}).get("QuestID"))
            if identity is not None and model.get("format") == "database_mission_quest":
                quests.append((str(identity), catalog_entity_label(self.catalog, rid, entity, "English")))
            if entity.get("table") == "Script":
                script_id = entity.get("data", {}).get("ScriptID")
                if script_id is not None:
                    scripts.append((str(script_id), catalog_entity_label(self.catalog, rid, entity, "English")))
        translations = []
        if source_id:
            edges = (self.catalog["_outgoing"].get(source_id, []) if "_outgoing" in self.catalog
                     else self.catalog.get("dependencies", []))
            for edge in edges:
                if edge.get("from") == source_id and edge.get("relation") == "has_script_translation_candidate":
                    candidate = self.catalog.get("entities", {}).get(edge.get("to"), {})
                    row = candidate.get("data", {})
                    if row.get("english"):
                        translations.append(row)
        return (npc_choices, sorted(set(quests), key=lambda item: (item[1].casefold(), item[0])),
                sorted(set(scripts), key=lambda item: (not item[0].isdigit(),
                      int(item[0]) if item[0].isdigit() else item[0])), translations)

    def _open_story_step(self, category, rid, entity, field):
        project_id = entity.get("_studio_resource", {}).get("project_id")
        project = next((p for p in self.projects if p["project_id"] == project_id), None)
        self._launch_resource_editor(self._category_kind(category), entity, rid,
                                     duplicate=project is None, project=project, field=field)

    def _launch_resource_editor(self, kind: str, entity: dict[str, Any], source_id: str | None,
                                *, duplicate: bool, create: bool = False,
                                project: dict[str, Any] | None = None, field=""):
        project = project or self._selected_authoring_project()
        if not project:
            QMessageBox.information(self, "Choose a project", "Select a project that declares an authored-resource source first.")
            return
        resource = copy.deepcopy(entity)
        meta = resource.pop("_studio_resource", {})
        resource.setdefault("kind", kind)
        resource.setdefault("data", {})
        table = str(resource.get("table", ""))
        if kind == "quest" and not table and not resource.get("quest_model"):
            table = "MonsterKillQuestInfo"
            resource["table"] = table
        if kind == "dialogue" and not table:
            table = "Script"
            resource["table"] = table
        identity_field = self._identity_field(resource, kind)
        source_resource_id = meta.get("source_resource_id") or (source_id if source_id and not source_id.startswith("project-resource:") else None)
        existing_resource_id = (source_id if not duplicate and meta.get("project_id") == project["project_id"] else
                                resource.get("resource_id") if not duplicate and source_id and source_id.startswith("project-resource:") else None)
        if (kind == "quest" and source_resource_id and
                resource.get("table") in {"MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo", "MiniGameQuestInfo"} and
                not resource.get("related_records", {}).get("item_reward")):
            # Use the shared catalog's verified RewardClass edge; do not guess
            # reward rows by matching names or IDs.
            reward_edge = next((edge for edge in self.catalog.get("dependencies", [])
                                if edge.get("from") == source_resource_id and
                                edge.get("relation") == "reward_class_includes"), None)
            target_entity = self.catalog.get("entities", {}).get(reward_edge.get("to"), {}) if reward_edge else {}
            if isinstance(target_entity.get("data"), dict):
                resource.setdefault("related_records", {})["item_reward"] = copy.deepcopy(target_entity["data"])
        if kind == "dialogue" and table == "Script" and not create and source_id:
            resource.setdefault("studio_dialogue", {}).setdefault("branches", dialogue_branches(self.catalog, entity))
        if duplicate or create or not existing_resource_id:
            if identity_field:
                data = resource["data"]
                value = self._next_native_id(kind, identity_field, resource)
                original = data.get(identity_field)
                data[identity_field] = str(value) if isinstance(original, str) else value
            if "Name" in resource["data"]:
                original_name = str(resource["data"].get("Name") or kind.title())
                resource["data"]["Name"] = "New " + kind.title() if create else original_name + " Copy"
            if kind == "quest" and table in {"MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo", "MiniGameQuestInfo"}:
                reward_rows = [row.get("data", {}) for row in
                    list(self.catalog.get("entities", {}).values()) + [item for _, item in self.project_authored_resources]
                    if row.get("table") == "ItemRewardInfo"]
                reward_class = max((int(row.get("RewardClass", 0) or 0) for row in reward_rows), default=0) + 1
                reward_id = max((int(row.get("RewardID", 0) or 0) for row in reward_rows), default=0) + 1
                old_reward_class = resource["data"].get("RewardClass")
                resource["data"]["RewardClass"] = str(reward_class) if isinstance(old_reward_class, str) else reward_class
                related = resource.setdefault("related_records", {}).setdefault("item_reward", {})
                related["RewardID"] = reward_id
                related["RewardClass"] = reward_class
                related["NPC"] = resource["data"].get("NPC", "")
        resource["kind"] = kind
        resource["table"] = table or resource.get("table") or {
            "npc": "NPC", "monster": "MonsterInfo", "quest": "Quest", "dialogue": "Script"}.get(kind, "")
        placement = resource.get("placement")
        if kind == "npc" and placement is None and self.maps.canvas.map_doc:
            doc = self.maps.canvas.map_doc
            placement = {"zone_id": int(doc["header"].get("zone_id", 0)),
                         "x": int(doc["width"]) // 2, "y": int(doc["height"]) // 2, "direction": 1}
            resource["data"].setdefault("ZoneID", placement["zone_id"])
        appearance_source = meta.get("appearance_source_id", resource.get("appearance_source_id"))
        if appearance_source is None and kind == "npc":
            appearance_source = resource["data"].get("NPCID")
        title_prefix = ("Create" if create else "Duplicate" if duplicate else "Edit")
        if kind == "quest" and table in {"MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo", "MiniGameQuestInfo"}:
            npc_choices, monster_choices, item_choices, npc_id_choices = self._quest_editor_choices()
            dialog = MissionQuestEditorDialog(f"{title_prefix} mission quest in {project['name']}",
                resource, npc_choices=npc_choices, monster_choices=monster_choices,
                item_choices=item_choices, npc_id_choices=npc_id_choices, parent=self)
        elif kind == "dialogue" and table == "Script":
            npc_choices, quest_choices, script_choices, english_candidates = self._dialogue_editor_choices(source_resource_id)
            dialog = DynamicDialogueEditorDialog(f"{title_prefix} conversation in {project['name']}",
                resource, npc_choices=npc_choices, quest_choices=quest_choices,
                script_choices=script_choices, english_candidates=english_candidates, parent=self)
        else:
            dialog = ProjectResourceDialog(
                title_prefix + f" {kind.title()} in {project['name']}",
                resource, kind=kind, npc_choices=self._npc_appearance_choices(), placement=placement,
                appearance_source_id=appearance_source, parent=self)
        page = self.tabs.currentWidget()
        def save():
            try:
                edited = dialog.result_resource()
            except ValueError as exc:
                QMessageBox.warning(self, "Invalid resource values", str(exc)); return
            if existing_resource_id:
                resource_id = str(existing_resource_id)
            else:
                resource_id = f"project-resource:{project['project_id']}:{kind}:{uuid.uuid4().hex[:12]}"
            edited.update({"resource_id": resource_id, "kind": kind,
                           "table": resource.get("table", ""),
                           "source_resource_id": source_resource_id,
                           "provenance": {"project_id": project["project_id"],
                                          "source_resource_id": source_resource_id,
                                          "operation": "create" if create else "duplicate" if duplicate else "edit",
                                          "native_identity_field": identity_field}})
            if identity_field:
                identity_value = str(edited.get("data", {}).get(identity_field, ""))
                for other_id, other in list(self.catalog.get("entities", {}).items()) + self.project_authored_resources:
                    if other_id == existing_resource_id:
                        continue
                    if str(other.get("table", "")) != str(edited.get("table", "")):
                        continue
                    if str(other.get("data", {}).get(identity_field, "")) == identity_value:
                        QMessageBox.warning(self, "Identity already in use",
                            f"{identity_field} {identity_value} already exists in {edited.get('table')}. "
                            "Choose an unused native identity before saving this project resource.")
                        return
            try:
                saved_path = save_project_authored_resource(project, edited)
                self._reload_project_authored_resources()
                saved_entity = self.authored_resource_by_id[resource_id]
                self.show_resource(resource_id, saved_entity)
                self.validation.setPlainText(f"Saved project resource · {project['name']}\n"
                    f"Source: {saved_path.relative_to(project['project_root']).as_posix()}\n"
                    f"Provenance: {source_resource_id or 'created in this project'}\n"
                    "Original catalog records and installed resources were not modified.")
                self.build_output.setPlainText(f"Saved project-owned source: {saved_path}\n"
                                               "No generated catalog, base SQL, or installed resource was changed.")
                self._refresh_current_map_overlay()
                if isinstance(page, StoryPage):
                    page.search.clear()
                    for index in range(page.listing.count()):
                        if page.listing.item(index).data(Qt.ItemDataRole.UserRole) == resource_id:
                            page.listing.setCurrentRow(index)
                            break
                return True
            except (OSError, ValueError, KeyError) as exc:
                QMessageBox.critical(self, "Could not save project resource", str(exc))
        if isinstance(page, StoryPage):
            if page.editor is None:
                page.embed(dialog, save, field)
            return
        if dialog.exec() == QDialog.DialogCode.Accepted:
            save()

    def _reload_project_authored_resources(self):
        self.project_authored_resources = load_project_authored_resources(self.projects)
        self.authored_resource_by_id = dict(self.project_authored_resources)
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, CatalogPage):
                page.set_project_entities(self.project_authored_resources)

    def _requires_map_change_confirmation(self, path: Path) -> bool:
        current = getattr(self, "current_map_path", None)
        return current is not None and Path(path).resolve() != Path(current).resolve()

    def _refresh_current_map_overlay(self):
        document = self.maps.canvas.map_doc
        if not document:
            return
        zone_id = int(document["header"].get("zone_id", 0))
        overlay = map_server_overlay(self.catalog, self.projects, zone_id,
                                     self.resource_roots, self.maps.display_language)
        self.maps.canvas.update_server_overlay(overlay)
        if self.maps.asset_list.isVisible():
            self.maps._populate_asset_list()

    def show_resource(self, rid: str, entity: dict[str, Any], context: dict[str, Any] | None = None):
        if not getattr(self, "_saving_inline_selection", False):
            self._stash_inline_changes()
        if str(rid) in getattr(self, "authored_resource_by_id", {}):
            entity = self.authored_resource_by_id[str(rid)]
        draft = getattr(self, "pending_project_edits", {}).get(str(rid))
        # A map drag is the latest positional edit. Merge it after stashing
        # form edits, so reselecting an NPC cannot restore its pre-drag tile.
        if (draft is not None and context and context.get("kind") == "npc" and
                context.get("position")):
            draft["placement"] = copy.deepcopy(context["position"])
        self.current_resource_id = rid
        self.inspector.setPlainText(json.dumps({"resource_id": rid, **entity}, ensure_ascii=False, indent=2))
        data = entity.get("data", {}) if isinstance(entity.get("data"), dict) else {}
        table = str(entity.get("table", ""))
        kind = str(entity.get("kind", "resource"))
        kind = {"quest_source": "quest", "dialogue_script": "dialogue"}.get(kind, kind)
        if kind not in {"npc", "monster", "item", "quest", "dialogue"}:
            if table == "NPC":
                kind = "npc"
            elif table == "MonsterInfo":
                kind = "monster"
            elif table == "Script":
                kind = "dialogue"
            elif "Item" in table:
                kind = "item"
        title = catalog_entity_label(self.catalog, rid, entity, "English")
        summary = f"{kind.replace('_', ' ').title()}"
        if table:
            summary += f" · {table}"
        fields: list[tuple[str, Any]] = []
        direction_model = None
        colors = (0, 0)
        if kind == "npc" or table == "NPC":
            fields = [("NPC identity", data.get("NPCID", rid.rsplit(":", 1)[-1])),
                      ("Name in source", decode_legacy_text(data.get("Name", ""))),
                      ("Appearance sprite type", data.get("SpriteType", "Unknown")),
                      ("Race rule", data.get("Race", "Unspecified")),
                      ("Zone", data.get("ZoneID", "Unspecified")),
                      ("Main / sub color", f"{data.get('MainColor', '?')} / {data.get('SubColor', '?')}"),
                      ("Description", decode_legacy_text(data.get("Description", "")))]
            creature_id = data.get("NPCID")
            colors = (int(data.get("MainColor", 0) or 0), int(data.get("SubColor", 0) or 0))
        elif kind == "monster" or table == "MonsterInfo":
            fields = [(label, decode_legacy_text(data.get(key, "")) if isinstance(data.get(key), str) else data.get(key))
                      for label, key in (("Monster identity · MType", "MType"), ("Appearance · SType", "SType"),
                                         ("English name", "EName"), ("Source name", "HName"),
                                         ("Level", "Level"), ("Behavior", "MMode"), ("AI type", "AIType"),
                                         ("Monster class", "MonsterClass"), ("Main / sub color", "MColor"),
                                         ("Treasure enabled", "HasTreasure")) if data.get(key) not in (None, "")]
            colors = (int(data.get("MColor", 0) or 0), int(data.get("SColor", 0) or 0))
            creature_id = data.get("MType")
        elif entity.get("quest_model"):
            model = entity["quest_model"]
            summary = f"Quest record · {model.get('format', 'legacy definition')} · {model.get('source_status', 'status unknown')}"
            fields = [("Quest name", decode_legacy_text(model.get("name", ""))),
                      ("Description", decode_legacy_text(model.get("description", ""))),
                      ("Starting NPC", model.get("starting_npc", "Unresolved")),
                      ("Eligibility", model.get("eligibility", {})),
                      ("Prerequisites", model.get("prerequisites", [])),
                      ("Objectives", model.get("objectives", [])),
                      ("Completion", model.get("completion", {})),
                      ("Rewards", model.get("rewards", {}))]
            fields = [(name, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value)
                      for name, value in fields if value not in (None, "", [], {})]
        elif entity.get("dialogue_model"):
            model = entity["dialogue_model"]
            summary = f"Dialogue script · Script {model.get('script_id')} · {model.get('source_status', 'source status unknown')}"
            owner_edge = next((edge for edge in self.catalog.get("dependencies", [])
                               if edge.get("from") == rid and edge.get("relation") == "dialogue_for_npc"
                               and edge.get("status", "verified") == "verified"), None)
            owner_id = str(owner_edge.get("to")) if owner_edge else ""
            owner = (catalog_entity_label(self.catalog, owner_id,
                      self.catalog.get("entities", {}).get(owner_id, {}), "English") if owner_id
                     else decode_legacy_text(model.get("owner", "")))
            if _display_text_is_mojibake(owner):
                owner_data = self.catalog.get("entities", {}).get(owner_id, {}).get("data", {}) if owner_id else {}
                owner = f"NPC {owner_data.get('NPCID', '')}".strip() or "NPC owner"
            fields = [("Owner", owner),
                      ("Subject", "\n".join(decode_legacy_text(text) for text in model.get("subject_segments", []))),
                      ("Dialogue", "\n\n".join(decode_legacy_text(text) for text in model.get("content_segments", []))),
                      ("English translation", "Available as a linked candidate" if any(
                          edge.get("relation") == "has_script_translation_candidate" and
                          self.catalog.get("entities", {}).get(str(edge.get("to", "")), {}).get("data", {}).get("english")
                          for edge in self.catalog.get("dependencies", []) if edge.get("from") == rid)
                          else "No linked English candidate")]
        elif kind == "item" or table.endswith("Info") and "Item" in table:
            fields = [(label, decode_legacy_text(data.get(key, "")) if isinstance(data.get(key), str) else data.get(key))
                      for label, key in (("Item name", "EName"), ("Source name", "Name"),
                                         ("Item class", "IClass"), ("Item type", "IType"),
                                         ("Price", "Price"), ("Item level", "ItemLevel"),
                                         ("Race", "Race"), ("Volume", "Volume"),
                                         ("Weight", "Weight"), ("Requirements", "ReqAbility"))
                      if data.get(key) not in (None, "")]
        else:
            fields = [("Resource identity", rid), ("Source", entity.get("source", "Catalog record"))]
            for key in ("name", "title", "format", "zone_id", "source_status"):
                value = entity.get("map_model", {}).get(key) if key in {"format", "zone_id"} else entity.get(key)
                if value not in (None, ""):
                    fields.append((key.replace("_", " ").title(), value))
        if not fields:
            fields = [("Source table", table or "Not specified"), ("Record identity", entity.get("key", rid))]
        if kind in {"npc", "monster"} and creature_id is not None:
            try:
                creature_id = preview_creature_id(
                    self.projects, kind, int(creature_id), entity.get("_studio_resource", {}))
                direction_model = resolve_creature_animation_directions(
                    self.catalog, self.resource_roots, int(creature_id))
                fields.append(("Creature animation", f"{len(direction_model['actions'])} action(s) · eight directions checked"))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                fields.append(("Creature animation resources", f"Not resolved · {exc}"))
        self.current_resource_entity = copy.deepcopy(entity)
        self.current_resource_context = copy.deepcopy(context)
        self._current_resource_kind = kind if kind in {"npc", "monster", "item", "quest", "dialogue"} else None
        meta = entity.get("_studio_resource", {})
        self.details_panel.set_edit_target(project_owned=bool(meta), duplicable=bool(self._current_resource_kind))
        if meta:
            fields.extend([
                ("Project", meta.get("project_name", meta.get("project_id", ""))),
                ("Authored source", meta.get("source_path", "")),
                ("Appearance source identity", meta.get("appearance_source_id", "")),
            ])
        if context:
            if context.get("position"):
                position = context["position"]
                fields.append(("Map placement", f"Zone {position.get('zone_id', '?')} · "
                               f"tile ({position.get('x')}, {position.get('y')}) · "
                               f"direction {position.get('direction', '?')}"))
            fields.append(("Selected from", "Map scene"))
        self.details_panel.set_content(title, summary, fields, direction_model, colors)
        inline_placement = (context or {}).get("position") or meta.get("placement")
        self.details_panel.set_inline_resource(entity,
            appearance_choices=self._npc_appearance_choices(), placement=inline_placement,
            draft=draft)
        self.inspector_tabs.setCurrentIndex(0)
        self.dependencies.clear()
        neighbors = resource_neighbors(self.catalog, rid)
        for group, key in (("Dependencies", "dependencies"), ("Dependents", "dependents")):
            parent = QTreeWidgetItem([group, ""]); self.dependencies.addTopLevelItem(parent)
            for edge in neighbors[key]:
                resource_id = str(edge["resource"])
                label = catalog_entity_label(self.catalog, resource_id, edge.get("entity", {}), "English")
                child = QTreeWidgetItem([f"{edge.get('relation')} · {edge.get('status')}", label])
                child.setData(1, Qt.ItemDataRole.UserRole, resource_id)
                child.setToolTip(0, self._dependency_tooltip(edge)); parent.addChild(child)
            parent.setExpanded(True)
        selected_from = "map scene" if context else "resource browser"
        self.validation.setPlainText(f"Selected {title} from {selected_from}\nKind: {kind}\n"
                                     f"{len(neighbors['dependencies'])} catalog dependencies · "
                                     f"{len(neighbors['dependents'])} dependent resources.\n"
                                     "Double-click a relationship to navigate to its resource.")

    def _stash_inline_changes(self):
        if not hasattr(self, "pending_project_edits"):
            self.pending_project_edits = {}
        panel = getattr(self, "details_panel", None)
        resource_id = str(getattr(self, "current_resource_id", "") or "")
        if panel is None or not resource_id:
            return
        entity = getattr(panel, "_inline_entity", None) or {}
        meta = entity.get("_studio_resource", {})
        if not meta.get("resource_id"):
            return
        if panel.has_inline_changes():
            self.pending_project_edits[resource_id] = panel.inline_resource()
        elif resource_id in self.pending_project_edits:
            self.pending_project_edits.pop(resource_id, None)

    def _discard_pending_inline_resource(self, resource_id: str):
        if not hasattr(self, "pending_project_edits"):
            self.pending_project_edits = {}
        if resource_id:
            self.pending_project_edits.pop(str(resource_id), None)

    def _confirm_pending_project_changes(self, destination: str = "switching to another map") -> bool:
        self._stash_inline_changes()
        if not self.pending_project_edits:
            return True
        answer = QMessageBox.question(self, "Unsaved project edits",
            f"Save project edits before {destination}?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Discard:
            self.pending_project_edits.clear()
            if getattr(self.details_panel, "_inline_original", None) is not None:
                self.details_panel.discard_inline_edits()
            return True
        for resource_id, edited in list(self.pending_project_edits.items()):
            if not self._persist_inline_resource(edited):
                return False
            self.pending_project_edits.pop(resource_id, None)
        resource_id = str(getattr(self, "current_resource_id", "") or "")
        entity = getattr(self, "authored_resource_by_id", {}).get(resource_id)
        if entity:
            context = getattr(self, "current_resource_context", None)
            if context and context.get("kind") == "npc":
                overlay = getattr(getattr(self, "maps", None), "canvas", None)
                overlay_npcs = getattr(overlay, "server_overlay", {}).get("npcs", [])
                refreshed = next((npc for npc in overlay_npcs
                                  if str(npc.get("resource_id", "")) == resource_id), None)
                if refreshed:
                    context = {**refreshed, "kind": "npc"}
            self._saving_inline_selection = True
            try:
                self.show_resource(resource_id, entity, context=context)
            finally:
                self._saving_inline_selection = False
        return True

    def save_inline_resource(self, edited: dict[str, Any]) -> bool:
        if not self._persist_inline_resource(edited):
            return False
        resource_id = self.current_resource_id
        getattr(self, "pending_project_edits", {}).pop(str(resource_id), None)
        entity = self.authored_resource_by_id.get(str(resource_id))
        if not entity:
            return False
        context = self.current_resource_context
        if context and context.get("kind") == "npc":
            updated_context = next((npc for npc in self.maps.canvas.server_overlay.get("npcs", [])
                                    if str(npc.get("resource_id")) == str(resource_id)), None)
            if updated_context:
                context = {**updated_context, "kind": "npc"}
        self._saving_inline_selection = True
        try:
            self.show_resource(str(resource_id), entity, context=context)
        finally:
            self._saving_inline_selection = False
        return True

    def _persist_inline_resource(self, edited: dict[str, Any]) -> bool:
        import copy
        meta = edited.get("_studio_resource", {})
        project = next((item for item in self.projects if item["project_id"] == meta.get("project_id")), None)
        resource_id = str(meta.get("resource_id", self.current_resource_id or ""))
        if not project or not resource_id.startswith(f"project-resource:{meta.get('project_id')}:"):
            QMessageBox.warning(self, "Project resource unavailable", "The owning project could not be resolved.")
            return False
        table = str(edited.get("table", ""))
        identity_field = self._identity_field(edited, str(edited.get("kind", "resource")))
        if identity_field:
            identity_value = str(edited.get("data", {}).get(identity_field, ""))
            for other_id, other in list(self.catalog.get("entities", {}).items()) + self.project_authored_resources:
                if str(other_id) == resource_id or str(other.get("table", "")) != table:
                    continue
                if str(other.get("data", {}).get(identity_field, "")) == identity_value:
                    QMessageBox.warning(self, "Identity already in use",
                        f"{identity_field} {identity_value} already exists in {table}. Choose an unused value before saving.")
                    return False
        record = copy.deepcopy(edited)
        record.pop("_studio_resource", None)
        source_resource_id = meta.get("source_resource_id")
        appearance_source_id = record.pop("appearance_source_id", meta.get("appearance_source_id"))
        placement = record.pop("placement", meta.get("placement"))
        provenance = dict(meta.get("provenance", {}))
        provenance.update({"project_id": project["project_id"], "operation": "edit",
                           "source_resource_id": source_resource_id})
        record.update({"resource_id": resource_id, "source_resource_id": source_resource_id,
                       "appearance_source_id": appearance_source_id, "placement": placement,
                       "provenance": provenance})
        try:
            path = save_project_authored_resource(project, record)
            self._reload_project_authored_resources()
            self._refresh_current_map_overlay()
            self.validation.setPlainText(f"Saved project resource · {project['name']}\n"
                f"Source: {path.relative_to(project['project_root']).as_posix()}\n"
                "The project source was updated; stock resources and the generated catalog were left untouched.")
            self.build_output.setPlainText(f"Saved project-owned source: {path}\nNo game installation was modified.")
            return True
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.critical(self, "Could not save project resource", str(exc))
            return False

    def _navigate_dependency(self, item: QTreeWidgetItem, _column: int = 0):
        resource_id = item.data(1, Qt.ItemDataRole.UserRole)
        if not resource_id:
            return
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if not isinstance(page, CatalogPage):
                continue
            page.ensure_loaded()
            for row in range(page.listing.count()):
                if page.listing.item(row).data(Qt.ItemDataRole.UserRole) == resource_id:
                    self.tabs.setCurrentIndex(index)
                    page.listing.setCurrentRow(row)
                    return
        entity = self.catalog.get("entities", {}).get(str(resource_id))
        if entity:
            self.show_resource(str(resource_id), entity)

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
        path, _ = QFileDialog.getOpenFileName(self, "Open client MAP source", str(self.projects_root), "Map source (*.json)")
        if not path:
            return
        try:
            doc = load_map(Path(path))
            self.show_map(Path(path), doc)
        except Exception as exc:
            QMessageBox.critical(self, "Map load failed", str(exc))

    def check_output_folder(self, folder):
        if not self.configuration:
            return
        target = Path(folder).resolve()
        originals = [Path(p).resolve() for p in self.settings["studio_locations"][:2]]
        protected = originals + [self.configuration.workspace / name for name in
                                 ("foundation", "views", "updates", "projects", "prepared-configurations")]
        if any(target.is_relative_to(root) for root in protected):
            raise ValueError("Choose a separate output folder outside the originals and Studio-managed data.")

    def choose_compile_client(self):
        current = self.settings.get("compile_client") or self.client_root or Path.home()
        path = QFileDialog.getExistingDirectory(self, "Select clean game client (contains Data)", str(current))
        if path:
            self.settings["compile_client"] = path
            self._save_settings()
        return path

    def compile_saved_project(self):
        projects = [p for p in self.projects if p.get("update_recipe")]
        if not projects:
            QMessageBox.information(self, "Compile project", "No project declares an update recipe.")
            return
        if not self.undo_stack.isClean() or not self._confirm_pending_project_changes("compiling"):
            self.statusBar().showMessage("Save your project and map edits before compiling.")
            return
        project = projects[0]
        if len(projects) > 1:
            ids = [p["project_id"] for p in projects]
            choice, ok = QInputDialog.getItem(self, "Compile saved project", "Project", ids, 0, False)
            if not ok:
                return
            project = projects[ids.index(choice)]
        client = self.client_root if self.configuration else self.settings.get("compile_client") or self.choose_compile_client()
        if not client:
            return
        try:
            store = self.configuration.store if self.configuration else self.resource_workspace / "compiled-updates"
            seed = self.resource_roots.get("server", ROOT) / "initdb/DARKEDEN.sql"
            key, reused = compile_checkpoint(project["project_root"], Path(client), store, seed,
                                             vanilla_id=self.configuration.foundation if self.configuration else None,
                                             vanilla_files=self.configuration.files if self.configuration else None)
            if self.configuration:
                self.resume_configuration = (key, None)
            self.settings["export_checkpoint"] = key
            self._save_settings()
            message = ("Reused" if reused else "Compiled") + f" {project['name']} · {key}"
            self.build_output.setPlainText(message + "\nReady for Project → Export compiled update.")
            self.statusBar().showMessage(message)
            if self.configuration:
                self.reopen_configuration()
        except (ValueError, OSError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Project compilation failed", str(exc))

    def export_compiled_update(self):
        store = self.configuration.store if self.configuration else self.resource_workspace / "compiled-updates"
        checkpoints = {}
        try:
            for path in sorted((store / "checkpoints").glob("*.json")):
                row = read_checkpoint(store, path.stem)["update"]
                checkpoints[f"{row['project']} {row['project_version']} · {path.stem[:16]}"] = path.stem
            if not checkpoints:
                QMessageBox.information(self, "Export update", "Compile a saved project first.")
                return
            names = list(checkpoints)
            preferred = self.settings.get("export_checkpoint")
            index = next((i for i, name in enumerate(names) if checkpoints[name] == preferred), 0)
            choice, ok = QInputDialog.getItem(self, "Export compiled update", "Checkpoint", names, index, False)
            if not ok:
                return
            parent = QFileDialog.getExistingDirectory(self, "Select parent folder for exported update")
            if not parent:
                return
            key = checkpoints[choice]
            destination = Path(parent) / ("update-" + key[:16])
            for root in (*self.settings.get("studio_locations", [])[:2], self.settings.get("compile_client"), self.client_root,
                         self.resource_roots.get("server"), self.projects_root):
                if root and Path(root).resolve() in destination.resolve().parents:
                    raise ValueError("Choose an export folder outside your installations and project sources.")
            self.check_output_folder(destination)
            sequence, ok = QInputDialog.getInt(self, "Launcher package",
                "Publication sequence (0 for drag-and-drop only)", 0, 0, 2147483647)
            if not ok:
                return
            result = export_checkpoint(store, key, destination, sequence=sequence,
                                       vanilla_files=self.configuration.files if self.configuration else None)
            message = f"Exported {len(result['files'])} changed files to {destination}"
            self.build_output.setPlainText(message)
            self.statusBar().showMessage(message)
        except (ValueError, OSError, KeyError) as exc:
            QMessageBox.warning(self, "Update export failed", str(exc))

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

    def choose_localization_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose localization root", str(self.resource_roots.get("localization", ROOT / "localization")))
        if path:
            self.resource_roots["localization"] = Path(path); self._save_settings()
            QMessageBox.information(self, "Localization root", "Localization root saved. Restart or refresh the prepared catalog to index its translation records.")

    def choose_server_root(self):
        path = QFileDialog.getExistingDirectory(self, "Choose server checkout root", str(self.resource_roots.get("server", Path.home())))
        if path:
            self.resource_roots["server"] = Path(path); self._save_settings()
            QMessageBox.information(self, "Server root", "Server root saved for resolving file:server catalog resources.")

    def prepare_resource_workspace(self):
        path = self.resource_workspace if self.configuration else QFileDialog.getExistingDirectory(self, "Choose resource workspace directory",
                                                str(self.resource_workspace))
        if not path:
            return
        self.resource_workspace = Path(path).expanduser()
        export_maps = QMessageBox.question(
            self, "Readable map sources",
            "Prepare reusable MAP, SMP, and SSI decoded resources for faster map opening?\n\n"
            "Generated files are kept under prepared/ and will not overwrite project-authored sources.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes
        self.prepared_maps_enabled = export_maps
        force_rebuild = QMessageBox.question(
            self, "Full resource rebuild",
            "Force a full cache rebuild? This clears only generated indexes and prepared map caches.\n"
            "Project source files and original client/server resources are kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
        self._save_settings()
        self._start_preparation(export_maps, force_rebuild)

    def _start_preparation(self, export_maps: bool, force_rebuild: bool = False,
                            automatic: bool = False):
        if getattr(self, "resource_preparation_worker", None) and self.resource_preparation_worker.isRunning():
            return
        server_root = self.resource_roots.get("server", ROOT)
        client_roots = [self.resource_roots[key] for key in ("client-install", "client-source")
                        if key in self.resource_roots and self.resource_roots[key].is_dir()]
        self.prepare_action.setEnabled(False)
        self.preparation_bar.setRange(0, 0)
        self.preparation_bar.show()
        self.preparation_status.setText("Refreshing prepared resources…" if automatic else "Starting resource preparation…")
        worker = ResourcePreparationWorker(server_root, client_roots, self.resource_workspace,
                                           export_maps, force_rebuild,
                                           self.resource_roots.get("localization"))
        worker.progress.connect(self._resource_preparation_progress)
        worker.completed.connect(lambda result: self._resource_preparation_complete(result, automatic))
        worker.failed.connect(lambda message: self._resource_preparation_failed(message, automatic))
        worker.finished.connect(lambda: self.prepare_action.setEnabled(True))
        self.resource_preparation_worker = worker
        # Automatic cache reconciliation is optional background work. Give the
        # interactive UI the CPU when a large installed client is configured.
        worker.start(QThread.Priority.LowPriority if automatic else QThread.Priority.InheritPriority)

    def _resource_preparation_progress(self, event: dict[str, Any]):
        message = str(event.get("message") or event.get("phase") or "Preparing resources")
        if event.get("phase") == "inventory":
            reused = int(event.get("reused_hashes", 0))
            message += f" · reused {reused:,} file hashes"
        if event.get("phase") == "readable_export" and int(event.get("total", 0)) > 0:
            self.preparation_bar.setRange(0, int(event["total"]))
            self.preparation_bar.setValue(int(event.get("files", 0)))
        else:
            self.preparation_bar.setRange(0, 0)
        self.preparation_status.setText(message)
        self.build_output.setPlainText(message)

    def _resource_preparation_complete(self, result: dict[str, Any], automatic: bool = False):
        catalog_path = Path(result["catalog"])
        already_active = (automatic and not result.get("catalog_changed", True) and
                          catalog_path.resolve() == self.catalog_path.resolve())
        if not already_active:
            try:
                self._activate_prepared_catalog(catalog_path)
            except Exception as exc:
                self._resource_preparation_failed(f"Preparation completed, but its catalog could not be activated: {exc}", automatic)
                return
        self.preparation_bar.setRange(0, 1)
        self.preparation_bar.setValue(1)
        self.preparation_status.setText(
            f"Prepared {int(result['entities']):,} resources · {int(result['dependencies']):,} links · "
            f"{int(result.get('resource_failures', 0))} resource issue(s)")
        self.build_output.setPlainText(
            ("Prepared workspace incrementally refreshed; the active catalog was already current.\n\n"
             if already_active else "Prepared workspace incrementally refreshed.\n\n" if automatic
             else "Resource workspace prepared.\n\n") +
            f"Persistent combined catalog: {result['catalog']}\n"
            f"Client resources inventoried: {int(result['client_files']):,}\n"
            f"File hashes reused from prior preparation: {int(result['reused_hashes']):,}\n"
            f"Prepared map resources reused or refreshed: {int(result['readable_maps']):,}\n"
            f"Resource failures: {int(result.get('resource_failures', 0))} (details: {result.get('errors')})\n\n"
            "Generated cache/index files are separate from authored project sources. Client/server roots were read only.")
        QTimer.singleShot(6000, self.preparation_bar.hide)

    def _resource_preparation_failed(self, message: str, automatic: bool = False):
        self.preparation_bar.setRange(0, 1)
        self.preparation_bar.setValue(0)
        self.preparation_status.setText("Resource preparation failed")
        self.build_output.setPlainText(f"Resource workspace preparation failed:\n{message}")
        if not automatic:
            QMessageBox.critical(self, "Resource preparation failed", message)

    def extract_rpk_archive(self):
        archive, _ = QFileDialog.getOpenFileName(self, "Choose RPK archive", str(self.client_root or Path.home()),
                                                "RPK archives (*.rpk)")
        if not archive:
            return
        unrar, _ = QFileDialog.getOpenFileName(self, "Choose compatible UnRAR executable",
                                               "", "UnRAR executable (*.exe);;All files (*)")
        if not unrar:
            return
        destination = QFileDialog.getExistingDirectory(self, "Choose extracted-resource destination",
                                                       str(self.resource_workspace / "extracted"))
        if not destination:
            return
        try:
            self.check_output_folder(destination)
        except ValueError as exc:
            QMessageBox.warning(self, "Extraction folder", str(exc))
            return
        self.preparation_status.setText(f"Extracting {Path(archive).name}…")
        self.preparation_bar.setRange(0, 0)
        self.preparation_bar.show()
        worker = RpkExtractionWorker(Path(archive), Path(unrar), Path(destination))
        worker.completed.connect(self._rpk_extraction_complete)
        worker.failed.connect(self._rpk_extraction_failed)
        self.rpk_extraction_worker = worker
        worker.start()

    def _rpk_extraction_complete(self, message: str):
        self.preparation_bar.setRange(0, 1)
        self.preparation_bar.setValue(1)
        self.preparation_status.setText("RPK extraction complete")
        self.build_output.setPlainText(message)

    def _rpk_extraction_failed(self, message: str):
        self.preparation_bar.setRange(0, 1)
        self.preparation_bar.setValue(0)
        self.preparation_status.setText("RPK extraction failed")
        self.build_output.setPlainText(message)
        QMessageBox.critical(self, "RPK extraction failed", message)

    def about(self):
        QMessageBox.information(self, "Dark Eden Studio", "Initial development milestone\n\nLoads real map sources and the unified resource catalog through shared content_tools codecs. Map texture preview requires active client asset relationships in the selected catalog.")

    def choose_studio_folders(self):
        from startup import locations
        worker = getattr(self, "resource_preparation_worker", None)
        if worker and worker.isRunning():
            self.statusBar().showMessage("Wait for resource preparation to finish before changing folders.")
            return
        paths = locations(self.settings.get("studio_locations"), [])
        if paths and self.close():
            self.change_folders = [str(path) for path in paths]
            self.restart_configuration = True

    def reopen_configuration(self):
        worker = getattr(self, "resource_preparation_worker", None)
        if worker and worker.isRunning():
            self.statusBar().showMessage("Opening configuration after resource preparation finishes…")
            worker.finished.connect(self.reopen_configuration)
        elif self.close():
            self.restart_configuration = True

    def closeEvent(self, event):
        worker = getattr(self, "resource_preparation_worker", None)
        if worker and worker.isRunning():
            self.statusBar().showMessage("Finish preparing the current configuration before closing.")
            event.ignore()
            return
        if not self.undo_stack.isClean() and QMessageBox.question(self, "Unsaved map",
                "Discard unsaved map changes?") != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if isinstance(page, StoryPage) and page.editor is not None:
                self.tabs.setCurrentIndex(index)
                if QMessageBox.question(self, "Open project editor",
                        "Close Studio and discard the open editor draft?") != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
        if not self._confirm_pending_project_changes("closing Studio"):
            event.ignore()
            return
        self._save_settings(); super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="Dark Eden Studio")
    parser.add_argument("--configure", action="store_true", help="Change the three Studio folders")
    parser.add_argument("--workspace", help="Initial Studio workspace folder")
    parser.add_argument("--client-root", help="installed client root containing Data/")
    parser.add_argument("--server-root", help="server checkout root")
    options, qt_args = parser.parse_known_args()
    app = QApplication([sys.argv[0], *qt_args])
    app.setStyle("Fusion")
    QPixmapCache.setCacheLimit(128 * 1024)
    app.setStyleSheet("""
        QMainWindow, QWidget { background: #20252d; color: #e6e9ed; }
        QMenuBar, QMenu, QToolBar { background: #272e38; color: #e6e9ed; }
        QTabBar::tab { background: #2a313b; padding: 10px 20px; }
        QTabBar::tab:selected { background: #3b4b5e; border-bottom: 2px solid #d4b36b; }
        QLineEdit, QTextEdit, QListWidget, QTreeWidget { background: #141a21; border: 1px solid #39424e; }
        QDockWidget::title { background: #303945; padding: 6px; }
        QCheckBox { spacing: 5px; }
    """)
    from startup import configure
    resume = None
    while True:
        try:
            config = configure(app_settings_path(), PROJECT_ROOT, options, resume)
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(None, "Studio workspace", str(exc))
            options.configure = True
            resume = None
            continue
        if not config:
            break
        options.configure = False
        window = MainWindow(config)
        window.show()
        app.exec()
        if not window.restart_configuration:
            break
        options.selected_locations = window.change_folders
        resume = window.resume_configuration
        window.deleteLater()

if __name__ == "__main__":
    main()
