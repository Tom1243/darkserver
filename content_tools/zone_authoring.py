"""Single-zone project authoring against an immutable compiled foundation."""
import json
import os
import tempfile
from pathlib import Path

from .baseline import digest
from .client_zone import export_client_zone_source
from .maps import export_map_source
from .project_update import document, within
from .sql_content import DEFAULT_SCHEMA, load_registry, parse_seed_rows


def foundation_zones(view):
    seed = view / "Server/initdb/DARKEDEN.sql"
    columns = [c["name"] for c in load_registry(DEFAULT_SCHEMA)["tables"]["ZoneInfo"]["columns"]]
    rows = {int(row[0]): dict(zip(columns, row)) for row in
            parse_seed_rows(seed.read_text(encoding="utf-8-sig"), "ZoneInfo")}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "zones.json"
        export_client_zone_source(view / "Client/Data/Info/Zone.inf", path)
        return rows, document(path)


def owners(rows, table):
    result = {r["id"]: str(r["filename"]) for r in table["entries"]}
    for zid, row in rows.items():
        result.setdefault(zid, row["SmpFileName"])
    return result


def _save(root, changes):
    # Prepare everything before touching any existing project file.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        backups = {}
        for i, (path, value) in enumerate(changes.items()):
            within(root, path.relative_to(root))
            path.parent.mkdir(parents=True, exist_ok=True)
            (Path(tmp) / str(i)).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        try:
            for i, path in enumerate(changes):
                backups[path] = path.read_bytes() if path.exists() else None
                os.replace(Path(tmp) / str(i), path)
        except OSError:
            for path, data in backups.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            raise


def _register(manifest, recipe, rows, table, entry, sql, client, server, *, zone_id, name, x, y):
    if not 1 <= zone_id <= 65535 or not name.strip() or not name.isascii() or not name.isprintable():
        raise ValueError("Use a zone ID from 1 to 65535 and a printable ASCII map name.")
    if not (0 <= x < client["width"] and 0 <= y < client["height"]):
        raise ValueError("Test coordinates outside map bounds")
    conflict = zone_id in owners(rows, table)
    for field, active in (("identity_claims", True), ("overrides", conflict)):
        manifest[field] = [c for c in manifest.get(field, []) if c["namespace"] != "zone"]
        if active:
            manifest[field].append({"namespace": "zone", "id": str(zone_id)})
    recipe["test_position"] = {"x": x, "y": y}
    row, = sql["rows"]
    row.update(ZoneID=zone_id, FullName=name)
    sql["override_zone_ids"] = [zone_id] if zone_id in rows else []
    for doc in (client, server):
        doc["header"]["zone_id"] = zone_id
    entry.update(id=zone_id, name=name)
    for i, record in enumerate(table["entries"]):
        if record["id"] == zone_id:
            table["entries"][i] = entry
            break
    else:
        table["entries"].append(entry)


def create_zone(root, view, manifest, recipe, *, blank=False, width=64, height=64, **settings):
    rows, table = foundation_zones(view)
    client_path, = (root / "maps/source/client").glob("*.json")
    server_path, = (root / "maps/source/server").glob("*.json")
    client, server = document(client_path), document(server_path)
    old = client["header"]["zone_id"]
    entries = [e for e in table["entries"] if e["id"] == old]
    if old not in rows or not entries:
        raise ValueError("Choose a template registered on both client and server.")
    entry, row = dict(entries[0]), dict(rows[old])
    stem = manifest["project_id"][:24]
    existing = {p.stem.casefold() for folder in (view / "Server/data", view / "Client/Data/Map")
                for p in folder.iterdir()}
    if stem in existing:
        stem = next(f"{stem}{n}" for n in range(1, 65536) if f"{stem}{n}" not in existing)
    ssi_name = row["SsiFileName"]
    row.update(SmpFileName=stem+".smp", SsiFileName=stem+".ssi", ShortName=settings["name"][:10],
               MonsterList="", EventMonsterList="", OwnerId=None, AccessMode="PUBLIC")
    entry.update(filename="Data\\Map\\" + stem + ".map", teen_filename="")
    client["source_file"], server["source_file"] = stem + ".map", stem + ".smp"
    ssi_path = server_path.with_name(stem + ".ssi.json")
    if blank:
        if not (64 <= width <= 256 and 64 <= height <= 256):
            raise ValueError("Blank map dimensions must be 64–256.")
        floor = next((t for t in client["tiles"] if t["sprite_id"] != 65535 and not t["properties"]), None)
        if floor is None:
            raise ValueError("Template has no clear terrain tile")
        client.update(width=width, height=height, tiles=[], objects=[], trailing_bytes_hex="")
        server.update(width=width, height=height, cells=[], trailing_bytes_hex="")
        for y in range(height):
            for x in range(width):
                flags = 7 if x in (0, width-1) or y in (0, height-1) else 0
                client["tiles"].append(dict(floor, x=x, y=y, properties=flags))
                server["cells"].append(dict(x=x, y=y, flags=flags))
        ssi = dict(format="darkeden-server-ssi", version=1, regions=[], trailing_bytes_hex="")
    else:
        matches = [p for p in (view / "Server/data").iterdir() if p.name.casefold() == ssi_name.casefold()]
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous template region file {ssi_name}")
        export_map_source(matches[0], ssi_path)
        ssi = document(ssi_path)
        for tile, cell in zip(client["tiles"], server["cells"]):
            cell.pop("portal", None)
            cell["flags"] &= 127
            tile["properties"] = cell["flags"]
    ssi["source_file"] = stem + ".ssi"
    sql = dict(format="darkeden-sql-additions", version=1, database="DARKEDEN", table="ZoneInfo",
               primary_key=["ZoneID"], deployable=True, upsert_key=["ZoneID"], columns=list(row),
               seed_sha256=digest(view / "Server/initdb/DARKEDEN.sql"), rows=[row], delete=[])
    manifest["resources"].update(client_zone_registration={"source": "client/source/Zone.inf.json"},
                                 server_sql={"source": "server/source/tables"})
    recipe.pop("replace_files")
    recipe["client_inputs"] = {"Zone.inf": digest(view / "Client/Data/Info/Zone.inf")}
    _register(manifest, recipe, rows, table, entry, sql, client, server, **settings)
    client_path.unlink()
    server_path.unlink()
    _save(root, {client_path.with_name(stem+".map.json"): client, server_path.with_name(stem+".smp.json"): server,
                 ssi_path: ssi, root / "server/source/tables/ZoneInfo.json": sql,
                 root / "client/source/Zone.inf.json": table})


def edit_zone(root, view, **settings):
    manifest_path = root / "studio-project.json"
    manifest = document(manifest_path)
    resources = {k: within(root, v["source"]) for k, v in manifest["resources"].items()}
    recipe_path = within(root, manifest["update_recipe"])
    recipe = document(recipe_path)
    client_path, = resources["client_map"].glob("*.json")
    server_path, = [p for p in resources["server_maps"].glob("*.json") if p.name.lower().endswith(".smp.json")]
    client, server = document(client_path), document(server_path)
    old, new = client["header"]["zone_id"], settings["zone_id"]
    registration = resources["client_zone_registration"]
    sql_path = resources["server_sql"] / "ZoneInfo.json"
    sql = document(sql_path)
    row, = sql["rows"]
    if row["ZoneID"] != old or server["header"]["zone_id"] != old:
        raise ValueError("Zone registrations disagree with the map headers")
    rows, table = foundation_zones(view)
    source = document(registration)
    entry, = [e for e in source["entries"] if e["id"] == old]
    # Restore any previously shadowed registration while retaining unrelated project edits.
    previous = next((e for e in table["entries"] if e["id"] == old), None)
    if previous:
        source["entries"][source["entries"].index(entry)] = previous
    else:
        source["entries"].remove(entry)
    changes = {manifest_path: manifest, recipe_path: recipe, client_path: client,
               server_path: server, sql_path: sql, registration: source}
    if old != new:
        for cell in server["cells"]:
            for target in cell.get("portal", {}).get("targets", []):
                if target["zone_id"] == old:
                    target["zone_id"] = new
    if old != new and "studio_resources" in resources:
        records = document(resources["studio_resources"])
        changes[resources["studio_resources"]] = records
        bindings = {b["resource_id"]: b for b in recipe.get("npc_bindings", [])}
        for item in records["resources"]:
            if item.get("kind") == "npc" and int(item["data"]["ZoneID"]) == old:
                if item["resource_id"] in bindings:
                    bindings[item["resource_id"]].setdefault("source_zone_id", old)
                item["data"]["ZoneID"] = new
                if item.get("placement"):
                    item["placement"]["zone_id"] = new
    _register(manifest, recipe, rows, source, entry, sql, client, server, **settings)
    _save(root, changes)


def set_portal(client, server, x, y, target):
    """Modify a decoded pair, preserving non-portal movement bits."""
    if not (0 <= x < client["width"] and 0 <= y < client["height"]):
        raise ValueError("Portal source outside map")
    index = y * client["width"] + x
    tile, cell = client["tiles"][index], server["cells"][index]
    if tile["properties"] != cell["flags"] or cell.get("portal", {}).get("type", 0) != 0:
        raise ValueError("Only matching tiles and ordinary portals can be edited here.")
    if target is None:
        cell.pop("portal", None)
        cell["flags"] &= 127
    else:
        if not (1 <= target["zone_id"] <= 65535 and 0 <= target["x"] <= 255 and 0 <= target["y"] <= 255):
            raise ValueError("Invalid portal destination")
        if target["zone_id"] == client["header"]["zone_id"] and (
                target["x"] >= client["width"] or target["y"] >= client["height"]):
            raise ValueError("Destination outside this map")
        cell["portal"] = dict(type=0, type_name="normal", targets=[target])
        cell["flags"] |= 128
    tile["properties"] = cell["flags"]
