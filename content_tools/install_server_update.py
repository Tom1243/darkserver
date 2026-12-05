"""Standalone installer distributed inside Server. Requires Python 3 and mysql for SQL."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inside(root, name):
    path = (root / name).resolve()
    if root not in path.parents:
        raise ValueError(f"Invalid package path {name}")
    return path


def install(package, root, mysql, defaults_file, apply):
    manifest = json.loads((package / "install.json").read_text())
    if not root.is_dir() or not (root / "data").is_dir():
        raise ValueError("Choose the existing server resource root containing data/")
    marker = inside(root, ".darkeden-content-update")
    current = marker.read_text().strip() if marker.exists() else "vanilla"
    if current == manifest["checkpoint"]:
        raise ValueError("This update has already been installed")
    if current != manifest["parent"]:
        raise ValueError("Installed predecessor does not match this update")
    sql, copies = [], []
    for name, expected in sorted(manifest["files"].items()):
        src = inside(package, name)
        if checksum(src) != expected:
            raise ValueError(f"Package hash mismatch: {name}")
        if name.startswith("sql/") and src.suffix == ".sql":
            sql.append(src)
        elif name.startswith("data/"):
            dst = inside(root, name)
            actual = checksum(dst) if dst.exists() else None
            if actual != manifest["previous"].get(name):
                raise ValueError(f"Unexpected existing server file: {name}")
            copies.append((src, dst))
        else:
            raise ValueError(f"Unsupported payload: {name}")
    print(f"Verified {len(copies)} resource files and {len(sql)} SQL files.")
    if not apply:
        return
    cmd = [mysql]
    if defaults_file:
        cmd.append("--defaults-extra-file=" + str(defaults_file.resolve()))
    cmd += ["--database=DARKEDEN", "--batch", "--default-character-set=utf8"]
    if manifest["preflight"]:
        result = subprocess.run(cmd + ["--skip-column-names"], input="\n".join(manifest["preflight"]),
                                text=True, capture_output=True, check=True)
        if result.stdout.strip():
            raise ValueError("Database already contains identities claimed by this update: " + result.stdout.strip())
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        prepared = []
        for i, (src, dst) in enumerate(copies):
            new = stage / str(i)
            shutil.copyfile(src, new)
            prepared.append((new, dst))
        for script in sql:
            with script.open("rb") as stream:
                subprocess.run(cmd, stdin=stream, check=True)
        for new, dst in prepared:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(new, dst)
        state = stage / "checkpoint"
        state.write_text(manifest["checkpoint"])
        os.replace(state, marker)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-root", type=Path, required=True)
    parser.add_argument("--mysql", default="mysql")
    parser.add_argument("--defaults-file", type=Path)
    parser.add_argument("--apply", action="store_true", help="Install after backup and stopping the server")
    args = parser.parse_args()
    install(Path(__file__).resolve().parent, args.server_root.resolve(), args.mysql, args.defaults_file, args.apply)
