"""Human-readable resource details and lazy creature-direction previews."""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget, QTableWidget,
                               QTableWidgetItem, QHeaderView, QTreeWidget,
                               QTreeWidgetItem)

from content_tools.story_links import matches_translation
from content_tools.text_encoding import decode_legacy_text
from content_tools.visual import rasterize_indexed_sprite
from content_tools.dialogue_text import compile_legacy_dialogue
from rendering import IndexedSpriteSource


class ResourceDetailsPanel(QWidget):
    """Readable properties, with a deliberately lazy creature visual panel."""
    edit_requested = Signal()
    duplicate_requested = Signal()
    create_requested = Signal()
    inline_save_requested = Signal(dict)
    inline_discarded = Signal(str)

    RACE_OPTIONS = ((0, "Slayer-only (0)"), (1, "Vampire-only (1)"),
                    (2, "Ousters-only (2)"), (3, "Monster (3)"),
                    (4, "All player races (4 · UNKNOWN)"))
    FIELD_LABELS = {"NPCID": "NPC identity", "Name": "Name", "SpriteType": "Appearance type",
                    "Race": "Race restriction", "MainColor": "Main color set",
                    "SubColor": "Secondary color set", "ClanType": "Affiliation code",
                    "ZoneID": "Zone", "ShowInMinimap": "Show on minimap",
                    "TaxingCastleZoneID": "Taxing castle zone", "Description": "Description",
                    "MType": "Monster identity", "SType": "Appearance sprite type",
                    "EName": "English name", "HName": "Source name", "IClass": "Item class",
                    "IType": "Item type", "Price": "Price", "Level": "Level",
                    "QuestID": "Quest identity", "ScriptID": "Script identity"}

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
        self.inline_group = QGroupBox("Edit project resource")
        inline_layout = QVBoxLayout(self.inline_group)
        self.inline_form = QFormLayout()
        inline_layout.addLayout(self.inline_form)
        self.placement_group = QGroupBox("Map placement")
        self.placement_form = QFormLayout(self.placement_group)
        self.placement_group.setToolTip("These values are saved to the project and update the map overlay. "
                                        "Animation preview controls below do not change saved placement.")
        inline_layout.addWidget(self.placement_group)
        self.facing_note = QLabel("")
        self.facing_note.setWordWrap(True)
        inline_layout.addWidget(self.facing_note)
        inline_actions = QHBoxLayout()
        self.inline_status = QLabel("Changes are saved to this project's source.")
        self.inline_status.setWordWrap(True)
        self.inline_save_button = QPushButton("Save project changes")
        self.inline_discard_button = QPushButton("Discard edits")
        inline_actions.addWidget(self.inline_save_button)
        inline_actions.addWidget(self.inline_discard_button)
        inline_layout.addLayout(inline_actions)
        self.body_layout.addWidget(self.inline_group)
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
        controls.addRow("Animation preview direction · not saved", self.direction_select)
        controls.addRow("Frame", self.frame_select)
        controls.addRow("Preview source direction", self.mirror_source)
        direction_layout.addLayout(controls)
        self.mirror_button = QPushButton("Preview mirrored animation (not saved)")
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
        self._inline_widgets: dict[str, QWidget] = {}
        self._placement_widgets: dict[str, QWidget] = {}
        self._appearance_source_widget: QComboBox | None = None
        self._inline_entity: dict[str, Any] | None = None
        self._inline_original: dict[str, Any] | None = None
        self._inline_original_placement: dict[str, Any] | None = None
        self.direction_group.hide()
        self.inline_group.hide()
        self.action_select.currentIndexChanged.connect(self._action_changed)
        self.direction_select.currentIndexChanged.connect(self._selection_changed)
        self.frame_select.valueChanged.connect(self._render_direction)
        self.mirror_source.currentIndexChanged.connect(self._mirror_source_changed)
        self.mirror_button.clicked.connect(self._create_mirror_draft)
        self.inline_save_button.clicked.connect(self._save_inline)
        self.inline_discard_button.clicked.connect(self.discard_inline_edits)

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
        self.edit_button.setText("Full editor…" if project_owned else "Edit project resource")
        self.duplicate_button.setEnabled(duplicable and self.project_select.count() > 0)

    def set_inline_resource(self, entity: dict[str, Any] | None, *,
                            appearance_choices: list[tuple[int, str]] | None = None,
                            placement: dict[str, Any] | None = None,
                            draft: dict[str, Any] | None = None):
        """Show direct, typed controls for a saved project resource."""
        self._clear_form(self.inline_form)
        self._clear_form(self.placement_form)
        self._inline_widgets.clear()
        self._placement_widgets.clear()
        self._appearance_source_widget = None
        self._inline_entity = None
        self._inline_original = None
        self._inline_original_placement = None
        meta = (entity or {}).get("_studio_resource", {})
        data = (entity or {}).get("data", {})
        if not meta or not isinstance(data, dict):
            self.inline_group.hide()
            return
        import copy
        self._inline_entity = copy.deepcopy(entity)
        self._inline_original = copy.deepcopy(entity)
        # Overlay positions also carry display evidence (for example, where the
        # placement came from). That metadata is not an authored edit.
        self._inline_original_placement = self._normalize_placement(meta.get("placement"))
        kind = str(entity.get("kind", "resource"))
        self.inline_group.setTitle(f"Edit {kind.replace('_', ' ').title()} directly")
        preferred = [key for key in ("Name", "NPCID", "SpriteType", "Race", "MainColor", "SubColor",
                                      "ClanType", "ZoneID", "ShowInMinimap", "Description") if key in data]
        keys = preferred + [key for key in data if key not in preferred]
        draft_data = draft.get("data", {}) if isinstance(draft, dict) else {}
        for key in keys:
            value = draft_data.get(key, data[key])
            widget = self._make_inline_field(key, value, kind)
            self._inline_widgets[key] = widget
            self.inline_form.addRow(self.FIELD_LABELS.get(key, key.replace("_", " ").title()) + ":", widget)

        if kind == "npc":
            choices = list(appearance_choices or [])
            current_appearance = draft.get("appearance_source_id") if isinstance(draft, dict) else None
            if current_appearance is None:
                current_appearance = meta.get("appearance_source_id", entity.get("appearance_source_id"))
            self._appearance_source_widget = QComboBox()
            for npc_id, label in choices:
                self._appearance_source_widget.addItem(label, int(npc_id))
            try:
                appearance_id = int(current_appearance) if current_appearance is not None else None
            except (TypeError, ValueError):
                appearance_id = None
            if current_appearance is not None:
                appearance_index = (self._appearance_source_widget.findData(appearance_id)
                                    if appearance_id is not None else -1)
                if appearance_index < 0:
                    self._appearance_source_widget.addItem(f"NPC {current_appearance} · unresolved", current_appearance)
                    appearance_index = self._appearance_source_widget.count() - 1
                self._appearance_source_widget.setCurrentIndex(appearance_index)
            self.inline_form.addRow("Reuse appearance from:", self._appearance_source_widget)

            draft_placement = draft.get("placement") if isinstance(draft, dict) else None
            position = dict(draft_placement or placement or meta.get("placement") or {})
            def number(value, fallback):
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return fallback
            for key, title, default, maximum in (
                    ("zone_id", "Placement zone", number(data.get("ZoneID", 0), 0), 65535),
                    ("x", "Tile X", 0, 65535), ("y", "Tile Y", 0, 65535)):
                spin = QSpinBox(); spin.setRange(0, maximum); spin.setValue(number(position.get(key, default), default))
                self.placement_form.addRow(title + ":", spin); self._placement_widgets[key] = spin
            facing = QComboBox()
            stand = next((action for action in (self.direction_model or {}).get("actions", [])
                          if int(action.get("action", -1)) == 0), None)
            availability = {int(row["direction"]): row for row in (stand or {}).get("directions", [])}
            for direction in range(8):
                row = availability.get(direction)
                state = (str(row.get("availability", "unknown")).title() if row else "Unknown")
                available, total = ((int(row.get("available_components", 0)), int(row.get("component_count", 0)))
                                    if row else (0, 0))
                facing.addItem(f"Direction {direction} · {state} · {available}/{total} parts", direction)
            saved_direction = number(position.get("direction", 0), 0)
            saved_index = facing.findData(saved_direction)
            if saved_index < 0:
                facing.addItem(f"Direction {saved_direction} · Unmapped", saved_direction)
                saved_index = facing.count() - 1
            facing.setCurrentIndex(saved_index)
            facing.currentIndexChanged.connect(self._saved_facing_changed)
            self.placement_form.addRow("Saved facing direction:", facing)
            facing.setToolTip("Changes the NPC's saved map facing when you click Save project changes.")
            self._placement_widgets["direction"] = facing
            self._saved_facing_changed()
            self.placement_group.show()
            self._update_facing_note()
        else:
            self.placement_group.hide()
            self.facing_note.setText("")
        self.inline_group.show()
        self._refresh_inline_dirty()

    @staticmethod
    def _clear_form(form: QFormLayout):
        while form.rowCount():
            form.removeRow(0)

    @staticmethod
    def _normalize_placement(placement: dict[str, Any] | None) -> dict[str, int] | None:
        if not isinstance(placement, dict):
            return None
        result = {}
        for key in ("zone_id", "x", "y", "direction"):
            try:
                result[key] = int(placement[key])
            except (KeyError, TypeError, ValueError):
                continue
        return result or None

    def _make_inline_field(self, key: str, value: Any, kind: str) -> QWidget:
        if key == "Race" and kind == "npc":
            widget = QComboBox()
            for race_id, label in self.RACE_OPTIONS:
                widget.addItem(label, race_id)
            try:
                current = widget.findData(int(value))
            except (TypeError, ValueError):
                current = -1
            if current < 0:
                widget.addItem(f"Unmapped value ({value})", value); current = widget.count() - 1
            widget.setCurrentIndex(current)
        elif key == "ShowInMinimap" or isinstance(value, bool):
            widget = QCheckBox("Enabled")
            widget.setChecked(str(value).casefold() not in {"0", "false", "no", ""})
        elif key == "ClanType":
            try:
                numeric_value = int(value or 0)
            except (TypeError, ValueError):
                widget = QLineEdit(str(value))
                widget.setToolTip("Expected a 16-bit numeric affiliation code; the source value is currently invalid.")
            else:
                widget = QSpinBox(); widget.setRange(0, 65535); widget.setValue(numeric_value)
                widget.setToolTip("Stored as a 16-bit NPC field. This source does not define a reliable NPC-specific label set.")
        elif isinstance(value, int) or (isinstance(value, str) and value.lstrip("+-").isdigit()):
            widget = QSpinBox(); widget.setRange(-2_147_483_648, 2_147_483_647); widget.setValue(int(value))
        elif isinstance(value, (list, dict)):
            widget = QPlainTextEdit(json.dumps(value, ensure_ascii=False, indent=2)); widget.setMinimumHeight(70)
        elif key in {"Description", "Actions", "Conditions"}:
            widget = QPlainTextEdit("" if value is None else str(value)); widget.setMinimumHeight(74)
        else:
            widget = QLineEdit("" if value is None else str(value))
        for signal_name in ("textChanged", "valueChanged", "currentIndexChanged", "toggled"):
            signal = getattr(widget, signal_name, None)
            if signal is not None:
                signal.connect(self._refresh_inline_dirty)
        if key in {"MainColor", "SubColor"} and isinstance(widget, QSpinBox):
            widget.valueChanged.connect(self._preview_colors_changed)
        return widget

    def _read_inline_widget(self, key: str, widget: QWidget, old: Any) -> Any:
        if isinstance(widget, QComboBox):
            value = widget.currentData()
            if isinstance(old, str) and value is not None:
                value = str(value)
        elif isinstance(widget, QCheckBox):
            value = int(widget.isChecked()) if isinstance(old, (int, str)) else widget.isChecked()
            if isinstance(old, str): value = str(value)
        elif isinstance(widget, QSpinBox):
            value = widget.value() if isinstance(old, int) else str(widget.value())
        elif isinstance(widget, QPlainTextEdit):
            value = widget.toPlainText()
            if isinstance(old, (dict, list)):
                try: value = json.loads(value)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{key} must remain valid JSON: {exc}") from exc
        elif isinstance(widget, QLineEdit):
            value = widget.text()
        else:
            value = old
        return value

    def inline_resource(self) -> dict[str, Any]:
        if self._inline_entity is None:
            raise ValueError("The selected resource is not project-owned and editable.")
        import copy
        result = copy.deepcopy(self._inline_entity)
        for key, widget in self._inline_widgets.items():
            result["data"][key] = self._read_inline_widget(key, widget, result["data"].get(key))
        if self._appearance_source_widget is not None:
            result["appearance_source_id"] = self._appearance_source_widget.currentData()
        if self._placement_widgets:
            placement = {key: widget.value() if isinstance(widget, QSpinBox) else widget.currentData()
                         for key, widget in self._placement_widgets.items()}
            result["placement"] = placement
            if "ZoneID" in result["data"]:
                old_zone = result["data"]["ZoneID"]
                result["data"]["ZoneID"] = placement["zone_id"] if isinstance(old_zone, int) else str(placement["zone_id"])
        return result

    def has_inline_changes(self) -> bool:
        if self._inline_original is None:
            return False
        try:
            current = self.inline_resource()
        except ValueError:
            return False
        original_meta = self._inline_original.get("_studio_resource", {})
        return (current.get("data") != self._inline_original.get("data") or
                current.get("appearance_source_id") != original_meta.get("appearance_source_id") or
                self._normalize_placement(current.get("placement")) != self._inline_original_placement)

    def _refresh_inline_dirty(self, *_args):
        if not hasattr(self, "inline_save_button"):
            return
        dirty = self.has_inline_changes()
        self.inline_save_button.setEnabled(dirty)
        self.inline_discard_button.setEnabled(dirty)
        self.inline_status.setText("Unsaved project changes" if dirty else "Changes are saved to this project's source.")

    def _preview_colors_changed(self, *_args):
        main = self._inline_widgets.get("MainColor")
        sub = self._inline_widgets.get("SubColor")
        if isinstance(main, QSpinBox) and isinstance(sub, QSpinBox):
            self.color_set_ids = (main.value(), sub.value())
            self._render_direction()

    def _saved_facing_changed(self, *_args):
        direction = self._placement_widgets.get("direction")
        if isinstance(direction, QComboBox) and direction.currentData() is not None:
            index = self.direction_select.findData(int(direction.currentData()))
            if index >= 0:
                self.direction_select.setCurrentIndex(index)
        self._update_facing_note()
        self._refresh_inline_dirty()

    def _update_facing_note(self):
        direction = self._placement_widgets.get("direction")
        if not isinstance(direction, QComboBox) or direction.currentData() is None:
            self.facing_note.setText(""); return
        text = direction.currentText()
        if "Missing" in text or "Partial" in text:
            self.facing_note.setText("This facing can be saved, but its stand animation is missing or incomplete. "
                                     "The mirrored control below is preview-only and does not create game animation data.")
        elif "Unknown" in text:
            self.facing_note.setText("Save applies this facing to the map. Animation availability is unknown because "
                                     "the matching installed resources are not configured.")
        else:
            self.facing_note.setText("This saved facing has a native stand animation. Save project changes to apply it on the map.")

    def _save_inline(self):
        try:
            self.inline_save_requested.emit(self.inline_resource())
        except ValueError as exc:
            self.inline_status.setText(str(exc))

    def discard_inline_edits(self):
        if self._inline_original is None:
            return
        import copy
        resource_id = str(self._inline_original.get("_studio_resource", {}).get("resource_id", ""))
        self.inline_discarded.emit(resource_id)
        self.set_inline_resource(copy.deepcopy(self._inline_original),
                                 placement=self._inline_original_placement)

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
    RACES = ((0, "Slayer-only (0)"), (1, "Vampire-only (1)"),
             (2, "Ousters-only (2)"), (3, "Monster (3)"),
             (4, "All player races (4 · UNKNOWN)"))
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


class MissionQuestEditorDialog(QDialog):
    """Editor for the native SQL-backed simple mission quest records.

    Presentation fields live in project metadata; only fields the server
    actually consumes are written to the native row.
    """
    RACES = ((0, "Slayer"), (1, "Vampire"), (2, "Ousters"))

    def __init__(self, title: str, entity: dict[str, Any], *, npc_choices,
                 monster_choices, item_choices, npc_id_choices=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 760)
        self.original = json.loads(json.dumps(entity, ensure_ascii=False, default=str))
        self.npc_choices = list(npc_choices)
        self.monster_choices = list(monster_choices)
        self.item_choices = list(item_choices)
        self.npc_id_choices = list(npc_id_choices or [])
        data = self.original.setdefault("data", {})
        presentation = self.original.setdefault("presentation", {})
        model = self.original.get("quest_model", {})
        objective = (model.get("objectives") or [{}])[0]
        root = QVBoxLayout(self)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        body = QWidget(); layout = QVBoxLayout(body)
        intro = QLabel("Native simple mission quest · edits are saved to this project. Supporting rewards remain linked records.")
        intro.setWordWrap(True); layout.addWidget(intro)
        form = QFormLayout()
        self.title_edit = QLineEdit(str(presentation.get("title") or self._suggest_title(data, objective)))
        self.description_edit = QPlainTextEdit(str(presentation.get("description") or data.get("Description", "")))
        self.description_edit.setMaximumHeight(90)
        self.quest_id = QSpinBox(); self.quest_id.setRange(0, 2_147_483_647)
        self.quest_id.setValue(int(data.get("QuestID", model.get("identity", {}).get("id", 0)) or 0))
        self.npc = self._search_combo(self.npc_choices)
        current_npc = str(data.get("NPC", model.get("starting_npc", {}).get("name", "")) or "")
        self._set_combo_text(self.npc, current_npc)
        form.addRow("Editor title", self.title_edit)
        form.addRow("Description for developers", self.description_edit)
        form.addRow("Native QuestID", self.quest_id)
        form.addRow("Quest giver", self.npc)
        layout.addLayout(form)

        objective_box = QGroupBox("Objective")
        objective_form = QFormLayout(objective_box)
        table = str(self.original.get("table", "MonsterKillQuestInfo"))
        self.target = None
        self.second_target = None
        self.game_type = None
        if table == "MonsterKillQuestInfo":
            self.target = self._search_combo(self.monster_choices)
            target_value = data.get("TargetSType", objective.get("target_sprite_type"))
            objective_form.addRow("Monster appearance target (SType)", self.target)
        elif table == "GatherItemQuestInfo":
            self.target = self._search_combo(self.item_choices)
            target_value = f"{data.get('TargetIClass', objective.get('item_class', ''))}:{data.get('TargetIType', objective.get('item_type', ''))}"
            objective_form.addRow("Item target (IClass:IType)", self.target)
        elif table == "MeetNPCQuestInfo":
            self.target = self._search_combo(self.npc_id_choices)
            self.second_target = self._search_combo([("0", "No second NPC")] + self.npc_id_choices)
            target_value = data.get("TargetNPCID", objective.get("target_npc_id", ""))
            self._set_combo_text(self.second_target, str(data.get("SecondNPCID", objective.get("second_npc_id", "0"))))
            objective_form.addRow("NPC to meet", self.target)
            objective_form.addRow("Optional second NPC", self.second_target)
        else:
            self.game_type = self._spin(data.get("GameType", objective.get("game_type", 0)), 0, 2_147_483_647)
            target_value = None
            objective_form.addRow("Native game type", self.game_type)
        if self.target is not None:
            self._set_combo_text(self.target, str(target_value or ""))
        if not presentation.get("title"):
            family = "Hunt" if table == "MonsterKillQuestInfo" else "Gather" if table == "GatherItemQuestInfo" else "Mission"
            target_label = self.target.currentText().strip() if self.target is not None else ""
            if target_label:
                self.title_edit.setText(f"{family}: {target_label[:72]}")
        self.goal = self._spin(data.get("Goal", objective.get("count", 1)), 1, 1_000_000)
        if "Goal" in data:
            objective_form.addRow("Required count", self.goal)
        if table == "MonsterKillQuestInfo":
            self.chief = QCheckBox("Chief monsters only")
            self.chief.setChecked(str(data.get("IsChief", objective.get("chief_only", 0))).casefold() not in {"0", "false", ""})
            objective_form.addRow("Target rule", self.chief)
        else:
            self.chief = None
        layout.addWidget(objective_box)

        condition_box = QGroupBox("Eligibility and completion")
        condition_form = QFormLayout(condition_box)
        self.race = QComboBox()
        for value, label in self.RACES: self.race.addItem(label, value)
        race_value = int(data.get("Race", model.get("eligibility", {}).get("Race", 0)) or 0)
        index = self.race.findData(race_value)
        if index >= 0: self.race.setCurrentIndex(index)
        self.min_grade = self._spin(data.get("MinGrade", 0), 0, 255)
        self.max_grade = self._spin(data.get("MaxGrade", 255), 0, 255)
        self.time_limit = self._spin(data.get("TimeLimitSec", model.get("completion", {}).get("time_limit_seconds", 0)), 0, 2_147_483_647)
        self.event = QCheckBox("Event quest")
        self.event.setChecked(str(data.get("EventQuest", 0)).casefold() not in {"0", "false", ""})
        self.quest_level = self._spin(data.get("QuestLevel", 0), 0, 255)
        condition_form.addRow("Eligible race", self.race)
        condition_form.addRow("Minimum grade", self.min_grade)
        condition_form.addRow("Maximum grade", self.max_grade)
        condition_form.addRow("Time limit (seconds)", self.time_limit)
        condition_form.addRow("Event", self.event)
        condition_form.addRow("Quest level", self.quest_level)
        layout.addWidget(condition_box)

        reward_box = QGroupBox("Reward relationship")
        reward_form = QFormLayout(reward_box)
        self.reward_class = self._spin(data.get("RewardClass", model.get("rewards", {}).get("reward_class", 0)), 0, 2_147_483_647)
        self.reward_item = self._search_combo(self.item_choices)
        related = self.original.get("related_records", {}).get("item_reward", {})
        self.reward_id = self._spin(related.get("RewardID", 0), 0, 2_147_483_647)
        item_key = f"{related.get('IClass', '')}:{related.get('IType', '')}" if related.get("IClass") is not None else ""
        self._set_combo_text(self.reward_item, item_key)
        self.reward_option = QLineEdit(str(related.get("OptionType", "")))
        self.reward_time = self._spin(related.get("TimeLimitSec", 0), 0, 2_147_483_647)
        reward_form.addRow("RewardClass", self.reward_class)
        reward_form.addRow("ItemRewardInfo RewardID", self.reward_id)
        reward_form.addRow("Related item (IClass:IType)", self.reward_item)
        reward_form.addRow("Item option", self.reward_option)
        reward_form.addRow("Item time limit (seconds)", self.reward_time)
        layout.addWidget(reward_box)
        limitation = QLabel("The native mission tables do not store prerequisites, a zone, or display description. The quest giver's placement determines its location; description/title above are project presentation metadata. RewardClass links to ItemRewardInfo.")
        limitation.setWordWrap(True); limitation.setStyleSheet("color:#c5b68a")
        layout.addWidget(limitation)
        scroll.setWidget(body); root.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); root.addWidget(buttons)

    @staticmethod
    def _spin(value, low, high):
        box = QSpinBox(); box.setRange(low, high)
        try: box.setValue(int(value or 0))
        except (ValueError, TypeError): pass
        return box

    @staticmethod
    def _search_combo(choices):
        combo = QComboBox(); combo.setEditable(True); combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if combo.completer() is not None:
            combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
            combo.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        for value, label in choices: combo.addItem(str(label), str(value))
        combo.setMinimumContentsLength(28)
        return combo

    @staticmethod
    def _set_combo_text(combo, value):
        index = combo.findData(str(value))
        if index >= 0: combo.setCurrentIndex(index)
        else:
            readable = decode_legacy_text(value)
            if readable != str(value):
                combo.addItem(readable, str(value))
                combo.setCurrentIndex(combo.count() - 1)
            else:
                combo.setCurrentIndex(-1)
                combo.setEditText(str(value))

    @staticmethod
    def _suggest_title(data, objective):
        qid = data.get("QuestID", "")
        return f"Mission {qid}" if qid else "New mission quest"

    def result_resource(self):
        result = json.loads(json.dumps(self.original, ensure_ascii=False, default=str))
        data = result.setdefault("data", {})
        def preserve_type(field, value):
            old = data.get(field)
            return int(value) if isinstance(old, int) or old is None else str(value)
        data["QuestID"] = preserve_type("QuestID", self.quest_id.value())
        data["NPC"] = self.npc.currentData() if self.npc.currentData() is not None else self.npc.currentText()
        data["Race"] = preserve_type("Race", self.race.currentData())
        data["MinGrade"] = preserve_type("MinGrade", self.min_grade.value())
        data["MaxGrade"] = preserve_type("MaxGrade", self.max_grade.value())
        if "Goal" in data:
            data["Goal"] = preserve_type("Goal", self.goal.value())
        data["TimeLimitSec"] = preserve_type("TimeLimitSec", self.time_limit.value())
        data["RewardClass"] = preserve_type("RewardClass", self.reward_class.value())
        data["EventQuest"] = preserve_type("EventQuest", int(self.event.isChecked()))
        data["QuestLevel"] = preserve_type("QuestLevel", self.quest_level.value())
        table = result.get("table")
        target = (str(self.target.currentData() if self.target.currentData() is not None else self.target.currentText()).strip()
                  if self.target is not None else "")
        if table == "MonsterKillQuestInfo":
            data["TargetSType"] = preserve_type("TargetSType", int(target.split(" · ", 1)[0]) if target.split(" · ", 1)[0].isdigit() else 0)
            data["IsChief"] = preserve_type("IsChief", int(self.chief.isChecked()))
        elif table == "GatherItemQuestInfo":
            parts = target.split(":", 1)
            data["TargetIClass"] = preserve_type("TargetIClass", int(parts[0]) if parts and parts[0].isdigit() else 0)
            data["TargetIType"] = preserve_type("TargetIType", int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0)
        elif table == "MeetNPCQuestInfo":
            data["TargetNPCID"] = preserve_type("TargetNPCID", int(target) if target.isdigit() else 0)
            second_target = str(self.second_target.currentData() if self.second_target.currentData() is not None
                                else self.second_target.currentText()).strip()
            data["SecondNPCID"] = preserve_type("SecondNPCID", int(second_target) if second_target.isdigit() else 0)
        elif table == "MiniGameQuestInfo":
            data["GameType"] = preserve_type("GameType", self.game_type.value())
        result["presentation"] = {**result.get("presentation", {}), "title": self.title_edit.text().strip(),
                                  "description": self.description_edit.toPlainText()}
        model = result.setdefault("quest_model", {})
        model.update({"format": "database_mission_quest",
            "identity": {"id": data["QuestID"], "source_table": table},
            "name": result["presentation"]["title"], "description": result["presentation"]["description"],
            "eligibility": {"Race": data["Race"], "MinGrade": data["MinGrade"], "MaxGrade": data["MaxGrade"]},
            "starting_npc": {"name": data["NPC"], "status": "project_authored"},
            "completion": {"time_limit_seconds": data["TimeLimitSec"]},
            "rewards": {"reward_class": data["RewardClass"]},
            "event": {"is_event_quest": data["EventQuest"], "quest_level": data["QuestLevel"]}})
        if table == "MonsterKillQuestInfo":
            model["objectives"] = [{"type": "kill_monster", "target_sprite_type": data["TargetSType"],
                                    "chief_only": data["IsChief"], "count": data["Goal"]}]
        elif table == "GatherItemQuestInfo":
            model["objectives"] = [{"type": "gather_item", "item_class": data["TargetIClass"],
                                    "item_type": data["TargetIType"], "count": data["Goal"]}]
        elif table == "MeetNPCQuestInfo":
            model["objectives"] = [{"type": "meet_npc", "target_npc_id": data["TargetNPCID"],
                                    "second_npc_id": data["SecondNPCID"]}]
        elif table == "MiniGameQuestInfo":
            model["objectives"] = [{"type": "mini_game", "game_type": data["GameType"]}]
        model.setdefault("prerequisites", [])
        reward_key = str(self.reward_item.currentData() if self.reward_item.currentData() is not None
                         else self.reward_item.currentText()).strip()
        if reward_key:
            parts = reward_key.split(":", 1)
            try:
                result.setdefault("related_records", {})["item_reward"] = {
                    "RewardID": self.reward_id.value(), "RewardClass": self.reward_class.value(), "NPC": data["NPC"],
                    "IClass": int(parts[0]), "IType": int(parts[1]) if len(parts) > 1 else 0,
                    "OptionType": self.reward_option.text(), "TimeLimitSec": self.reward_time.value()}
            except ValueError as exc:
                raise ValueError("Reward item must be selected as an IClass:IType resource") from exc
        return result


class DynamicDialogueEditorDialog(QDialog):
    """Author the game's Script prompt/choice array and trigger branches."""
    ACTIONS = ("No follow-up", "Ask", "AskDynamic", "Sell", "Buy", "SelectQuest", "QuestReward")

    @staticmethod
    def action_label(action, target=""):
        return {"Sell": "Shop · player buys from NPC", "Buy": "Shop · player sells to NPC",
                "Ask": f"Open client script {target}", "AskDynamic": f"Open dynamic script {target}",
                "SelectQuest": "Show eligible quests", "QuestReward": "Claim completed reward",
                "No follow-up": "No follow-up configured"}.get(action, action)

    def __init__(self, title: str, entity: dict[str, Any], *, npc_choices,
                 quest_choices, script_choices=None, english_candidates=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title); self.resize(900, 800)
        self.original = json.loads(json.dumps(entity, ensure_ascii=False, default=str))
        self.quest_choices = list(quest_choices)
        self.script_choices = list(script_choices or [])
        data = self.original.setdefault("data", {})
        model = self.original.get("dialogue_model", {})
        studio_dialogue = self.original.get("studio_dialogue", {})
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.script_id = QSpinBox(); self.script_id.setRange(0, 2_147_483_647)
        self.script_id.setValue(int(data.get("ScriptID", model.get("script_id", 0)) or 0))
        self.owner = MissionQuestEditorDialog._search_combo(npc_choices)
        owner_value = str(data.get("OwnerID", model.get("owner", "")) or "")
        MissionQuestEditorDialog._set_combo_text(self.owner, owner_value)
        self.title_edit = QLineEdit(str(self.original.get("presentation", {}).get("title", "")))
        form.addRow("Native ScriptID", self.script_id); form.addRow("NPC owner", self.owner)
        form.addRow("Editor title", self.title_edit); root.addLayout(form)
        self.associated_quests = QLabel()
        self.associated_quests.setWordWrap(True); self.associated_quests.setMaximumHeight(90)
        root.addWidget(self.associated_quests)
        self.owner.currentTextChanged.connect(self._update_associated_quests)
        rows = [row for row in english_candidates or [] if isinstance(row, dict)]
        def display(raw, key, index):
            original = decode_legacy_text(raw)
            for row in rows:
                if (str(row.get(key)) == str(index) and row.get("english")
                        and matches_translation(original, row.get("source"))):
                    return str(row["english"])
            return original

        raw_prompt = str(data.get("Subject", ""))
        self.display_prompt = "**".join(display(part, "dialogue_index", i)
                                         for i, part in enumerate(raw_prompt.split("**")))
        self.prompt = QPlainTextEdit(self.display_prompt)
        self.prompt.setToolTip("Original text: " + decode_legacy_text(raw_prompt))
        self.prompt.setPlaceholderText("NPC prompt; use normal paragraphs and line breaks")
        self.prompt.setMaximumHeight(110)
        prompt_label = "NPC greeting"
        if self.display_prompt != decode_legacy_text(raw_prompt):
            prompt_label += " · English"
        elif raw_prompt and not self.display_prompt.isascii():
            prompt_label += " · original text (no matching English greeting)"
        root.addWidget(QLabel(prompt_label)); root.addWidget(self.prompt)
        root.addWidget(QLabel("Player choices and their AnsweredBy trigger destinations (maximum 15)"))
        self.choices = QTableWidget(0, 4)
        self.choices.setHorizontalHeaderLabels(["Answer ID", "Player choice", "Native action", "Target"])
        self.choices.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.choices.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.choices.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.choices.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.choices, 1)
        buttons_row = QHBoxLayout()
        self.add_choice = QPushButton("Add choice"); self.remove_choice = QPushButton("Remove choice")
        buttons_row.addWidget(self.add_choice); buttons_row.addWidget(self.remove_choice); buttons_row.addStretch(1)
        root.addLayout(buttons_row)
        self.branch_tree = QTreeWidget(); self.branch_tree.setHeaderLabels(["Conversation branches"])
        self.branch_tree.setMaximumHeight(150); root.addWidget(self.branch_tree)
        preview_box = QGroupBox("In-game style preview · original authored language")
        preview_layout = QVBoxLayout(preview_box)
        self.preview_prompt = QLabel(); self.preview_prompt.setWordWrap(True)
        self.preview_choices = QLabel(); self.preview_choices.setWordWrap(True)
        self.preview_format = QLabel(); self.preview_format.setWordWrap(True)
        preview_layout.addWidget(self.preview_prompt); preview_layout.addWidget(self.preview_choices)
        preview_layout.addWidget(self.preview_format); root.addWidget(preview_box)
        self.trigger_details = QLabel()
        self.trigger_details.setWordWrap(True)
        self.trigger_details.setTextFormat(Qt.TextFormat.PlainText)
        root.insertWidget(root.indexOf(self.choices) + 1, self.trigger_details)
        self.choices.currentCellChanged.connect(self._show_trigger_details)
        self.translation = QLabel()
        lines = []
        for value in english_candidates or []:
            if isinstance(value, dict):
                key = "choice_index" if "choice_index" in value else "dialogue_index"
                role = "Reply" if key == "choice_index" else "Prompt"
                lines.append(f"{role} {int(value.get(key, 0)) + 1} · {value['english']}")
            else:
                lines.append(str(value))
        self.translation.setText("English references for this script\n" + "\n".join(lines))
        self.translation.setVisible(bool(lines))
        self.translation.setWordWrap(True)
        root.insertWidget(root.indexOf(self.prompt), self.translation)
        self.add_choice.clicked.connect(lambda: self._add_row())
        self.remove_choice.clicked.connect(self._remove_row)
        self.choices.itemChanged.connect(self._update_preview)
        self.choices.cellChanged.connect(self._update_preview)
        self.prompt.textChanged.connect(self._update_preview)
        raw_content = str(data.get("Content", ""))
        choices = [item.strip() for item in raw_content.split("**") if item.strip()]
        if not choices: choices = model.get("content_segments", [])
        branches = studio_dialogue.get("branches", [])
        for index, choice in enumerate(choices):
            branch = branches[index] if index < len(branches) else {}
            action = str(branch.get("action", "No follow-up"))
            if action == "EndConversation": action = "No follow-up"
            shown = display(str(choice), "choice_index", index)
            self._add_row(shown, action, str(branch.get("target", "")))
            cell = self.choices.item(index, 1)
            cell.setData(Qt.ItemDataRole.UserRole, (shown, str(choice)))
            cell.setToolTip("Original text: " + decode_legacy_text(choice))
            evidence = branch.get("source_triggers", [])
            if evidence:
                cell.setData(Qt.ItemDataRole.UserRole + 1, evidence)
                self.choices.cellWidget(index, 2).setToolTip("\n".join(
                    f"{entry['trigger']}\n{entry['conditions']}\n{entry['actions']}" for entry in evidence))
        self._update_associated_quests()
        self._update_preview()
        footer = QLabel("Native mechanics: Script.Subject is the prompt; Script.Content is up to 15 `**`-separated choices. Trigger rows use AnsweredBy + ScriptID + AnswerID. SelectQuest opens eligible quests configured for this NPC; QuestReward uses this NPC's completed reward manager; neither accepts a quest ID. Ask opens a client script. AskDynamic opens a server-authored script. The client-generated quest introduction has no per-script text field.")
        footer.setWordWrap(True); root.addWidget(footer)
        dialog_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        dialog_buttons.accepted.connect(self.accept); dialog_buttons.rejected.connect(self.reject); root.addWidget(dialog_buttons)

    def _update_associated_quests(self, *_args):
        owner = self.owner.currentData() if self.owner.currentData() is not None else self.owner.currentText()
        owner = str(owner or "").strip()
        if not owner:
            self.associated_quests.setText("Choose an NPC to inspect its linked mission definitions.")
            return
        from content_tools.text_encoding import decode_legacy_text
        readable_owner = decode_legacy_text(owner).casefold()
        matches = [(identity, label) for identity, label in self.quest_choices
                   if readable_owner and readable_owner in str(label).casefold()]
        if matches:
            rendered = "\n".join(f"Quest {identity}: {label}" for identity, label in matches[:4])
            if len(matches) > 4: rendered += f"\n…and {len(matches) - 4} more"
            self.associated_quests.setText("NPC-linked mission resources (server eligibility also filters by race/grade):\n" + rendered)
        else:
            self.associated_quests.setText("No exact NPC-to-mission link is available in the current catalog. SelectQuest uses this NPC's native eligible quest set.")

    def _add_row(self, text="", action="EndConversation", target=""):
        if self.choices.rowCount() >= 15: return
        self.choices.blockSignals(True)
        row = self.choices.rowCount(); self.choices.insertRow(row)
        number = QTableWidgetItem(str(row + 1)); number.setFlags(number.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.choices.setItem(row, 0, number); self.choices.setItem(row, 1, QTableWidgetItem(text))
        action_box = QComboBox(); action_box.addItems(self.ACTIONS)
        if action in {"Inspect native triggers", "No mapped trigger"}:
            action_box.addItem(action)
        index = action_box.findText(action)
        if index >= 0: action_box.setCurrentIndex(index)
        target_box = QComboBox(); target_box.setEditable(False)
        action_box.currentIndexChanged.connect(lambda _index, box=action_box: self._branch_action_changed(next((i for i in range(self.choices.rowCount()) if self.choices.cellWidget(i, 2) is box), -1)))
        target_box.currentTextChanged.connect(self._update_preview)
        self.choices.setCellWidget(row, 2, action_box); self.choices.setCellWidget(row, 3, target_box)
        self._set_branch_target(row, target)
        self.choices.blockSignals(False)
        self._update_preview()

    def _show_trigger_details(self, row, *_):
        cell = self.choices.item(row, 1)
        evidence = cell.data(Qt.ItemDataRole.UserRole + 1) if cell else []
        lines = []
        for match in evidence or []:
            lines.append(f"{match['trigger']} · {match['conditions']} → {match['actions']}")
        self.trigger_details.setText("\n".join(lines))

    def _branch_action_changed(self, row):
        if row < 0 or row >= self.choices.rowCount(): return
        self._set_branch_target(row, "")
        self._update_preview()

    def _set_branch_target(self, row, old_target=""):
        combo = self.choices.cellWidget(row, 3)
        action = self.choices.cellWidget(row, 2).currentText()
        combo.blockSignals(True); combo.clear()
        if action in {"Ask", "AskDynamic"}:
            combo.setEditable(True)
            combo.addItem("Select a script…", "")
            for value, label in self.script_choices: combo.addItem(str(label), str(value))
            if old_target:
                index = combo.findData(str(old_target))
                if index >= 0: combo.setCurrentIndex(index)
                else: combo.setEditText(old_target)
            else: combo.setCurrentIndex(0)
        else:
            combo.setEditable(False)
            if action == "SelectQuest":
                combo.addItem("Eligible quests for this NPC", "npc_eligible_quests")
            elif action == "QuestReward":
                combo.addItem("Completed rewards for this NPC", "npc_reward_manager")
            else:
                combo.addItem(self.action_label(action), "")
            if old_target:
                index = combo.findData(str(old_target))
                if index >= 0: combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _remove_row(self):
        row = self.choices.currentRow()
        if row >= 0: self.choices.removeRow(row)
        for index in range(self.choices.rowCount()): self.choices.item(index, 0).setText(str(index + 1))
        self._update_preview()

    def _update_preview(self, *_args):
        prompt = self.prompt.toPlainText()
        responses = [self.choices.item(row, 1).text() if self.choices.item(row, 1) else ""
                     for row in range(self.choices.rowCount())]
        self.preview_prompt.setText(prompt or "(empty NPC prompt)")
        self.preview_choices.setText("\n".join(f"◉ {value}" for value in responses) or "(no response choices)")
        self.branch_tree.clear()
        parent = QTreeWidgetItem(self.branch_tree, [prompt.splitlines()[0] if prompt.strip() else "NPC prompt"])
        for row, response in enumerate(responses):
            action_widget = self.choices.cellWidget(row, 2)
            target_widget = self.choices.cellWidget(row, 3)
            if action_widget is None or target_widget is None:
                continue
            action = action_widget.currentText()
            target = target_widget.currentText()
            QTreeWidgetItem(parent, [f"{row + 1}. {response} → {action}" + (f" ({target})" if target else "")])
        try:
            compiled_prompt = compile_legacy_dialogue(prompt)
            compiled_choices = compile_legacy_dialogue("**".join(responses))
            self.preview_format.setText(f"Compiler preview: prompt {len(compiled_prompt.encode('latin-1', errors='replace'))} bytes; choices {len(compiled_choices.encode('latin-1', errors='replace'))} bytes. Newlines compile to legacy 137-byte row alignment; SQL source remains human-readable until shared compilation.")
        except (ValueError, UnicodeError) as exc:
            self.preview_format.setText(f"Dialogue formatting validation: {exc}")

    def result_resource(self):
        result = json.loads(json.dumps(self.original, ensure_ascii=False, default=str))
        data = result.setdefault("data", {})
        original = data.get("ScriptID")
        data["ScriptID"] = self.script_id.value() if isinstance(original, int) or original is None else str(self.script_id.value())
        data["OwnerID"] = self.owner.currentData() if self.owner.currentData() is not None else self.owner.currentText()
        choices, branches = [], []
        for row in range(self.choices.rowCount()):
            text_item = self.choices.item(row, 1)
            text = text_item.text().strip() if text_item else ""
            if not text: continue
            baseline = text_item.data(Qt.ItemDataRole.UserRole)
            choices.append(baseline[1] if baseline and text == baseline[0].strip() else text)
            target_box = self.choices.cellWidget(row, 3)
            target = target_box.currentData() if target_box.currentData() is not None else target_box.currentText().strip()
            answer_id = len(choices)
            action = self.choices.cellWidget(row, 2).currentText()
            if action in {"Ask", "AskDynamic"}:
                target_text = str(target).strip()
                if not target_text.isdigit():
                    raise ValueError(f"Answer {answer_id} uses {action} and must select a valid ScriptID")
                target = int(target_text)
            branch = {"answer_id": answer_id, "action": action, "target": target,
                      "native_condition": {"ConditionType": "AnsweredBy", "ScriptID": self.script_id.value(),
                                           "AnswerID": answer_id}}
            if action in {"Ask", "AskDynamic"}:
                branch["native_action"] = {"ActionType": action, "ScriptID": target}
            elif action in {"SelectQuest", "QuestReward", "Buy", "Sell"}:
                branch["native_action"] = {"ActionType": action}
            else:
                branch["native_action"] = None
            evidence = text_item.data(Qt.ItemDataRole.UserRole + 1)
            if evidence:
                branch["source_triggers"] = evidence
            branches.append(branch)
        if len(choices) > 15: raise ValueError("The native client/server Script limit is 15 response choices")
        if self.prompt.toPlainText() != self.display_prompt or "Subject" not in data:
            data["Subject"] = self.prompt.toPlainText()
        original_choices = [part.strip() for part in str(data.get("Content", "")).split("**") if part.strip()]
        if choices != original_choices or "Content" not in data:
            data["Content"] = "**".join(choices)
        result["presentation"] = {**result.get("presentation", {}), "title": self.title_edit.text().strip()}
        result["studio_dialogue"] = {"branches": branches,
             "mechanics": "project trigger authoring metadata; compile to Trigger.ConditionType=AnsweredBy and Actions"}
        result["dialogue_model"] = {**result.get("dialogue_model", {}),
            "script_id": data["ScriptID"], "owner": data["OwnerID"],
            "subject_segments": [data["Subject"]] if data["Subject"].strip() else [],
            "content_segments": choices, "separator": "**", "source_status": "project_authored"}
        # The shared SQL compiler applies 137-byte alignment; retain normal
        # multiline authoring here and prove the value can be compiled.
        compile_legacy_dialogue(data["Subject"])
        compile_legacy_dialogue(data["Content"])
        return result
