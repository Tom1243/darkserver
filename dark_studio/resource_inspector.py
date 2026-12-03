"""Human-readable resource details and lazy creature-direction previews."""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from content_tools.visual import rasterize_indexed_sprite
from rendering import IndexedSpriteSource


class ResourceDetailsPanel(QWidget):
    """Readable properties, with a deliberately lazy creature visual panel."""
    edit_requested = Signal()
    duplicate_requested = Signal()
    create_requested = Signal()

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
        project_row = QHBoxLayout()
        project_row.addWidget(QLabel("Author into project"))
        self.project_select = QComboBox()
        project_row.addWidget(self.project_select, 1)
        root.addLayout(project_row)
        actions = QHBoxLayout()
        self.edit_button = QPushButton("Edit project resource")
        self.duplicate_button = QPushButton("Duplicate into project")
        self.create_button = QPushButton("Create new resource")
        actions.addWidget(self.edit_button)
        actions.addWidget(self.duplicate_button)
        actions.addWidget(self.create_button)
        root.addLayout(actions)
        self.edit_button.clicked.connect(self.edit_requested)
        self.duplicate_button.clicked.connect(self.duplicate_requested)
        self.create_button.clicked.connect(self.create_requested)
        self.edit_button.setEnabled(False)
        self.duplicate_button.setEnabled(False)
        self.create_button.setEnabled(False)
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

    def set_projects(self, projects: list[dict[str, Any]]):
        self.project_select.clear()
        for project in projects:
            if "studio_resources" in project.get("resolved_resources", {}):
                self.project_select.addItem(project["name"], project["project_id"])
        available = self.project_select.count() > 0
        self.duplicate_button.setEnabled(available)
        self.create_button.setEnabled(available)

    def set_edit_target(self, *, project_owned: bool, duplicable: bool = True):
        self.edit_button.setEnabled(project_owned and self.project_select.count() > 0)
        self.duplicate_button.setEnabled(duplicable and self.project_select.count() > 0)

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


class ProjectResourceDialog(QDialog):
    """Typed, source-preserving form for saving a resource into a project."""
    LABELS = {
        "NPCID": "NPC identity", "Name": "NPC name", "SpriteType": "Server appearance type",
        "Race": "Race access", "MainColor": "Main color set", "SubColor": "Secondary color set",
        "ZoneID": "Zone identity", "ClanType": "Affiliation / clan type", "ShowInMinimap": "Show on minimap",
        "TaxingCastleZoneID": "Taxing castle zone", "MType": "Monster identity", "SType": "Appearance sprite type",
        "EName": "English name", "HName": "Source-language name", "IClass": "Item class",
        "IType": "Item type", "QuestID": "Quest identity", "ScriptID": "Dialogue script identity",
        "Description": "Description", "Actions": "Actions", "Conditions": "Conditions",
    }
    RACES = ((0, "Slayer"), (1, "Vampire"), (2, "Ousters"), (4, "Neutral / all races"))
    LONG_TEXT = {"Description", "Actions", "Conditions", "Dialogue", "Subject"}
    MODEL_LABELS = {"name": "Quest name", "description": "Quest description",
                    "starting_npc": "Starting NPC", "eligibility": "Race / grade eligibility",
                    "prerequisites": "Prerequisites", "objectives": "Objectives",
                    "completion": "Completion conditions", "rewards": "Rewards",
                    "owner": "Dialogue owner", "script_id": "Script identity",
                    "subject_segments": "Dialogue choices / subjects",
                    "content_segments": "Dialogue text segments"}

    def __init__(self, title: str, entity: dict[str, Any], *, kind: str,
                 npc_choices: list[tuple[int, str]], placement: dict[str, Any] | None = None,
                 appearance_source_id: int | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(680, 760)
        self.kind = kind
        self.original = json.loads(json.dumps(entity, ensure_ascii=False, default=str))
        self._widgets: dict[tuple[str, str], QWidget] = {}
        root = QVBoxLayout(self)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        body = QWidget(); layout = QVBoxLayout(body)
        data = self.original.setdefault("data", {})
        form = QFormLayout()
        preferred = {
            "npc": ["Name", "NPCID", "SpriteType", "Race", "MainColor", "SubColor", "ClanType",
                    "ZoneID", "ShowInMinimap", "Description", "TaxingCastleZoneID"],
            "monster": ["MType", "SType", "EName", "HName", "Level", "MColor", "SColor", "MMode", "AIType"],
            "item": ["EName", "Name", "IClass", "IType", "Price", "ItemLevel", "Race", "Volume", "Weight"],
        }.get(kind, [])
        keys = [key for key in preferred if key in data]
        keys.extend(key for key in data if key not in keys)
        for key in keys:
            value = data[key]
            label = self.LABELS.get(key, key.replace("_", " ").title())
            if key == "Race" and kind == "npc":
                widget = QComboBox()
                for race_id, race_name in self.RACES:
                    widget.addItem(race_name, str(race_id) if isinstance(value, str) else race_id)
                current = widget.findData(str(value) if isinstance(value, str) else value)
                if current >= 0:
                    widget.setCurrentIndex(current)
                else:
                    widget.addItem(f"Other ({value})", value); widget.setCurrentIndex(widget.count() - 1)
            elif key == "ShowInMinimap":
                widget = QCheckBox("Enabled")
                widget.setChecked(str(value).casefold() not in {"0", "false", "no", ""})
            elif isinstance(value, bool):
                widget = QCheckBox("Enabled"); widget.setChecked(value)
            elif isinstance(value, int) or (isinstance(value, str) and key.lower().endswith(("id", "type", "color", "level", "price", "count", "race", "volume", "weight")) and value.lstrip("-+").isdigit()):
                widget = QSpinBox(); widget.setRange(-2_147_483_648, 2_147_483_647); widget.setValue(int(value))
            elif key in self.LONG_TEXT or isinstance(value, (dict, list)):
                widget = QPlainTextEdit()
                widget.setPlainText(json.dumps(value, ensure_ascii=False, indent=2) if isinstance(value, (dict, list)) else str(value))
                widget.setMinimumHeight(70)
            else:
                widget = QLineEdit("" if value is None else str(value))
            form.addRow(label + ":", widget)
            self._widgets[("data", key)] = widget
        layout.addWidget(QLabel("Project-owned definition"))
        layout.addLayout(form)

        self.appearance_source = None
        if kind == "npc":
            visual_box = QGroupBox("Appearance source")
            visual_layout = QFormLayout(visual_box)
            self.appearance_source = QComboBox()
            self.appearance_source.setEditable(True)
            for npc_id, name in npc_choices:
                self.appearance_source.addItem(f"{name} · NPC {npc_id}", int(npc_id))
            if appearance_source_id is not None:
                index = self.appearance_source.findData(int(appearance_source_id))
                if index >= 0:
                    self.appearance_source.setCurrentIndex(index)
                elif self.appearance_source.count() == 0:
                    self.appearance_source.addItem(f"NPC {appearance_source_id}", int(appearance_source_id))
                    self.appearance_source.setCurrentIndex(0)
            visual_layout.addRow("Reuse visual identity", self.appearance_source)
            layout.addWidget(visual_box)

        self.placement_widgets = {}
        if kind == "npc":
            position = dict(placement or {})
            location_box = QGroupBox("Map placement")
            location_form = QFormLayout(location_box)
            for key, label, default, low, high in (
                    ("zone_id", "Zone", 0, 0, 65535), ("x", "Tile X", 0, 0, 65535),
                    ("y", "Tile Y", 0, 0, 65535), ("direction", "Facing direction (0–7)", 1, 0, 7)):
                spin = QSpinBox(); spin.setRange(low, high); spin.setValue(int(position.get(key, default)))
                location_form.addRow(label, spin); self.placement_widgets[key] = spin
            layout.addWidget(location_box)

        for key in ("quest_model", "dialogue_model"):
            if key not in self.original:
                continue
            model_box = QGroupBox("Quest definition" if key == "quest_model" else "Dialogue definition")
            model_form = QFormLayout(model_box)
            model = self.original[key]
            if not isinstance(model, dict):
                model = {"definition": model}
            for field, value in model.items():
                label = self.MODEL_LABELS.get(field, field.replace("_", " ").title())
                if isinstance(value, list) and all(isinstance(item, str) for item in value):
                    widget = QPlainTextEdit("\n".join(value))
                    widget.setPlaceholderText("One entry per line")
                    widget.setMinimumHeight(64)
                elif field in {"description", "text"} and isinstance(value, str):
                    widget = QPlainTextEdit(value); widget.setMinimumHeight(90)
                elif isinstance(value, (dict, list)):
                    widget = QPlainTextEdit(json.dumps(value, ensure_ascii=False, indent=2))
                    widget.setMinimumHeight(80)
                elif isinstance(value, bool):
                    widget = QCheckBox("Enabled"); widget.setChecked(value)
                elif isinstance(value, int):
                    widget = QSpinBox(); widget.setRange(-2_147_483_648, 2_147_483_647); widget.setValue(value)
                else:
                    widget = QLineEdit("" if value is None else str(value))
                if field in {"format", "source_status", "server_support", "supported_tags", "encoding"}:
                    widget.setEnabled(False)
                model_form.addRow(label + ":", widget)
                self._widgets[("model", f"{key}.{field}")] = widget
            layout.addWidget(model_box)

        scroll.setWidget(body); root.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); root.addWidget(buttons)

    def result_resource(self) -> dict[str, Any]:
        import copy
        resource = copy.deepcopy(self.original)
        for (group, key), widget in self._widgets.items():
            if group == "model":
                model_key, field = key.split(".", 1)
                model = resource.get(model_key)
                if not isinstance(model, dict):
                    model = {"definition": model}
                    resource[model_key] = model
                old_value = model.get(field)
                if isinstance(widget, QCheckBox):
                    value = widget.isChecked()
                elif isinstance(widget, QSpinBox):
                    value = widget.value() if isinstance(old_value, int) else str(widget.value())
                elif isinstance(widget, QPlainTextEdit):
                    text = widget.toPlainText()
                    if isinstance(old_value, list) and all(isinstance(item, str) for item in old_value):
                        value = [line for line in text.splitlines() if line.strip()]
                    elif isinstance(old_value, (dict, list)):
                        try:
                            value = json.loads(text)
                        except json.JSONDecodeError as exc:
                            raise ValueError(f"{field.replace('_', ' ')} must remain valid structured data: {exc}") from exc
                    else:
                        value = text
                elif isinstance(widget, QLineEdit):
                    value = widget.text()
                else:
                    continue
                model[field] = value
                continue
            old_value = resource["data"].get(key)
            if isinstance(widget, QComboBox):
                value = widget.currentData()
            elif isinstance(widget, QCheckBox):
                value = int(widget.isChecked()) if isinstance(old_value, (int, str)) else widget.isChecked()
                if isinstance(old_value, str):
                    value = str(value)
            elif isinstance(widget, QSpinBox):
                value = widget.value() if isinstance(old_value, int) else str(widget.value())
            elif isinstance(widget, QPlainTextEdit):
                value = widget.toPlainText()
                if isinstance(old_value, (dict, list)):
                    try:
                        value = json.loads(value)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"{key} must remain valid structured data: {exc}") from exc
            elif isinstance(widget, QLineEdit):
                value = widget.text()
            else:
                continue
            resource["data"][key] = value
        if self.appearance_source is not None:
            resource["appearance_source_id"] = self.appearance_source.currentData()
        if self.placement_widgets:
            resource["placement"] = {key: widget.value() for key, widget in self.placement_widgets.items()}
        return resource
