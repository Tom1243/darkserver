"""Workspace-owned snapshots for the desktop editor and the content compiler."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from .baseline import digest
from .project_update import document, within
from .update_store import checked_blob, identity, update_chain

VANILLA = "vanilla"


def validate_locations(server, client, workspace):
    roots = [Path(p).expanduser().resolve() for p in (server, client, workspace)]
    for i, root in enumerate(roots):
        for other in roots[:i]:
            if root == other or root in other.parents or other in root.parents:
                raise ValueError("Choose three independent folders without nesting them.")
    if not (roots[0] / "initdb/DARKEDEN.sql").is_file() or not (roots[0] / "data").is_dir():
        raise ValueError("The vanilla server folder must contain data and initdb/DARKEDEN.sql.")
    if not (roots[1] / "Data").is_dir():
        raise ValueError("The vanilla client folder must contain Data.")
    return roots


def snapshot(server, client, workspace):
    """Import resource bytes once. Never hard-link a user's originals."""
    server, client, workspace = validate_locations(server, client, workspace)
    cache = workspace / "foundation"
    cache.mkdir(parents=True, exist_ok=True)
    index = cache / "inventory.json"
    old = document(index) if index.exists() else {}
    inventory, files = {}, {}
    for root, side, rel in ((server, "Server", "initdb/DARKEDEN.sql"), (server, "Server", "data"),
                            (client, "Client", "Data")):
        start = root / rel
        for path in ([start] if start.is_file() else sorted(start.rglob("*"))):
            if not path.is_file():
                continue
            name = side + "/" + path.relative_to(root).as_posix()
            source = within(root, path.relative_to(root))
            st = source.stat()
            stamp = [str(source), st.st_size, st.st_mtime_ns, st.st_ctime_ns]
            previous = old.get(name, {})
            pool = cache / "objects"
            pool.mkdir(exist_ok=True)
            fingerprint = previous.get("sha256", "")
            if previous.get("stamp") != stamp or not (pool / fingerprint).is_file():
                fingerprint = digest(source)
                target = pool / fingerprint
                if not target.is_file():
                    with tempfile.NamedTemporaryFile(dir=pool, delete=False) as tmp, source.open("rb") as reader:
                        shutil.copyfileobj(reader, tmp)
                    if digest(Path(tmp.name)) != fingerprint:
                        Path(tmp.name).unlink()
                        raise ValueError(f"File changed during preparation: {source}")
                    os.replace(tmp.name, target)
            files[name] = fingerprint
            inventory[name] = {"stamp": stamp, "sha256": fingerprint}
    with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as tmp:
        json.dump(inventory, tmp)
    os.replace(tmp.name, index)
    return identity(files), files


def effective_roots(workspace, foundation, files, key):
    store = workspace / "updates" / foundation
    chain = update_chain(store, key)
    paths = {k: workspace / "foundation/objects" / v for k, v in files.items()}
    for _, checkpoint in chain:
        for name, fingerprint in checkpoint["update"]["files"].items():
            if not name.startswith("Server/sql/"):
                paths[name] = checked_blob(store, fingerprint)
        if checkpoint.get("effective_seed"):
            paths["Server/initdb/DARKEDEN.sql"] = checked_blob(store, checkpoint["effective_seed"])
    target = workspace / "views" / foundation / key
    if not target.is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "view"
            (stage / "Server/data").mkdir(parents=True)
            (stage / "Client/Data").mkdir(parents=True)
            for name, blob in paths.items():
                path = within(stage, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(blob, path)
                except OSError:
                    shutil.copyfile(blob, path)
            try:
                stage.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    return target


def compiled_choices(store):
    choices = {}
    for path in (store / "checkpoints").glob("*.json"):
        try:
            chain = update_chain(store, path.stem)
        except FileNotFoundError:
            continue
        label = " → ".join(cp["update"]["project"] for _, cp in chain)
        choices[path.stem] = (len(chain), path.stat().st_mtime_ns, label)
    return {key: f"{label} ({key[:10]})" for key, (_, _, label) in
            sorted(choices.items(), key=lambda item: item[1], reverse=True)}


def import_projects(templates, workspace):
    """Seed a workspace once, including previously authored local edits."""
    projects = workspace / "projects"
    projects.mkdir(parents=True, exist_ok=True)
    for manifest in sorted(templates.glob("*/studio-project.json")):
        target = within(projects, manifest.parent.name)
        if target.exists():
            continue
        with tempfile.TemporaryDirectory(dir=workspace) as tmp:
            stage = Path(tmp) / "project"
            shutil.copytree(manifest.parent, stage, ignore=shutil.ignore_patterns("reference", "output"))
            stage.rename(target)
    return projects


def new_map_project(projects, name, view, key, store, map_path, *, zone=None):
    """Start a project from the selected compiled map and its server pair."""
    import re
    from .maps import export_map_source, verify_client_server_collision_pair
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug or (projects / slug).exists():
        raise ValueError("Choose a unique project name containing letters or digits.")
    client = view / "Client"
    if not map_path.resolve().is_relative_to((client / "Data/Map").resolve()) or map_path.suffix.lower() != ".map":
        raise ValueError("Choose a MAP from the selected configuration.")
    server = view / "Server"
    matches = [p for p in (server / "data").rglob("*") if p.is_file() and
               p.name.casefold() == map_path.with_suffix(".smp").name.casefold()]
    if len(matches) != 1:
        raise ValueError("This map requires an unambiguous server SMP to start a paired project.")
    pair, = matches
    verify_client_server_collision_pair(map_path.read_bytes(), pair.read_bytes())
    if pair.parent != server / "data" or map_path.parent != client / "Data/Map":
        raise ValueError("The paired map compiler currently exports top-level maps only.")
    chain = update_chain(store, key)
    manifest = {"format": "darkeden-content-project", "version": 1, "project_id": slug, "name": name,
                "project_version": "1", "resources": {"client_map": {"source": "maps/source/client"},
                "server_maps": {"source": "maps/source/server"}}, "dependencies": [
                {"project_id": cp["update"]["project"], "version": cp["update"]["project_version"]}
                for _, cp in chain], "artifacts": [], "overrides": [], "update_recipe": "update.json"}
    recipe = {"version": 1, "base": key, "replace_files": {
        str(p.relative_to(view).as_posix()): digest(p) for p in (map_path, pair)}}
    with tempfile.TemporaryDirectory(dir=projects.parent) as tmp:
        stage = Path(tmp) / slug
        for field, path in (("client_map", map_path), ("server_maps", pair)):
            directory = stage / manifest["resources"][field]["source"]
            directory.mkdir(parents=True)
            export_map_source(path, directory / (path.name + ".json"))
        if zone is not None:
            from .zone_authoring import create_zone
            create_zone(stage, view, manifest, recipe, **zone)
        for filename, value in (("studio-project.json", manifest), ("update.json", recipe)):
            (stage / filename).write_text(json.dumps(value, indent=2))
        stage.rename(projects / slug)
    return slug
