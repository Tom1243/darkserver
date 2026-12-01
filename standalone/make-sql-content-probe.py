#!/usr/bin/env python3
"""Generate disposable, seed-relative MonsterInfo deployment fixtures."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from content_tools.sql_content import (
    DEFAULT_SCHEMA,
    DEFAULT_SEED,
    DEFAULT_SOURCE,
    compile_sources,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--new-id", required=True, type=int,
                        help="unused MonsterInfo.MType selected from live MAX(MType)+1")
    parser.add_argument("--target-id", type=int, default=4,
                        help="existing seed row to update (default: 4 / Dead Body)")
    args = parser.parse_args()
    if args.new_id < 1 or args.new_id > 2147483647:
        parser.error("--new-id must fit signed MySQL int and be positive")

    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        parser.error(f"refusing to overwrite non-empty output directory {output}")
    output.mkdir(parents=True, exist_ok=True)
    base_doc = json.loads((DEFAULT_SOURCE / "MonsterInfo.json").read_text(encoding="utf-8"))
    if any(row["MType"] == args.new_id for row in base_doc["rows"]):
        parser.error(f"new ID {args.new_id} already appears in seed source")
    try:
        original = next(row for row in base_doc["rows"] if row["MType"] == args.target_id)
    except StopIteration:
        parser.error(f"target ID {args.target_id} is absent from seed source")
    if not isinstance(original.get("EName"), str):
        parser.error("probe requires MonsterInfo.EName text")

    updated = json.loads(json.dumps(base_doc))
    target = next(row for row in updated["rows"] if row["MType"] == args.target_id)
    target_name = original["EName"] + "-SQLCHK"
    if len(target_name) > 30:
        parser.error("target EName is too long for the verification marker")
    target["EName"] = target_name
    inserted = json.loads(json.dumps(original))
    inserted["MType"] = args.new_id
    inserted["EName"] = f"SQLVERIFY{args.new_id}"
    updated["rows"].append(inserted)

    work = output / "upsert-source"
    work.mkdir()
    (work / "MonsterInfo.json").write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    upsert_sql = output / "probe-upsert.sql"
    compile_sources(work, DEFAULT_SCHEMA, upsert_sql, DEFAULT_SEED)

    deletion = json.loads(json.dumps(updated))
    deletion["rows"] = [row for row in deletion["rows"] if row["MType"] != args.new_id]
    deletion["delete"] = [[args.new_id]]
    delete_source = output / "delete-source"
    delete_source.mkdir()
    (delete_source / "MonsterInfo.json").write_text(json.dumps(deletion, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    delete_sql = output / "probe-delete.sql"
    compile_sources(delete_source, DEFAULT_SCHEMA, delete_sql, DEFAULT_SEED, allow_deletions=True)

    rollback = json.loads(json.dumps(updated))
    rollback_target = next(row for row in rollback["rows"] if row["MType"] == args.target_id)
    rollback_target["EName"] = original["EName"] + "-ROLLBACK"
    rollback_probe = next(row for row in rollback["rows"] if row["MType"] == args.new_id)
    rollback_probe["EName"] += "-ROLLBACK"
    rollback_source = output / "rollback-source"
    rollback_source.mkdir()
    (rollback_source / "MonsterInfo.json").write_text(json.dumps(rollback, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rollback_sql = output / "probe-rollback-failure.sql"
    compile_sources(rollback_source, DEFAULT_SCHEMA, rollback_sql, DEFAULT_SEED)
    compiled = rollback_sql.read_text(encoding="utf-8")
    if not compiled.endswith("COMMIT;\n"):
        parser.error("compiler output did not end in COMMIT")
    compiled = compiled[:-len("COMMIT;\n")]
    compiled += "INSERT INTO `__darkeden_sql_probe_missing_table__` (`id`) VALUES (1);\nROLLBACK;\n"
    rollback_sql.write_text(compiled, encoding="utf-8")

    manifest = {
        "format": "darkeden-sql-content-probe-v1",
        "table": "MonsterInfo",
        "target_id": args.target_id,
        "original_ename": original["EName"],
        "updated_ename": target_name,
        "rollback_ename": rollback_target["EName"],
        "probe_id": args.new_id,
        "probe_ename": inserted["EName"],
    }
    (output / "probe.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Probe artifacts: {output}")
    print(f"Existing key {args.target_id}: {original['EName']!r} -> {target_name!r}")
    print(f"Temporary key {args.new_id}: {inserted['EName']!r}")
    print("Files: probe-upsert.sql, probe-delete.sql, probe-rollback-failure.sql, probe.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
