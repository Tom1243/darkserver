"""Human-readable resource details and lazy creature-direction previews."""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QLabel,
                               QPushButton, QScrollArea, QSpinBox, QVBoxLayout,
                               QWidget)

from content_tools.visual import rasterize_indexed_sprite
from rendering import IndexedSpriteSource


class ResourceDetailsPanel(QWidget):
    """Readable properties, with a deliberately lazy creature visual panel."""
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        self.title = QLabel("Select a resource")
        self.title.setObjectName("ResourceTitle")
        self.title.setWordWrap(True)
        self.summary = QLabel("Resource properties and linked behavior appear here.")
        self.summary.setWordWrap(True)
        root.addWidget(self.title)
        root.addWidget(self.summary)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.form = QFormLayout()
        self.body_layout.addLayout(self.form)
        self.direction_group = QGroupBox("Creature appearance and animation")
        direction_layout = QVBoxLayout(self.direction_group)
        controls = QFormLayout()
        self.action_select = QComboBox()
        self.direction_select = QComboBox()
        self.frame_select = QSpinBox()
        self.frame_select.setRange(0, 0)
        self.mirror_source = QComboBox()
        controls.addRow("Action", self.action_select)
        controls.addRow("Facing direction", self.direction_select)
        controls.addRow("Frame", self.frame_select)
        controls.addRow("Preview source direction", self.mirror_source)
        direction_layout.addLayout(controls)
        self.mirror_button = QPushButton("Preview mirrored draft for this direction")
        direction_layout.addWidget(self.mirror_button)
        self.preview = QLabel("No animation preview loaded")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(180)
        self.preview.setStyleSheet("background:#111820; border:1px solid #39424e;")
        direction_layout.addWidget(self.preview)
        self.direction_status = QLabel("")
        self.direction_status.setWordWrap(True)
        direction_layout.addWidget(self.direction_status)
        self.body_layout.addWidget(self.direction_group)
        self.body_layout.addStretch(1)
        self.scroll.setWidget(self.body)
        root.addWidget(self.scroll, 1)
        self.direction_model: dict[str, Any] | None = None
        self.color_set_ids = (0, 0)
        self._mirror_preview = False
        self._mirrored_draft: dict[str, Any] | None = None
        self.direction_group.hide()
        self.action_select.currentIndexChanged.connect(self._action_changed)
        self.direction_select.currentIndexChanged.connect(self._selection_changed)
        self.frame_select.valueChanged.connect(self._render_direction)
        self.mirror_source.currentIndexChanged.connect(self._mirror_source_changed)
        self.mirror_button.clicked.connect(self._create_mirror_draft)

    def set_content(self, title: str, summary: str, fields: list[tuple[str, Any]],
                    direction_model: dict[str, Any] | None = None,
                    color_set_ids: tuple[int, int] = (0, 0)):
        self.title.setText(title)
        self.summary.setText(summary)
        while self.form.rowCount():
            self.form.removeRow(0)
        for label, value in fields:
            rendered = json.dumps(value, ensure_ascii=False, indent=2) if isinstance(value, (dict, list)) else str(value)
            value_label = QLabel(rendered)
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.form.addRow(f"{label}:", value_label)
        self.direction_model = direction_model
        self.color_set_ids = color_set_ids
        self._mirrored_draft = None
        self._mirror_preview = False
        if not direction_model or not direction_model.get("actions"):
            self.direction_group.hide()
            return
        self.direction_group.show()
        self.action_select.blockSignals(True)
        self.action_select.clear()
        for action in direction_model["actions"]:
            action_id = int(action["action"])
            label = "Stand" if action_id == 0 else f"Action {action_id}"
            self.action_select.addItem(f"{label} · {action_id}", action_id)
        self.action_select.blockSignals(False)
        self._refresh_direction_options()

    def _current_action(self) -> dict[str, Any] | None:
        if not self.direction_model:
            return None
        action_id = int(self.action_select.currentData() or 0)
        return next((item for item in self.direction_model["actions"]
                     if int(item["action"]) == action_id), None)

    def _refresh_direction_options(self):
        action = self._current_action()
        if not action:
            return
        self.direction_select.blockSignals(True)
        self.direction_select.clear()
        for item in action["directions"]:
            status = item["availability"].title()
            fraction = f"{item['available_components']}/{item['component_count']} parts"
            self.direction_select.addItem(f"Direction {item['direction']} · {status} · {fraction}",
                                          int(item["direction"]))
        self.direction_select.blockSignals(False)
        self._selection_changed()

    def _action_changed(self, _index: int):
        self._mirror_preview = False
        self._mirrored_draft = None
        self._refresh_direction_options()

    def _selection_changed(self, *_args):
        self._mirror_preview = False
        action = self._current_action()
        if not action or self.direction_select.currentData() is None:
            return
        direction = int(self.direction_select.currentData())
        selected = next((item for item in action["directions"]
                         if int(item["direction"]) == direction), None)
        if selected is None:
            return
        counts = [len(component.get("frames", [])) for component in selected["components"]]
        self.frame_select.setRange(0, max(0, max(counts, default=1) - 1))
        self.frame_select.setValue(0)
        native = [item for item in action["directions"] if item["availability"] == "available"]
        current_source = self.mirror_source.currentData()
        self.mirror_source.blockSignals(True)
        self.mirror_source.clear()
        for item in native:
            self.mirror_source.addItem(f"Direction {item['direction']}", int(item["direction"]))
        if current_source is not None:
            index = self.mirror_source.findData(current_source)
            if index >= 0:
                self.mirror_source.setCurrentIndex(index)
        self.mirror_source.blockSignals(False)
        self.mirror_button.setEnabled(selected["availability"] != "available" and bool(native))
        self.mirror_source.setEnabled(bool(native))
        self._render_direction()

    def _create_mirror_draft(self):
        action = self._current_action()
        if not action or self.direction_select.currentData() is None or self.mirror_source.currentData() is None:
            return
        target = int(self.direction_select.currentData())
        source = int(self.mirror_source.currentData())
        source_row = next((item for item in action["directions"]
                           if int(item["direction"]) == source), None)
        if source_row is None:
            return
        components = []
        for component in source_row["components"]:
            frames = []
            for frame in component["frames"]:
                sprite = IndexedSpriteSource(self.direction_model["sprite_pack"],
                                             self.direction_model["index"]).get(int(frame["sprite_id"]))
                frames.append({**frame, "x_offset": -int(frame["x_offset"]) - int(sprite["width"]),
                               "mirrored_preview": True})
            components.append({**component, "frames": frames})
        self._mirrored_draft = {"action": int(action["action"]), "source_direction": source,
                                "target_direction": target, "components": components,
                                "metadata_preserved": ("frame_id", "sprite_type", "sprite_id", "y_offset")}
        self._mirror_preview = True
        self._render_direction()

    def _mirror_source_changed(self, *_args):
        if self._mirror_preview:
            self._create_mirror_draft()
        else:
            self._render_direction()

    def _render_direction(self, *_args):
        action = self._current_action()
        if not action or self.direction_select.currentData() is None:
            return
        direction = int(self.direction_select.currentData())
        row = next((item for item in action["directions"]
                    if int(item["direction"]) == direction), None)
        if row is None:
            self.preview.setText("Direction metadata is unavailable")
            return
        mirrored = self._mirror_preview and self._mirrored_draft is not None
        frame_index = int(self.frame_select.value())
        frames = []
        render_components = (self._mirrored_draft["components"] if mirrored else row["components"])
        for component in render_components:
            component_frames = component.get("frames", [])
            if not component_frames:
                continue
            frame = component_frames[min(frame_index, len(component_frames) - 1)]
            try:
                provider = IndexedSpriteSource(self.direction_model["sprite_pack"], self.direction_model["index"])
                sprite = provider.get(int(frame["sprite_id"]))
                raw = rasterize_indexed_sprite(sprite, self.color_set_ids)
                image = QImage(raw, int(sprite["width"]), int(sprite["height"]),
                               int(sprite["width"]) * 4, QImage.Format.Format_RGBA8888).copy()
                if mirrored:
                    image = image.flipped(Qt.Orientation.Horizontal)
                frames.append((int(frame["x_offset"]), int(frame["y_offset"]), image))
            except (OSError, ValueError, KeyError) as exc:
                self.direction_status.setText(f"Preview unavailable: {exc}")
                self.preview.setText("Preview unavailable")
                return
        if not frames:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("No valid frame for this direction")
        else:
            left = min(x for x, _y, _image in frames)
            top = min(y for _x, y, _image in frames)
            right = max(x + image.width() for x, _y, image in frames)
            bottom = max(y + image.height() for _x, y, image in frames)
            canvas = QImage(max(1, right-left), max(1, bottom-top), QImage.Format.Format_RGBA8888)
            canvas.fill(Qt.GlobalColor.transparent)
            painter = QPainter(canvas)
            for x, y, image in frames:
                painter.drawImage(x-left, y-top, image)
            painter.end()
            self.preview.setPixmap(QPixmap.fromImage(canvas).scaled(
                250, 190, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        if mirrored:
            source = self._mirrored_draft["source_direction"]
            self.direction_status.setText(
                f"Mirrored preview draft: direction {source} → {direction}. Frame IDs, sprite types, sprite IDs, "
                "and vertical offsets are retained; horizontal offsets are reflected. This preview does not alter "
                "the installed pack or save a deployable binary.")
        else:
            count, total = row["available_components"], row["component_count"]
            parts = "; ".join(f"sprite type {c['sprite_type']}: {len(c.get('frames', []))} frame(s)"
                               for c in row["components"])
            issue = " · " + "; ".join(row["issues"]) if row["issues"] else ""
            self.direction_status.setText(f"Native {row['availability']} · {count}/{total} body parts · {parts}{issue}")
