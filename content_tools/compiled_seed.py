"""Represent compiled project additions in the same native seed read by Studio."""
import re
from collections import defaultdict
from .sql_content import parse_literal_insert_rows, parse_schema, parse_seed_rows, _sql_value


def compose_seed(seed, sql_dir, output):
    grouped = defaultdict(list)
    for path in sorted(sql_dir.glob("*.sql")):
        sql = path.read_text(encoding="utf-8")
        rows = parse_literal_insert_rows(sql)
        if len(rows) != len(re.findall(r"(?im)^INSERT INTO ", sql)):
            raise ValueError(f"Cannot index all compiled definitions in {path.name}")
        for match in re.finditer(r"UPDATE Triggers SET Actions=0x([a-f0-9]+) WHERE TriggerID=(\d+);", sql):
            row, = [r for r in rows if r["table"] == "Triggers" and str(r["TriggerID"]) == match[2]]
            row["Actions"] = bytes.fromhex(match[1]).decode("ascii")
        for row in rows:
            grouped[row.pop("table")].append(row)
    if not grouped:
        return seed, []
    sql = seed.read_text(encoding="utf-8-sig")
    schema = parse_schema(sql)["tables"]
    preflight = []
    for table, rows in grouped.items():
        meta = schema[table]
        columns = [c["name"] for c in meta["columns"]]
        key = meta["primary_key"] or (["NPCID", "ZoneID"] if table == "NPC" else [])
        if not key or any(set(r) != set(columns) for r in rows):
            raise ValueError(f"Cannot compose incomplete or unkeyed {table} definitions")
        indices = [columns.index(k) for k in key]
        seen = {tuple(str(row[i]) for i in indices) for row in parse_seed_rows(sql, table)}
        values = []
        for row in rows:
            identity = tuple(str(row[k]) for k in key)
            if identity in seen:
                raise ValueError(f"Project definition collides with foundation: {table} {identity}")
            seen.add(identity)
            predicate = " AND ".join(f"{field}={_sql_value(row[field])}" for field in key)
            preflight.append(f"SELECT '{table}' FROM {table} WHERE {predicate} LIMIT 1;")
            values.append("(" + ",".join(_sql_value(row[k]) for k in columns) + ")")
        prefix = f"INSERT INTO `{table}` VALUES "
        match = re.search(re.escape(prefix.rstrip()) + r"\s*", sql)
        insertion = ",".join(values)
        if match:
            sql = sql[:match.end()] + insertion + "," + sql[match.end():]
        else:
            sql += "\n" + prefix + insertion + ";\n"
    output.write_text(sql, encoding="utf-8", newline="\n")
    return output, preflight
