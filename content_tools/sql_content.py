"""Safe, seed-backed authoring for selected static MySQL definitions.

This module deliberately generates reviewable SQL files; it never connects to
or mutates a database. Tables are opt-in through the registry and every
deployable table must have a declared primary key.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterator

from .catalog import TREASURE_ITEM_TABLES
from .dialogue_text import compile_legacy_dialogue


class SqlContentError(ValueError):
    pass


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA = ROOT / "content" / "schema" / "sql-content-tables.json"
DEFAULT_SOURCE = ROOT / "content" / "src" / "sql"
DEFAULT_SEED = ROOT / "initdb" / "DARKEDEN.sql"

# Only tables whose use as static definitions is supported by runtime reads
# are deployable in this first foundation. NPC and SkillTreeInfo are retained
# as source-only because the seed schema has no primary key for them.
DEPLOYABLE_TABLES = {
    "MonsterInfo", "ZoneInfo", "ZoneGroupInfo", "RegenZonePosition",
    "SkillDomainInfo", "ItemClass", "OptionInfo", "ItemGradeRatioInfo",
    "DefaultOptionSetInfo", "PKZoneInfo", "MasterLairInfo",
    "MonsterKillQuestInfo", "GatherItemQuestInfo", "MeetNPCQuestInfo",
    "NPC", "SkillTreeInfo", "SkillBalance", "ItemRewardInfo", "ItemMineInfo",
    "PetTypeInfo", "PetFoodInfo", "PetEnchantOptionRatioInfo", "Script",
    "MiniGameQuestInfo", "EventQuestLootingInfo", "EventQuestRewardInfo",
    "SlayerWeaponRewardInfo", "QuestItemInfo",
} | set(TREASURE_ITEM_TABLES.values())
SOURCE_ONLY_TABLES: set[str] = set()


def _split_sql_values(text: str) -> Iterator[list[Any]]:
    for _, _, row in _sql_tuples(text):
        yield row


def _sql_tuples(text: str):
    """Read MySQL VALUES tuples with exact spans, including multiline text."""
    i, n = 0, len(text)
    while i < n:
        while i < n and (text[i].isspace() or text[i] == ','):
            i += 1
        if i >= n or text[i] == ';':
            return
        if text[i] != '(':
            raise SqlContentError(f"expected VALUES tuple at offset {i}")
        start = i
        i += 1
        row: list[Any] = []
        token: list[str] = []
        quoted = False
        was_quoted = False
        while i < n:
            ch = text[i]
            if quoted:
                if ch == "\\" and i + 1 < n:
                    i += 1
                    token.append({"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a"}.get(text[i], text[i]))
                elif ch == "'":
                    if i + 1 < n and text[i + 1] == "'":
                        token.append("'")
                        i += 1
                    else:
                        quoted = False
                else:
                    token.append(ch)
            elif ch == "'":
                if not was_quoted:
                    if "".join(token).strip():
                        raise SqlContentError(f"unexpected text before quoted literal at offset {i}")
                    token = []
                quoted, was_quoted = True, True
            elif ch == ',':
                row.append(_literal("".join(token), was_quoted))
                token, was_quoted = [], False
            elif ch == ')':
                row.append(_literal("".join(token), was_quoted))
                i += 1
                yield start, i, row
                while i < n and text[i].isspace():
                    i += 1
                if i < n and text[i] == ',':
                    i += 1
                    break
                return
            elif ch == '(':
                raise SqlContentError(f"unexpected nested tuple at offset {i}")
            else:
                if not (was_quoted and ch.isspace()):
                    token.append(ch)
            i += 1
        else:
            raise SqlContentError("unterminated VALUES tuple")


def _literal(raw: str, was_quoted: bool) -> Any:
    if was_quoted:
        return raw
    raw = raw.strip()
    if raw.upper() == "NULL":
        return None
    if re.fullmatch(r"[-+]?[0-9]+", raw):
        return int(raw)
    if re.fullmatch(r"[-+]?(?:[0-9]+\.[0-9]*|[0-9]*\.[0-9]+)(?:[eE][-+]?[0-9]+)?", raw):
        # Keep decimals as text so JSON round-trips do not change precision.
        return {"$decimal": raw}
    raise SqlContentError(f"unsupported SQL literal {raw[:40]!r}")


def _split_literal_expressions(text: str) -> list[str]:
    """Split a parenthesized SQL list while respecting strings and functions."""
    result, token = [], []
    depth, quoted, i = 0, False, 0
    while i < len(text):
        ch = text[i]
        if quoted:
            token.append(ch)
            if ch == "\\" and i + 1 < len(text):
                i += 1; token.append(text[i])
            elif ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    i += 1; token.append(text[i])
                else:
                    quoted = False
        elif ch == "'":
            quoted = True; token.append(ch)
        elif ch == "(":
            depth += 1; token.append(ch)
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise SqlContentError("unexpected close parenthesis in literal SQL list")
            token.append(ch)
        elif ch == "," and depth == 0:
            result.append("".join(token).strip()); token.clear()
        else:
            token.append(ch)
        i += 1
    if quoted or depth != 0:
        raise SqlContentError("unterminated string or function in literal SQL list")
    if token:
        result.append("".join(token).strip())
    return result


def _parse_literal_expression(expression: str) -> Any:
    expression = expression.strip()
    if re.match(r"^CONCAT\s*\(", expression, re.IGNORECASE) and expression.endswith(")"):
        inner = expression[expression.find("(") + 1:-1]
        return "".join(str(_parse_literal_expression(part)) for part in _split_literal_expressions(inner))
    char_match = re.fullmatch(r"CHAR\s*\(\s*(\d+)\s*\)", expression, re.IGNORECASE)
    if char_match:
        return chr(int(char_match.group(1)))
    return next(_split_sql_values("(" + expression + ")"))[0]


def parse_literal_insert_rows(sql: str) -> list[dict[str, Any]]:
    """Read literal ``INSERT ... VALUES`` and guarded ``INSERT ... SELECT`` rows.

    This intentionally evaluates no SQL. Expressions, joins, and arbitrary
    statements remain unsupported; callers can consume only rows represented
    entirely by string, numeric, or NULL literals.
    """
    records: list[dict[str, Any]] = []
    pattern = re.compile(r"INSERT\s+INTO\s+`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\((.*?)\)\s*",
                         re.IGNORECASE | re.DOTALL)
    for statement in re.split(r";(?=(?:[^']*'[^']*')*[^']*$)", sql):
        head = pattern.search(statement)
        if not head:
            continue
        table = head.group(1)
        columns = [re.sub(r"[`\s]", "", part) for part in head.group(2).split(",")]
        tail = statement[head.end():]
        value_match = re.search(r"\bVALUES\s*(.*?)(?:\bON\s+DUPLICATE\s+KEY\s+UPDATE\b|$)",
                                tail, re.IGNORECASE | re.DOTALL)
        rows: list[list[Any]] = []
        if value_match:
            try:
                tuples = _split_literal_expressions(value_match.group(1))
                # The first split produces tuples, each of which is then split
                # into literal arguments without evaluating SQL expressions.
                rows = [[_parse_literal_expression(value) for value in
                         _split_literal_expressions(row[1:-1])] for row in tuples if row.startswith("(") and row.endswith(")")]
            except SqlContentError:
                continue
        else:
            select_match = re.search(r"\bSELECT\s+(.*?)(?:\bWHERE\b|$)", tail,
                                     re.IGNORECASE | re.DOTALL)
            if select_match:
                try:
                    rows = [[_parse_literal_expression(value) for value in
                             _split_literal_expressions(select_match.group(1).strip())]]
                except SqlContentError:
                    continue
        for values in rows:
            if len(values) == len(columns):
                records.append({"table": table, **dict(zip(columns, values))})
    return records


def parse_schema(sql: str, database: str = "DARKEDEN") -> dict[str, Any]:
    """Extract the full CREATE TABLE inventory, including dormant tables."""
    tables: dict[str, Any] = {}
    for match in re.finditer(r"CREATE TABLE `([^`]+)`\s*\((.*?)\)\s*ENGINE=([^;]+);", sql, re.S | re.I):
        name, body, engine = match.groups()
        columns = []
        for line in body.splitlines():
            col = re.match(r"\s*`([^`]+)`\s+(.+?)(?:,)?\s*$", line)
            if col and col.group(1).upper() not in {"PRIMARY", "UNIQUE", "KEY", "CONSTRAINT", "INDEX"}:
                columns.append({"name": col.group(1), "definition": col.group(2).rstrip(",")})
        primary = re.search(r"PRIMARY KEY\s*\(([^)]+)\)", body, re.I)
        pks = re.findall(r"`([^`]+)`", primary.group(1)) if primary else []
        indexes = []
        for idx in re.finditer(r"(UNIQUE\s+)?KEY `([^`]+)`\s*\(([^)]+)\)", body, re.I):
            indexes.append({"unique": bool(idx.group(1)), "name": idx.group(2), "columns": re.findall(r"`([^`]+)`", idx.group(3))})
        tables[name] = {"database": database, "engine": engine.split()[0], "columns": columns,
                        "primary_key": pks, "indexes": indexes}
    if not tables:
        raise SqlContentError("no CREATE TABLE definitions found")
    return {"format": "darkeden-sql-schema", "version": 1, "database": database, "tables": tables}


def parse_seed_rows(sql: str, table: str) -> list[list[Any]]:
    pattern = re.compile(r"INSERT INTO `" + re.escape(table) + r"`(?:\s*\([^)]*\))?\s*VALUES\s*", re.I)
    rows: list[list[Any]] = []
    for match in pattern.finditer(sql):
        end = _statement_end(sql, match.end())
        if end < 0:
            raise SqlContentError(f"unterminated INSERT for {table}")
        rows.extend(_split_sql_values(sql[match.end():end]))
    return rows


def _statement_end(sql: str, start: int) -> int:
    """Find the first statement terminator outside a SQL quoted string."""
    quoted = False
    i = start
    while i < len(sql):
        ch = sql[i]
        if quoted:
            if ch == "\\" and i + 1 < len(sql):
                i += 2
                continue
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    i += 2
                    continue
                quoted = False
        elif ch == "'":
            quoted = True
        elif ch == ";":
            return i
        i += 1
    return -1


def verify_database_seed(sql_path: Path) -> tuple[int, int, int]:
    """Parse and validate every INSERT row against every CREATE TABLE shape."""
    raw = sql_path.read_text(encoding="utf-8")
    tables = parse_schema(raw)["tables"]
    insert = re.compile(
        r"INSERT\s+(?:IGNORE\s+)?INTO\s+`([^`]+)`(?:\s*\([^)]*\))?\s*VALUES\s*",
        re.I,
    )
    row_counts: dict[str, int] = {}
    total_rows = 0
    for match in insert.finditer(raw):
        table = match.group(1)
        if table not in tables:
            raise SqlContentError(f"INSERT references undeclared table {table}")
        end = _statement_end(raw, match.end())
        if end < 0:
            raise SqlContentError(f"unterminated INSERT for {table}")
        expected = len(tables[table]["columns"])
        rows = _split_sql_values(raw[match.end():end])
        for row in rows:
            row_counts[table] = row_counts.get(table, 0) + 1
            total_rows += 1
            if len(row) != expected:
                raise SqlContentError(
                    f"{table} row {row_counts[table]} has {len(row)} fields; expected {expected}"
                )
    return len(tables), len(row_counts), total_rows


def load_registry(path: Path = DEFAULT_SCHEMA) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SqlContentError(f"cannot read SQL content registry {path}: {exc}") from exc
    if value.get("format") != "darkeden-sql-schema" or value.get("version") != 1:
        raise SqlContentError("unsupported SQL content registry format/version")
    return value


def export_seed(sql_path: Path, schema_path: Path, output: Path,
                userinfo_sql_path: Path | None = None, overwrite: bool = False) -> tuple[int, int]:
    raw = sql_path.read_text(encoding="utf-8")
    schema = parse_schema(raw)
    schema["seed_sha256"] = hashlib.sha256(sql_path.read_bytes()).hexdigest()
    if userinfo_sql_path:
        userinfo_sql = userinfo_sql_path.read_text(encoding="utf-8")
        userinfo = parse_schema(userinfo_sql, "USERINFO")
        schema["databases"] = {
            "DARKEDEN": {"table_count": len(schema["tables"]), "table_names": sorted(schema["tables"])},
            "USERINFO": {"table_count": len(userinfo["tables"]), "tables": userinfo["tables"]},
        }
        schema["userinfo_seed_sha256"] = hashlib.sha256(userinfo_sql_path.read_bytes()).hexdigest()
        for table in userinfo["tables"].values():
            table.update({"ownership": "account_or_persistent_data", "deployable": False,
                          "runtime_loading": "USERINFO account schema; excluded from static definition deployment"})
    else:
        schema["databases"] = {"DARKEDEN": {"table_count": len(schema["tables"]),
                                              "table_names": sorted(schema["tables"])}}
    runtime = {
        "MonsterInfo": "startup manager; MonsterInfoManager reads this static table",
        "NPC": "loaded by NPCManager when zones load; zone/NPCID is the verified composite identity",
        "ZoneInfo": "zone/group configuration and per-zone MonsterList at runtime",
        "ZoneGroupInfo": "startup ZoneGroupManager; ordered zone membership comes from ZoneInfo",
        "RegenZonePosition": "startup RegenZoneManager",
        "SkillDomainInfo": "startup SkillDomainInfoManager",
        "SkillTreeInfo": "legacy table read by SkillParentInfoManager; manager initialization is commented out",
        "SkillBalance": "startup SkillInfoManager reads skill definitions; unique Type key",
        "ItemRewardInfo": "quest reward definitions read by simple/event quest managers; RewardID PK",
        "ItemMineInfo": "startup ItemMineInfoManager reads mine-trade item definitions; ID PK",
        "PetTypeInfo": "startup PetTypeInfoManager reads pet definitions; PetType PK",
        "PetFoodInfo": "item-info manager reads pet food definitions; ItemType PK",
        "PetEnchantOptionRatioInfo": "pet enchantment option ratios; OptionType PK",
        "Script": "startup ScriptManager reads dynamic NPC dialogue; ScriptID PK",
        "MiniGameQuestInfo": "per-NPC quest definition read by EventQuestInfoManager; QuestID PK",
        "EventQuestLootingInfo": "startup EventQuestLootingManager reads event loot rules; ID PK",
        "EventQuestRewardInfo": "event quest reward definitions read by EventQuestRewardManager; RewardID PK",
        "SlayerWeaponRewardInfo": "quest reward definitions read by quest reward managers; RewardID PK",
        "QuestItemInfo": "startup item-info manager reads quest item definitions; ItemType PK",
        "MonsterKillQuestInfo": "quest managers query definition rows by NPC/QuestID",
        "GatherItemQuestInfo": "quest definition table; runtime relationship needs further validation",
        "MeetNPCQuestInfo": "quest definition table; seed has no INSERT and runtime reads are present",
    }
    classes = {}
    for name in schema["tables"]:
        if name == "SkillTreeInfo":
            ownership, deployable = "dormant_definition", True
        elif name in DEPLOYABLE_TABLES:
            ownership, deployable = "static_definition", True
        elif name in SOURCE_ONLY_TABLES:
            ownership, deployable = "definition_unresolved", False
        elif name.endswith("Log") or name.endswith("History") or name in {"Player", "Slayer", "Vampire", "Ousters", "GuildMember", "GuildInfo", "ARObject"}:
            ownership, deployable = "persistent_or_telemetry", False
        elif name.endswith("Save") or name.startswith("Effect"):
            ownership, deployable = "persistent_or_runtime_state", False
        elif name.endswith("_bak") or name.endswith("_copy") or name.endswith("_bak"):
            ownership, deployable = "legacy_or_dormant_unresolved", False
        else:
            ownership, deployable = "unclassified_preserved", False
        schema["tables"][name].update({"ownership": ownership, "deployable": deployable,
                                       "runtime_loading": runtime.get(name, "not yet traced")})
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    schema_path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output.mkdir(parents=True, exist_ok=True)
    export_tables = sorted(DEPLOYABLE_TABLES | SOURCE_ONLY_TABLES)
    collisions = [output / f"{name}.json" for name in export_tables if (output / f"{name}.json").exists()]
    if collisions and not overwrite:
        raise SqlContentError(f"refusing to overwrite {len(collisions)} existing source file(s); choose a new --output or pass --overwrite")
    exported = row_count = 0
    for table in export_tables:
        meta = schema["tables"].get(table)
        if meta is None:
            continue
        rows = parse_seed_rows(raw, table)
        columns = [item["name"] for item in meta["columns"]]
        if any(len(row) != len(columns) for row in rows):
            raise SqlContentError(f"{table}: seed row does not match {len(columns)} schema columns")
        records = [dict(zip(columns, row)) for row in rows]
        upsert_key = meta["primary_key"] or next((idx["columns"] for idx in meta["indexes"] if idx["unique"]), [])
        doc = {"format": "darkeden-sql-table", "version": 1, "database": "DARKEDEN",
               "table": table, "primary_key": meta["primary_key"], "deployable": meta["deployable"],
               "upsert_key": upsert_key, "seed_sha256": schema["seed_sha256"],
               "columns": columns, "rows": records, "delete": []}
        (output / f"{table}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        exported += 1
        row_count += len(rows)
    return exported, row_count


def _sql_value(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, dict) and set(value) == {"$decimal"}:
        text = value["$decimal"]
        if not re.fullmatch(r"[-+]?(?:[0-9]+\.[0-9]*|[0-9]*\.[0-9]+)(?:[eE][-+]?[0-9]+)?", text):
            raise SqlContentError(f"invalid decimal {text!r}")
        return text
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("\0", "\\0").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t").replace("'", "\\'") + "'"
    raise SqlContentError(f"unsupported JSON SQL value {value!r}")


def _validate_column_value(table: str, column: dict[str, str], value: Any, row_index: int) -> None:
    name, definition = column["name"], column["definition"]
    prefix = f"{table} row {row_index} column {name}"
    if value is None:
        if "NOT NULL" in definition.upper():
            raise SqlContentError(f"{prefix}: NULL is not allowed")
        return
    kind = definition.split("(", 1)[0].split()[0].lower()
    if kind in {"tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year", "bit"}:
        if not isinstance(value, int) or isinstance(value, bool):
            raise SqlContentError(f"{prefix}: expected an integer")
        bits = {"tinyint": 8, "smallint": 16, "mediumint": 24, "int": 32,
                "integer": 32, "bigint": 64, "year": 16, "bit": 64}[kind]
        unsigned = "UNSIGNED" in definition.upper()
        minimum, maximum = (0, (1 << bits) - 1) if unsigned else (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
        if not minimum <= value <= maximum:
            raise SqlContentError(f"{prefix}: {value} is outside {kind}{' unsigned' if unsigned else ''} range")
    elif kind in {"decimal", "numeric", "float", "double", "real"}:
        if not (isinstance(value, dict) and set(value) == {"$decimal"}) and not isinstance(value, (int, float)):
            raise SqlContentError(f"{prefix}: expected a number")
    elif kind in {"char", "varchar", "tinytext", "text", "mediumtext", "longtext", "enum", "set", "date", "datetime", "timestamp", "time"}:
        if not isinstance(value, str):
            raise SqlContentError(f"{prefix}: expected text")
        length = re.match(r"[^()]+\((\d+)\)", definition)
        if length and kind in {"char", "varchar"} and len(value) > int(length.group(1)):
            raise SqlContentError(f"{prefix}: text length {len(value)} exceeds {kind}({length.group(1)})")
    elif kind in {"blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary"}:
        raise SqlContentError(f"{prefix}: binary columns are not supported by the JSON source codec")


def _seed_content_fingerprints(seed_path: Path) -> set[str]:
    """Return byte-exact and newline-canonical fingerprints for a seed dump.

    Git may check this UTF-8 SQL file out with LF or CRLF endings on different
    platforms. Source documents keep the fingerprint they were exported
    against; accepting the canonical text hash avoids forcing a rebase for a
    line-ending-only change while still detecting any SQL content change.
    """
    raw = seed_path.read_bytes()
    hashes = {hashlib.sha256(raw).hexdigest()}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return hashes
    canonical = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    hashes.add(hashlib.sha256(canonical).hexdigest())
    return hashes


def compile_sources(source: Path, registry_path: Path, output: Path,
                    baseline_seed: Path = DEFAULT_SEED,
                    allow_deletions: bool = False,
                    tables: set[str] | None = None) -> tuple[int, int]:
    registry = load_registry(registry_path)
    schema_tables = registry["tables"]
    seed_sql = baseline_seed.read_text(encoding="utf-8-sig")
    baseline_fingerprints = _seed_content_fingerprints(baseline_seed)
    docs = sorted(path for path in source.glob("*.json")
                  if tables is None or path.stem in tables)
    if not docs:
        raise SqlContentError(f"no SQL table source JSON files in {source}")
    compiled: list[str] = []
    row_total = 0
    deployed_tables = 0
    for path in docs:
        doc = json.loads(path.read_text(encoding="utf-8"))
        additions = doc.get("format") == "darkeden-sql-additions"
        if (not additions and doc.get("format") != "darkeden-sql-table") or doc.get("version") != 1:
            raise SqlContentError(f"{path}: unsupported source format/version")
        table = doc.get("table")
        if path.stem != table or table not in schema_tables:
            raise SqlContentError(f"{path}: table does not match a known schema table")
        meta = schema_tables[table]
        pk = meta.get("primary_key", [])
        upsert_key = pk or next((idx["columns"] for idx in meta.get("indexes", []) if idx["unique"]), [])
        if doc.get("primary_key") != pk:
            raise SqlContentError(f"{table}: source primary key does not match the registered schema")
        if doc.get("upsert_key") != upsert_key:
            raise SqlContentError(f"{table}: source upsert identity does not match a registered unique key")
        if additions and doc.get("seed_sha256") not in baseline_fingerprints:
            actual = parse_schema(seed_sql)["tables"].get(table, {})
            if any(actual.get(field) != meta.get(field) for field in ("columns", "primary_key", "indexes", "engine")):
                raise SqlContentError(f"{table}: foundation schema differs from the registered schema")
        elif doc.get("seed_sha256") not in baseline_fingerprints:
            raise SqlContentError(f"{table}: source baseline hash differs from {baseline_seed}; re-export/rebase before compiling")
        can_deploy = table in DEPLOYABLE_TABLES and bool(doc.get("deployable")) and bool(meta.get("deployable"))
        if can_deploy and not upsert_key:
            raise SqlContentError(f"{table}: a matching primary or unique key is required for safe incremental updates")
        if can_deploy and str(meta.get("engine", "")).lower() != "innodb":
            raise SqlContentError(f"{table}: transactional deployment requires InnoDB; engine is {meta.get('engine')!r}")
        columns = [col["name"] for col in meta["columns"]]
        if doc.get("columns") != columns:
            raise SqlContentError(f"{table}: source columns do not match registered schema order")
        seen = set()
        for index, row in enumerate(doc.get("rows", [])):
            if not isinstance(row, dict) or set(row) != set(columns):
                raise SqlContentError(f"{table} row {index}: fields must exactly match schema columns")
            for column in meta["columns"]:
                _validate_column_value(table, column, row[column["name"]], index)
            identity = tuple(row[name] for name in upsert_key)
            if any(value is None for value in identity):
                raise SqlContentError(f"{table} row {index}: upsert identity cannot be NULL")
            if upsert_key and identity in seen:
                raise SqlContentError(f"{table}: duplicate upsert identity {identity!r}")
            if upsert_key:
                seen.add(identity)
        requested_deletes = doc.get("delete", [])
        if not isinstance(requested_deletes, list):
            raise SqlContentError(f"{table}: delete must be a list of exact key arrays")
        if requested_deletes and not can_deploy:
            raise SqlContentError(f"{table}: deletion is restricted to allowlisted deployable definitions")
        delete_identities = []
        for index, identity in enumerate(requested_deletes):
            if not isinstance(identity, list) or len(identity) != len(upsert_key):
                raise SqlContentError(f"{table} delete {index}: expected {len(upsert_key)} key values")
            for key_column, value in zip(upsert_key, identity):
                column_meta = next(col for col in meta["columns"] if col["name"] == key_column)
                _validate_column_value(table, column_meta, value, f"delete {index}")
            key = tuple(identity)
            if any(value is None for value in key):
                raise SqlContentError(f"{table} delete {index}: deletion identity cannot be NULL")
            if key in seen:
                raise SqlContentError(f"{table}: identity {key!r} cannot be both present and deleted")
            if key in delete_identities:
                raise SqlContentError(f"{table}: duplicate explicit deletion identity {key!r}")
            delete_identities.append(key)
        # Keep source-only structures in the authoring set, but never emit
        # deployment statements for tables without established safe identities.
        if not can_deploy:
            if additions:
                raise SqlContentError(f"{table}: project additions require a deployable table")
            if doc.get("deployable") or meta.get("deployable"):
                raise SqlContentError(f"{table}: source-only table cannot be marked deployable")
            continue
        deployed_tables += 1
        seed_records = [dict(zip(columns, values)) for values in parse_seed_rows(seed_sql, table)]
        baseline_by_key = {tuple(row[name] for name in upsert_key): row for row in seed_records}
        source_by_key = {tuple(row[name] for name in upsert_key): row for row in doc.get("rows", [])}
        if additions and requested_deletes:
            raise SqlContentError(f"{table}: project additions require a deployable table and cannot delete rows")
        collisions = source_by_key.keys() & baseline_by_key.keys()
        if additions and table == "ZoneInfo":
            collisions -= {(int(z),) for z in doc.get("override_zone_ids", [])}
        if additions and collisions:
            raise SqlContentError(f"{table}: project additions claim existing seed identities {sorted(collisions, key=repr)!r}")
        removed = [] if additions else sorted(set(baseline_by_key) - set(source_by_key), key=repr)
        all_deletes = sorted(set(removed) | set(delete_identities), key=repr)
        if all_deletes and not allow_deletions:
            raise SqlContentError(f"{table}: {len(all_deletes)} rows are marked for deletion; pass --allow-deletions after review")
        changed = [row for row in doc.get("rows", [])
                   if baseline_by_key.get(tuple(row[name] for name in upsert_key)) != row]
        # Only new or changed rows become DML. Untouched seed rows remain untouched.
        for row in changed:
            values = ", ".join(
                _sql_value(compile_legacy_dialogue(row[name])
                           if table == "Script" and name in {"Subject", "Content"}
                           and isinstance(row[name], str) else row[name])
                for name in columns)
            compiled.append(f"INSERT INTO `{table}` ({', '.join(f'`{name}`' for name in columns)}) VALUES ({values})\n"
                            f"ON DUPLICATE KEY UPDATE " + ", ".join(f"`{name}`=VALUES(`{name}`)" for name in columns if name not in upsert_key) + ";")
            row_total += 1
        # Missing baseline identities are destructive. Generate exact-key
        # deletes only after an explicit compiler opt-in; table eligibility is
        # still controlled by the static-definition allowlist above.
        for identity in all_deletes:
            predicate = " AND ".join(f"`{name}`={_sql_value(value)}"
                                     for name, value in zip(upsert_key, identity))
            compiled.append(f"DELETE FROM `{table}` WHERE {predicate};")
            row_total += 1
    output.parent.mkdir(parents=True, exist_ok=True)
    deletion_note = ("-- Explicit deletion mode: exact-key DELETE statements are included.\n"
                     if allow_deletions else "-- Upserts only; no DELETE, TRUNCATE, or DDL is generated.\n")
    header = ("-- Generated by content_tools sql-compile. Review and back up before deployment.\n"
              "-- Only allowlisted static definitions are eligible for DML.\n" + deletion_note
              + "SET NAMES utf8;\nSTART TRANSACTION;\n")
    output.write_text(header + "\n".join(compiled) + "\nCOMMIT;\n", encoding="utf-8")
    return deployed_tables, row_total


def validate_sources(source: Path, registry_path: Path, baseline_seed: Path = DEFAULT_SEED,
                     allow_deletions: bool = False,
                     tables: set[str] | None = None) -> tuple[int, int]:
    with __import__("tempfile").TemporaryDirectory(prefix="darkeden-sql-validate-") as temp:
        return compile_sources(source, registry_path, Path(temp) / "content.sql", baseline_seed,
                               allow_deletions=allow_deletions, tables=tables)


def verify_seed_roundtrip(sql_path: Path, source: Path, registry_path: Path) -> tuple[int, int]:
    """Compare editable records with both seed fixtures and compiled SQL tuples."""
    registry = load_registry(registry_path)
    raw = sql_path.read_text(encoding="utf-8")
    source_docs = {json.loads(path.read_text(encoding="utf-8"))["table"]: json.loads(path.read_text(encoding="utf-8"))
                   for path in sorted(source.glob("*.json"))}
    fixture_rows = 0
    for table, doc in source_docs.items():
        names = doc["columns"]
        seed_rows = [dict(zip(names, row)) for row in parse_seed_rows(raw, table)]
        key_columns = doc["upsert_key"]
        seed_by_key = {tuple(row[name] for name in key_columns): row for row in seed_rows}
        authored_by_key = {tuple(row[name] for name in key_columns): row for row in doc.get("rows", [])}
        if any(authored_by_key.get(key) != row for key, row in seed_by_key.items()):
            raise SqlContentError(f"{table}: an original seeded identity is missing or changed")
        if len(authored_by_key) != len(doc.get("rows", [])):
            raise SqlContentError(f"{table}: editable rows contain duplicate upsert identities")
        fixture_rows += len(seed_rows)
    with __import__("tempfile").TemporaryDirectory(prefix="darkeden-sql-roundtrip-") as temp:
        compiled_path = Path(temp) / "compiled.sql"
        compile_sources(source, registry_path, compiled_path, sql_path)
        compiled_sql = compiled_path.read_text(encoding="utf-8")
        compiled_rows = 0
        for table, doc in source_docs.items():
            meta = registry["tables"][table]
            deployable = table in DEPLOYABLE_TABLES and doc.get("deployable") and meta.get("deployable")
            if not deployable:
                continue
            names = doc["columns"]
            actual = [dict(zip(names, row)) for row in parse_seed_rows(compiled_sql, table)]
            original = [dict(zip(names, row)) for row in parse_seed_rows(raw, table)]
            by_key = {tuple(row[name] for name in doc["upsert_key"]): row for row in original}
            expected = [row for row in doc["rows"] if by_key.get(tuple(row[name] for name in doc["upsert_key"])) != row]
            if table == "Script":
                expected = [
                    {name: compile_legacy_dialogue(value)
                     if name in {"Subject", "Content"} and isinstance(value, str)
                     else value for name, value in row.items()}
                    for row in expected
                ]
            if actual != expected:
                raise SqlContentError(f"{table}: generated incremental SQL differs semantically from source changes")
            compiled_rows += len(actual)
    return len(source_docs), fixture_rows + compiled_rows
