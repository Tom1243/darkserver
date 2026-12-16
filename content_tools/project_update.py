"""Compile a project's native resources to isolated Client and Server trees."""
from __future__ import annotations

import json
import re
import shutil
import struct
import tempfile
from pathlib import Path

from .baseline import digest
from .catalog import make_catalog
from .client_creature import append_creature, append_quest_info, replace_reserved_creature
from .client_npc import append_npc_info
from .client_zone import compile_client_zone_source
from .maps import compile_map_sources, decode_client_map, verify_client_server_collision_pair
from .sql_content import DEFAULT_SCHEMA, DEFAULT_SEED, compile_sources, parse_literal_insert_rows, _sql_value
from .treasure import compile_directory

REFERENCE_ITEMS = DEFAULT_SCHEMA.parents[1] / "catalogs/treasure-reference-ids.json"


def document(path):
    return json.loads(path.read_text(encoding="utf-8"))


def within(root, relative):
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or root.resolve() not in path.parents:
        raise ValueError(f"path outside project: {relative}")
    return path


def creature_templates(root, manifest):
    """Return the foundation rows copied by this update, keyed by native binding."""
    if not manifest.get("update_recipe"):
        return {}, {}
    recipe = document(within(root, manifest["update_recipe"]))
    npcs = {binding["resource_id"]: int(binding["template_npc_id"])
            for binding in recipe.get("npc_bindings", [])}
    monsters = {int(row["id"]): int(row["template_id"])
                for row in recipe.get("creature_additions", [])}
    return npcs, monsters


def position_sql(row, placement, document):
    """Replace only the four scalar fields of the NPC's existing SetPosition action."""
    x, y, zone, direction = (int(placement[k]) for k in ("x", "y", "zone_id", "direction"))
    if not (0 <= x < document["width"] and 0 <= y < document["height"] and
            zone == document["header"]["zone_id"] and 0 <= direction <= 7):
        raise ValueError("NPC position or direction outside map bounds")
    actions = row["Actions"]
    pieces = re.split(r"(?m)(?=^ActionType\s*:)", actions)
    positions = [i for i, part in enumerate(pieces) if part.splitlines() and
                 re.fullmatch(r"ActionType\s*:\s*SetPosition\s*", part.splitlines()[0])]
    if len(positions) != 1:
        raise ValueError("placement trigger requires exactly one SetPosition action")
    i = positions[0]
    for field, value in (("X", x), ("Y", y), ("ZoneID", zone), ("Dir", direction)):
        pieces[i], count = re.subn(rf"(?m)^({field}\s*:[ \t]*)\d+(?=\r?$)",
                                   lambda match: match[1] + str(value), pieces[i])
        if count != 1:
            raise ValueError(f"missing or ambiguous SetPosition {field}")
    replacement = "".join(pieces)
    if replacement == actions:
        return ""
    # Trigger DSL uses ASCII for these actions. A hex literal preserves newlines
    # and avoids dependencies on the server's SQL escaping mode.
    encoded = replacement.encode("ascii").hex()
    return f"UPDATE Triggers SET Actions=0x{encoded} WHERE TriggerID={int(row['TriggerID'])};\n"


def compile_payload(root, client_root, output, seed=DEFAULT_SEED):
    manifest = document(root / "studio-project.json")
    recipe = document(within(root, manifest["update_recipe"]))
    if recipe["version"] != 1 or not recipe.get("base"):
        raise ValueError("unsupported recipe or foundation")
    resources = {k: within(root, v["source"]) for k, v in manifest["resources"].items()}
    inputs = {}
    for name, expected in recipe.get("client_inputs", {}).items():
        path = within(client_root / "Data/Info", name)
        if not path.is_file() or digest(path) != expected:
            raise ValueError(f"clean foundation required for Data/Info/{name}, SHA-256 {expected}")
        inputs[name] = path.read_bytes()
    client, server = output / "Client/Data", output / "Server"
    info, maps, data, sql = client / "Info", client / "Map", server / "data", server / "sql"
    for folder in (info, maps, data, sql):
        folder.mkdir(parents=True)
    client_files = compile_map_sources(resources["client_map"], maps)
    server_files = compile_map_sources(resources["server_maps"], data)
    zones = {}
    server_maps = {name.casefold(): data / name for name in server_files}
    for name in client_files:
        raw = (maps / name).read_bytes()
        pair = server_maps[Path(name).with_suffix(".smp").as_posix().casefold()]
        result = verify_client_server_collision_pair(raw, pair.read_bytes())
        zones[result["zone_id"]] = decode_client_map(raw)
    for relative in recipe.get("minimaps", []):
        source = within(root, relative)
        shutil.copyfile(source, maps / source.name)
    if "client_zone_registration" in resources:
        compile_client_zone_source(resources["client_zone_registration"], info / "Zone.inf")
    if "treasure" in resources:
        compile_directory(resources["treasure"], data, make_catalog(seed))
        (data / "content-treasure-files.json").unlink()
    if "server_sql" in resources:
        compile_sources(resources["server_sql"], DEFAULT_SCHEMA, sql / "01-definitions.sql", seed)
    authored = document(resources["studio_resources"])["resources"] if "studio_resources" in resources else []
    records = {item["resource_id"]: item for item in authored}
    if len(records) != len(authored):
        raise ValueError("duplicate authored resource identity")
    if set(records) != {item["resource_id"] for item in recipe.get("npc_bindings", [])}:
        raise ValueError("one or more Studio resources lack a compiler binding")
    definitions, migration = [], []
    for relative in recipe.get("server_definitions", []):
        source = within(root, relative).read_text(encoding="utf-8")
        rows = parse_literal_insert_rows(source)
        if not rows or any(row["table"] not in {"NPC", "Triggers"} for row in rows):
            raise ValueError(f"Unsupported NPC definition file: {relative}")
        definitions.extend(rows)
        # Only serialize the decoded content definitions. Never ship raw project SQL.
        for row in rows:
            if row["table"] == "NPC":
                for binding in recipe.get("npc_bindings", []):
                    npc = records[binding["resource_id"]]["data"]
                    if (binding.get("source_zone_id") == int(row["ZoneID"]) and
                            int(npc["NPCID"]) == int(row["NPCID"])):
                        row["ZoneID"] = npc["ZoneID"]
            columns = [name for name in row if name != "table"]
            if any(not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) for name in columns):
                raise ValueError(f"Invalid definition column in {relative}")
            values = ", ".join(_sql_value(row[name]) for name in columns)
            migration.append(f"INSERT INTO {row['table']} ({', '.join(columns)}) VALUES ({values});")
    creatures, portraits = inputs.get("Creature.inf"), inputs.get("NPC.inf")
    for binding in recipe.get("npc_bindings", []):
        record = records[binding["resource_id"]]
        npc = record["data"]
        identity = int(npc["NPCID"])
        source_rows = [row for row in definitions if row["table"] == "NPC" and int(row["NPCID"]) == identity]
        if len(source_rows) != 1 or any(str(source_rows[0].get(k)) != str(v) for k, v in npc.items()):
            raise ValueError("this compiler supports NPC placement edits; other changed NPC fields need a definition binding")
        if int(record.get("appearance_source_id", identity)) != identity:
            raise ValueError("changed appearance template requires a new compiler binding")
        template = binding["template_npc_id"]
        creatures = replace_reserved_creature(creatures, identity, npc["Name"], template, int(npc["SpriteType"]))
        portraits = append_npc_info(portraits, identity, npc["Name"], template, binding["description"])
        triggers = [r for r in definitions if r["table"] == "Triggers" and
                    int(r["TriggerID"]) == binding["placement_trigger"] and r["NPC"] == npc["Name"]]
        if len(triggers) != 1:
            raise ValueError("placement binding must match a unique NPC trigger")
        position = record["placement"]
        migration.append(position_sql(triggers[0], position, zones[int(position["zone_id"])]))
    for creature in recipe.get("creature_additions", []):
        if struct.unpack_from("<I", creatures)[0] != creature["id"]:
            raise ValueError("requested creature ID differs from the next native identity")
        creatures = append_creature(creatures, creature["name"], creature["template_id"])
    if creatures is not None:
        (info / "Creature.inf").write_bytes(creatures)
    if portraits is not None:
        (info / "NPC.inf").write_bytes(portraits)
    if recipe.get("quest_titles"):
        (info / "QuestInfo.inf").write_bytes(append_quest_info(inputs["QuestInfo.inf"], recipe["quest_titles"]))
    if migration:
        (sql / "02-npcs.sql").write_text("\n".join(migration), encoding="utf-8", newline="\n")


def build_update(root, client_root, destination, seed=DEFAULT_SEED, *, foundation=None):
    """Publish completed payload atomically to a new staging folder."""
    root, client_root, destination = (Path(p).resolve() for p in (root, client_root, destination))
    if destination.exists() or any(base == destination or base in destination.parents
                                   for base in (root, client_root)):
        raise ValueError("choose a new output folder outside the project and client")
    manifest = document(root / "studio-project.json")
    recipe = document(within(root, manifest["update_recipe"]))
    if foundation is not None and recipe["base"] != foundation:
        raise ValueError("project requires a different compiled foundation")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        payload = Path(tmp) / "update"
        compile_payload(root, client_root, payload, seed)
        report = {"format": "darkeden-incremental-update", "version": 1,
                  "project": manifest["project_id"], "project_version": manifest["project_version"],
                  "base": recipe["base"], "server_seed_sha256": digest(seed),
                  "client_inputs": recipe.get("client_inputs", {}),
                  "files": {p.relative_to(payload).as_posix(): digest(p)
                            for p in sorted(payload.rglob("*")) if p.is_file()}}
        (payload / "update.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        payload.rename(destination)
    return report
