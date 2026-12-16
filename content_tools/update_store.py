"""Immutable, hash-verified project checkpoints. Game roots remain read-only."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from .baseline import digest
from .project_update import DEFAULT_SCHEMA, DEFAULT_SEED, build_update, document, within


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def read_checkpoint(store, key):
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError(f"unknown checkpoint: {key}")
    result = document(store / "checkpoints" / (key + ".json"))
    if identity(result) != key:
        raise ValueError(f"damaged checkpoint: {key}")
    return result


def update_chain(store, key):
    chain = []
    base = "selfbuilt-v220-pre-mang"  # Legacy project recipe alias.
    while key not in (base, "vanilla"):
        row = read_checkpoint(store, key)
        chain.append((key, row))
        key = row["update"]["base"]
    return list(reversed(chain))


def checked_blob(store, hash_value):
    blob = within(store / "objects", hash_value)
    if digest(blob) != hash_value:
        raise ValueError(f"damaged compiled artifact: {hash_value}")
    return blob


def _save_record(folder, filename, data):
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        tmp.write(json.dumps(data, indent=2, sort_keys=True).encode())
    os.replace(tmp.name, folder / filename)


def compile_checkpoint(root, client_root, store, seed=DEFAULT_SEED, *, vanilla_id=None, vanilla_files=None):
    root, client_root, store = map(lambda p: Path(p).resolve(), (root, client_root, store))
    if any(store == path or path in store.parents for path in (root, client_root)):
        raise ValueError("compiled workspace must be outside the client and project")
    manifest_path = root / "studio-project.json"
    manifest = document(manifest_path)
    recipe_path = within(root, manifest["update_recipe"])
    recipe = document(recipe_path)
    binding = root / "studio-foundation.json"
    base = "vanilla" if recipe["base"] == "selfbuilt-v220-pre-mang" else recipe["base"]
    if vanilla_id and binding.exists() and document(binding) != {"vanilla": vanilla_id, "checkpoint": base}:
        raise ValueError("Project requires a different compiled configuration")
    chain = update_chain(store, recipe["base"])
    if manifest["project_id"] in [cp["update"]["project"] for _, cp in chain]:
        raise ValueError("the foundation already contains this project")
    parents = {c["update"]["project"]: c["update"]["project_version"] for _, c in chain}
    for dep in manifest["dependencies"]:
        if dep["project_id"] != "base-game" and parents.get(dep["project_id"]) != dep["version"]:
            raise ValueError(f"missing project dependency: {dep}")
    claims = {(str(c["namespace"]), str(c["id"])) for c in manifest.get("identity_claims", [])}
    existing = {tuple(k) for _, cp in chain for k in cp["claims"]}
    overrides = {(str(c["namespace"]), str(c["id"])) for c in manifest.get("overrides", [])}
    collisions = (existing & claims) - overrides
    if collisions:
        raise ValueError(f"existing identities require explicit overrides: {sorted(collisions)}")

    sources = {manifest_path, recipe_path}
    for group in manifest["resources"].values():
        path = within(root, group["source"])
        if not path.exists():
            raise ValueError(f"missing authored source: {path}")
        if path.is_dir():
            sources.update(p for p in path.rglob("*") if p.is_file())
        else:
            sources.add(path)
    for field in ("server_definitions", "minimaps"):
        sources.update(within(root, rel) for rel in recipe.get(field, []))
    fingerprints = {p.relative_to(root).as_posix(): digest(within(root, p.relative_to(root))) for p in sources}
    tools = {p.name: digest(p) for p in Path(__file__).parent.glob("*.py")}
    inputs = {"sources": fingerprints, "compiler": identity(tools), "vanilla": vanilla_id,
              "schema": digest(DEFAULT_SCHEMA), "seed": digest(seed)}
    prior_files = {}
    for _, cp in chain:
        prior_files.update(cp["update"]["files"])
    if chain and chain[-1][1].get("effective_seed"):
        seed = checked_blob(store, chain[-1][1]["effective_seed"])
        inputs["seed"] = digest(seed)
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        tmp = Path(tmp)
        base_client = tmp / "client"
        base_client.mkdir()
        for name, expected in recipe.get("client_inputs", {}).items():
            relative = "Data/Info/" + name
            previous = prior_files.get("Client/" + relative)
            source = checked_blob(store, previous) if previous else within(client_root, relative)
            if digest(source) != expected:
                raise ValueError(f"foundation mismatch: {relative} (expected {expected})")
            target = within(base_client, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        index = store / "builds" / (identity(inputs) + ".json")
        if index.is_file():
            key = document(index)
            cp = read_checkpoint(store, key)
            if cp["inputs"] != inputs:
                raise ValueError("compiled checkpoint has different inputs")
            for hash_value in set(cp["update"]["files"].values()):
                checked_blob(store, hash_value)
            checked_blob(store, cp["effective_seed"])
            return key, True
        payload = tmp / "payload"
        report = build_update(root, base_client, payload, seed, foundation=recipe["base"])
        if vanilla_id:
            report["vanilla"] = vanilla_id
        replacements = recipe.get("replace_files", {})
        for name, value in report["files"].items():
            if name.startswith("Server/sql/"):
                continue
            previous = prior_files.get(name) or (vanilla_files or {}).get(name)
            native_input = recipe.get("client_inputs", {}).get(Path(name).name) if name.startswith("Client/Data/Info/") else None
            if previous and previous != value and previous not in (replacements.get(name), native_input):
                raise ValueError(f"replacement requires the exact predecessor fingerprint: {name}")
        obj = store / "objects"
        obj.mkdir(exist_ok=True)
        from .compiled_seed import compose_seed
        effective_seed, preflight = compose_seed(
            seed, payload / "Server/sql", tmp / "effective.sql",
            zone_overrides={int(z) for ns, z in overrides & claims if ns == "zone"})
        seed_hash = digest(effective_seed)
        if not (obj / seed_hash).exists():
            shutil.copyfile(effective_seed, obj / seed_hash)
        for relative, hash_value in report["files"].items():
            blob = obj / hash_value
            if blob.exists():
                checked_blob(store, hash_value)
            else:
                os.replace(payload / relative, blob)
        # Record only the changed outputs, even for a native whole-file compiler.
        report["files"] = {k: v for k, v in report["files"].items() if k.startswith("Server/sql/") or (prior_files.get(k) or (vanilla_files or {}).get(k)) != v}
        cp = {"preflight": preflight, "effective_seed": seed_hash, "update": report, "inputs": inputs, "claims": sorted(claims)}
        key = identity(cp)
        _save_record(store / "checkpoints", key + ".json", cp)
        _save_record(index.parent, index.name, key)
        return key, False


def export_checkpoint(store, key, destination, *, sequence=0, vanilla_files=None):
    chain = update_chain(store, key)
    if not chain:
        raise ValueError("select a compiled update")
    report = chain[-1][1]["update"]
    destination = Path(destination).resolve()
    if destination.exists() or Path(store).resolve() in destination.parents:
        raise ValueError("select a new export folder outside the compiled workspace")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        output = Path(tmp) / "update"
        output.mkdir()
        for relative, hash_value in report["files"].items():
            target = within(output, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checked_blob(store, hash_value), target)
        metadata = {**report, "checkpoint": key, "required_updates": [k for k, _ in chain[:-1]]}
        (output / "update.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        previous = dict(vanilla_files or {})
        for _, parent in chain[:-1]:
            previous.update(parent["update"]["files"])
        server_files = {k[7:]: v for k, v in report["files"].items() if k.startswith("Server/")}
        server = output / "Server"
        server.mkdir(exist_ok=True)
        installer = {"checkpoint": key, "parent": chain[-2][0] if len(chain) > 1 else "vanilla",
                     "preflight": chain[-1][1].get("preflight", []),
                     "files": server_files, "previous": {k: previous.get("Server/" + k) for k in server_files}}
        (server / "install.json").write_text(json.dumps(installer, indent=2))
        shutil.copyfile(Path(__file__).with_name("install_server_update.py"), server / "install.py")
        (server / "INSTALL.txt").write_text(
            "Run with Python 3. First verify: python install.py --server-root /path/to/server\n"
            "Stop the server and back up DARKEDEN and data before installation.\n"
            "Install: python install.py --server-root /path/to/server --apply\n"
            "Use --defaults-file /path/to/mysql.cnf for database credentials. Restart the game server.\n"
            "After a failure keep the server stopped. Restore the matching database, data and checkpoint "
            "marker from backup before retrying. Restoring old player data discards progress since backup.\n")
        if sequence:
            if type(sequence) is not int or sequence < 1:
                raise ValueError("publication sequence must be a positive integer")
            files = {k.removeprefix("Client/"): v for k, v in report["files"].items()
                     if k.startswith("Client/")}
            if files:
                updates = output / "Updates"
                updates.mkdir()
                version = f"{report['project_version']}-{key[:16]}-{sequence}"
                manifest = {"sequence": sequence, "version": version, "files": files, "delete": []}
                with zipfile.ZipFile(updates / f"{sequence}-{key[:16]}.zip", "w") as archive:
                    archive.writestr(zipfile.ZipInfo("manifest.json"), json.dumps(manifest, sort_keys=True))
                    for name in sorted(files):
                        entry = zipfile.ZipInfo("files/" + name)
                        entry.compress_type = zipfile.ZIP_DEFLATED
                        with (output / "Client" / name).open("rb") as src, archive.open(entry, "w") as dest:
                            shutil.copyfileobj(src, dest)
        output.rename(destination)
    return metadata
