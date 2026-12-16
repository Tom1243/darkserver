"""Choose independent baseline folders, a compiled foundation and optional project."""
import json
from pathlib import Path
from argparse import Namespace
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox,
                               QProgressDialog, QPushButton, QWidget)
from concurrent.futures import ThreadPoolExecutor
from content_tools.studio_workspace import (compiled_choices, effective_roots, import_projects,
                                           new_map_project, snapshot, validate_locations)


def locations(saved, suggested):
    dialog = QDialog()
    dialog.setWindowTitle("Dark Eden Studio folders")
    form = QFormLayout(dialog)
    fields = []
    for label, value in zip(("Vanilla server", "Vanilla client", "Studio workspace"), saved or suggested):
        row = QWidget()
        layout = QHBoxLayout(row)
        field = QLineEdit(str(value or ""))
        fields.append(field)
        button = QPushButton("Browse…")
        def browse(_checked=False, field=field, label=label):
            path = QFileDialog.getExistingDirectory(dialog, label, field.text())
            if path:
                field.setText(path)
        button.clicked.connect(browse)
        layout.addWidget(field)
        layout.addWidget(button)
        form.addRow(label, row)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    form.addRow(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    while dialog.exec():
        try:
            if any(not field.text().strip() for field in fields):
                raise ValueError("Select all three folders.")
            return validate_locations(*(field.text() for field in fields))
        except ValueError as exc:
            QMessageBox.warning(dialog, "Folder selection", str(exc))


def working(title, function, *args):
    from PySide6.QtCore import QEventLoop, QTimer
    bar = QProgressDialog(title, "", 0, 0)
    bar.setCancelButton(None)
    bar.setWindowModality(Qt.WindowModality.ApplicationModal)
    bar.show()
    loop = QEventLoop()
    timer = QTimer()
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(function, *args)
        timer.timeout.connect(lambda: loop.quit() if job.done() else None)
        timer.start(100)
        loop.exec()
        timer.stop()
        bar.close()
        return job.result()


def configure(settings_file, templates, args, resume=None):
    settings = json.loads(settings_file.read_text()) if settings_file.exists() else {}
    paths = getattr(args, "selected_locations", None) or settings.get("studio_locations")
    args.selected_locations = None
    if not paths or getattr(args, "configure", False):
        paths = locations(paths, [args.server_root, args.client_root, args.workspace or Path.home() / "DarkEdenStudioWorkspace"])
        if not paths:
            return
    server, client, workspace = validate_locations(*paths)
    if workspace.is_relative_to(templates.parents[1]) or any(p.is_relative_to(templates.parents[1]) for p in (server, client)):
        raise ValueError("Keep all three folders outside the Studio checkout so Studio updates are independent.")
    settings["studio_locations"] = [str(p) for p in paths]
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(json.dumps(settings, indent=2))
    foundation, files = working("Checking vanilla resource fingerprints…", snapshot, server, client, workspace)
    projects = import_projects(templates, workspace)
    store = workspace / "updates" / foundation
    choices = {**compiled_choices(store), "vanilla": "Vanilla only"}
    if resume:
        key, active = resume
    else:
        labels = list(choices.values())
        label, ok = QInputDialog.getItem(None, "Load content configuration", "Compiled foundation", labels, 0, False)
        if not ok:
            return
        key = next(k for k, v in choices.items() if v == label)
        active = None
    view = working("Opening compiled resources…", effective_roots, workspace, foundation, files, key)
    if not resume:
        compatible = {}
        for path in projects.glob("*/studio-project.json"):
            manifest = json.loads(path.read_text())
            binding = path.parent / "studio-foundation.json"
            if binding.exists() and json.loads(binding.read_text())["vanilla"] != foundation:
                continue
            if "update_recipe" in manifest:
                base = json.loads((path.parent / manifest["update_recipe"]).read_text())["base"]
                if base == key or (key == "vanilla" and base == "selfbuilt-v220-pre-mang"):
                    compatible[manifest["project_id"]] = manifest["name"] + " · " + manifest["project_id"]
        new = "Create project from a map…"
        fresh = "Create new zone from template…"
        browse = "Browse compiled configuration"
        label, ok = QInputDialog.getItem(None, "Studio workspace", "Open workspace", [browse, *compatible.values(), new, fresh], 0, False)
        if not ok:
            return
        active = next((k for k, v in compatible.items() if v == label), None)
        if label in (new, fresh):
            name, ok = QInputDialog.getText(None, "New map project", "Project name")
            if not ok:
                return
            while True:
                path, _ = QFileDialog.getOpenFileName(None, "Select foundation map", str(view / "Client/Data/Map"), "Map (*.map *.MAP)")
                if not path:
                    return
                try:
                    zone = None
                    if label == fresh:
                        from zone_editor import ZoneEditor
                        from content_tools.maps import load_map_resource
                        editor = ZoneEditor(view, load_map_resource(Path(path)), name, creating=True, projects=projects)
                        if not editor.exec():
                            return
                        zone = editor.settings()
                    active = new_map_project(projects, name, view, key, store, Path(path), zone=zone)
                    break
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(None, "Cannot create map project", str(exc))
                    name, ok = QInputDialog.getText(None, "Try another template", "Project name", text=name)
                    if not ok:
                        return
    if active:
        project, = [p.parent for p in projects.glob("*/studio-project.json")
                    if json.loads(p.read_text())["project_id"] == active]
        binding = project / "studio-foundation.json"
        expected = {"vanilla": foundation, "checkpoint": key}
        if not binding.exists():
            with binding.open("x") as out:
                json.dump(expected, out)
        elif json.loads(binding.read_text()) != expected:
            raise ValueError("The project is bound to another foundation.")
    return Namespace(managed=True, store=store, foundation=foundation, key=key, files=files,
                     workspace=workspace, view=view, active=active, projects_root=projects,
                     catalog=None, server_root=view / "Server", client_root=view / "Client", client_source_root=None)
