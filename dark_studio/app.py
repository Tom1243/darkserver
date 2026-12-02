Warning: truncated output (original token count: 28919)
Total output lines: 2041

"""Dark Eden Studio desktop shell. Resource data is loaded by content_tools."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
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
    QVBoxLayout, QWidget, QComboBox, QInputDialog, QPushButton, QProgressBar)

from core import (categorized_entities, discover_projects, load_catalog, load_map,
                  resolve_catalog_asset_path,
                  resolve_catalog_resource_path,
                  resource_neighbors, match_map_catalog_entity, resolve_map_visual_resources,
                  project_resource_roots, map_server_overlay, catalog_entity_label)
from rendering import AnimationFrameSource, IndexedSpriteSource, sprite_rgba, provider_sprite_rgba
from content_tools.visual import rasterize_indexed_sprite
from content_tools.maps import save_map_document_source
from content_tools.visual import decode_offset_index
from content_tools.resources import write_resource_catalog
from content_tools.maps import export_map_source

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
                                 "force_rebuild": self.force_rebuild})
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
        self.sele…16919 tokens truncated…   {"field": item.get("field"), "reference": item.get("reference"), "reason": item.get("reason")}
                for item in self.catalog.get("unresolved_references", [])
                if item.get("source") == map_resource_id
            ]
        self.validation.setPlainText("MAP decoded with content_tools.maps.load_map_resource.\n\n" +
                                     json.dumps(facts, indent=2))
        self.build_output.setPlainText(f"Loaded {path.name} through the shared MAP codec. Edits remain in memory until saved as readable source.")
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
        if data.get("kind") == "npc":
            position = data.get("position") or {}
            self.inspector.setPlainText(
                f"Server NPC · {data.get('display_name') or data.get('name')}\nIdentity: {data.get('npc_id')}\n"
                f"Appearance sprite type: {data.get('sprite_type')}\nRace: {data.get('race')}\n"
                f"Zone position: {position.get('x', 'unresolved')}, {position.get('y', 'unresolved')}\n"
                f"Direction: {position.get('direction', 'unresolved')}\nPosition source: {position.get('evidence', data.get('position_status'))}\n\n"
                "The map overlay uses configured server data; it does not simulate NPC animation.")
        elif data.get("kind") == "monster_spawn_region":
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
        else:
            self.inspector.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))

    def _update_window_title(self, _clean=False):
        dirty = "*" if not self.undo_stack.isClean() else ""
        self.setWindowTitle(f"Dark Eden Studio{dirty}")

    def save_map_source(self):
        canvas = self.maps.canvas
        if canvas.map_doc is None:
            return
        path = self.current_map_path
        if path is None or path.suffix.casefold() != ".json":
            self.save_map_source_as(); return
        try:
            source_file = path.name[:-5] if path.name.casefold().endswith(".json") else path.name + ".map"
            save_map_document_source(canvas.map_doc, path, source_file)
            paired_path = getattr(self.maps, "current_paired_path", None)
            if paired_path and canvas.paired_collision_doc is not None:
                save_map_document_source(canvas.paired_collision_doc, paired_path, paired_path.name[:-5])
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
        filename, _ = QFileDialog.getSaveFileName(self, "Save readable map source", str(PROJECT_ROOT / default),
                                                  "Map source (*.map.json)")
        if not filename:
            return
        path = Path(filename)
        if not path.name.casefold().endswith(".map.json"):
            path = path.with_name(path.name + ".map.json")
        try:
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
        path = QFileDialog.getExistingDirectory(self, "Choose resource workspace directory",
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
        worker.start()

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
        try:
            self._activate_prepared_catalog(Path(result["catalog"]))
        except Exception as exc:
            self._resource_preparation_failed(f"Preparation completed, but its catalog could not be activated: {exc}", automatic)
            return
        self.preparation_bar.setRange(0, 1)
        self.preparation_bar.setValue(1)
        self.preparation_status.setText(
            f"Prepared {int(result['entities']):,} resources · {int(result['dependencies']):,} links · "
            f"{int(result.get('resource_failures', 0))} resource issue(s)")
        self.build_output.setPlainText(
            ("Prepared workspace incrementally refreshed.\n\n" if automatic else "Resource workspace prepared.\n\n") +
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
    window = MainWindow(options); window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
