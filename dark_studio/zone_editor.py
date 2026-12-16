"""Qt controls for zone identity and local tile addresses."""
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QLabel, QLineEdit, QPushButton, QSpinBox)
from content_tools.project_update import document
from content_tools.zone_authoring import foundation_zones, owners


def number(value, minimum=0, maximum=255):
    field = QSpinBox()
    field.setRange(minimum, maximum)
    field.setValue(value)
    return field


def clear_point(doc):
    x, y = doc["width"] // 2, doc["height"] // 2
    tile = min((t for t in doc["tiles"] if not t["properties"] and t["sprite_id"] != 65535),
               key=lambda t: abs(t["x"] - x) + abs(t["y"] - y), default={"x": x, "y": y})
    return {k: tile[k] for k in ("x", "y")}


class ZoneEditor(QDialog):
    def __init__(self, view, doc, name, *, creating=False, point=None, parent=None, projects=None, current=None):
        super().__init__(parent)
        self.setWindowTitle("New zone" if creating else "Zone settings")
        self.resize(460, 400)
        self.doc, self.creating = doc, creating
        self.used = owners(*foundation_zones(view))
        self.drafts = {}
        if projects:
            for path in projects.glob("*/studio-project.json"):
                if path.parent.resolve() != current:
                    manifest = document(path)
                    for claim in manifest.get("identity_claims", []):
                        if claim["namespace"] == "zone":
                            self.drafts[int(claim["id"])] = manifest["name"]
        form = QFormLayout(self)
        self.name = QLineEdit(name)
        self.name.setMaxLength(30)
        form.addRow("Map name", self.name)
        self.zid = number(doc["header"]["zone_id"], 1, 65535)
        form.addRow("Zone ID", self.zid)
        suggest = QPushButton("Find unused ID")
        suggest.clicked.connect(self.suggest)
        form.addRow("", suggest)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        form.addRow(self.warning)
        self.blank = QCheckBox("Blank terrain from this template")
        self.width = number(doc["width"], 64, 256)
        self.height = number(doc["height"], 64, 256)
        if creating:
            form.addRow(self.blank)
            form.addRow("Width in tiles", self.width)
            form.addRow("Height in tiles", self.height)
            note = QLabel("Copies terrain and objects unless blank is selected. Inherits template rules and minimap. "
                          "NPCs, spawns and outgoing portals are not copied.")
            note.setWordWrap(True)
            form.addRow(note)
        point = point or clear_point(doc)
        self.x, self.y = number(point["x"]), number(point["y"])
        form.addRow("Local test X", self.x)
        form.addRow("Local test Y", self.y)
        self.warp = QPushButton()
        self.warp.clicked.connect(lambda: QApplication.clipboard().setText(self.command()))
        form.addRow(self.warp)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        for field in (self.zid, self.x, self.y, self.width, self.height):
            field.valueChanged.connect(self.refresh)
        self.blank.toggled.connect(self.refresh)
        if creating:
            self.suggest()
        self.refresh()

    def suggest(self):
        self.zid.setValue(next(i for i in range(8000, 65536) if i not in self.used and i not in self.drafts))

    def command(self):
        return f"*warp {self.zid.value()} {self.x.value()} {self.y.value()}"

    def refresh(self):
        owner = self.used.get(self.zid.value())
        self.warning.setText(f"ID in use by {owner}. Saving marks a replacement. Existing links to this ID will "
                             "lead here. Check incoming portals and NPC positions." if owner else "Unused in this foundation")
        self.warning.setStyleSheet("color: #ff7777; font-weight: bold" if owner else "color: #7bd6a7")
        if not owner and self.zid.value() in self.drafts:
            self.warning.setText(f"Also claimed by project {self.drafts[self.zid.value()]}. "
                                 "That project is outside this foundation.")
            self.warning.setStyleSheet("color: #ff7777")
        blank = self.blank.isChecked()
        self.width.setEnabled(blank)
        self.height.setEnabled(blank)
        w, h = (self.width.value(), self.height.value()) if blank else (self.doc["width"], self.doc["height"])
        self.x.setMaximum(w-1)
        self.y.setMaximum(h-1)
        x, y = self.x.value(), self.y.value()
        blocked = (x in (0, w-1) or y in (0, h-1)) if blank else self.doc["tiles"][y*w+x]["properties"] & 135
        self.warp.setText("Copy  " + self.command())
        self.hint.setText(("Check collision or portal on this tile. " if blocked else "") +
                          "Test point only. This does not change player spawn or resurrection.")
        self.hint.setStyleSheet("color: #ffbc68" if blocked else "")

    def settings(self):
        result = dict(zone_id=self.zid.value(), name=self.name.text().strip(), x=self.x.value(), y=self.y.value())
        if self.creating:
            result.update(blank=self.blank.isChecked(), width=self.width.value(), height=self.height.value())
        return result


def portal_target(parent, zones, cell):
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"Portal at ({cell['x']}, {cell['y']})")
    form = QFormLayout(dialog)
    current = cell.get("portal", {}).get("targets", [{}])[0]
    zone = QComboBox()
    if current and current["zone_id"] not in zones:
        zones[current["zone_id"]] = "Unresolved destination"
    for key, name in sorted(zones.items()):
        zone.addItem(f"{key} · {name}", key)
    zone.setCurrentIndex(max(0, zone.findData(current.get("zone_id"))))
    x, y = number(current.get("x", 0)), number(current.get("y", 0))
    form.addRow("Destination", zone)
    form.addRow("Arrival X", x)
    form.addRow("Arrival Y", y)
    form.addRow(QLabel("One way only. Check the arrival tile on the destination map."))
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if current:
        buttons.addButton("Remove portal", QDialogButtonBox.DestructiveRole).clicked.connect(lambda: dialog.done(2))
    form.addRow(buttons)
    result = dialog.exec()
    if result == 2:
        return None
    if result:
        return dict(zone_id=zone.currentData(), x=x.value(), y=y.value())
    return False
