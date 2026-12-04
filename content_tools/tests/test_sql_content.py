import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_tools.catalog import _rows as parse_catalog_seed_rows
from content_tools.sql_verify import (DatabaseIdentityError, TableCountMismatch,
                                      compare_table_counts, parse_database_identity)
from content_tools.sql_content import (DEPLOYABLE_TABLES, SqlContentError, compile_sources,
                                      parse_schema, parse_seed_rows, verify_database_seed,
                                      verify_seed_roundtrip, parse_literal_insert_rows, validate_sources)


class SqlContentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.seed = self.root / "seed.sql"
        self.seed.write_text(
            "CREATE TABLE `MonsterInfo` (\n"
            "  `MType` int(11) NOT NULL,\n"
            "  `Name` varchar(30) NOT NULL DEFAULT '',\n"
            "  PRIMARY KEY (`MType`)\n"
            ") ENGINE=InnoDB DEFAULT CHARSET=latin1;\n"
            "INSERT INTO `MonsterInfo` VALUES (1,'Alpha');\n"
            "CREATE TABLE `Player` (`ID` int(11) NOT NULL, PRIMARY KEY (`ID`)) ENGINE=InnoDB;\n"
            "INSERT INTO `Player` VALUES (1);\n",
            encoding="utf-8")
        self.seed_hash = hashlib.sha256(self.seed.read_bytes()).hexdigest()
        self.schema = parse_schema(self.seed.read_text(encoding="utf-8"))
        self.schema["tables"]["MonsterInfo"]["deployable"] = True
        self.schema["tables"]["Player"]["deployable"] = False
        self.schema_path = self.root / "schema.json"
        self.schema_path.write_text(json.dumps(self.schema), encoding="utf-8")
        self.source = self.root / "source"
        self.source.mkdir()
        self.doc = {"format": "darkeden-sql-table", "version": 1, "database": "DARKEDEN",
                    "table": "MonsterInfo", "primary_key": ["MType"], "upsert_key": ["MType"],
                    "deployable": True, "seed_sha256": self.seed_hash,
                    "columns": ["MType", "Name"], "rows": [{"MType": 1, "Name": "Alpha"}]}
        self.write_doc("MonsterInfo", self.doc)

    def test_literal_sql_reader_extracts_guarded_inserts_and_concat_text(self):
        sql = ("INSERT INTO NPC (Name, NPCID, ZoneID) SELECT 'Guide', 4, 9 "
               "WHERE NOT EXISTS (SELECT 1 FROM NPC);\n"
               "INSERT INTO Triggers (TriggerID, Actions) VALUES (1, "
               "CONCAT('ActionType : SetPosition', CHAR(10), 'ZoneID : 9', CHAR(10), 'X : 5'));")
        rows = parse_literal_insert_rows(sql)
        self.assertEqual({"table": "NPC", "Name": "Guide", "NPCID": 4, "ZoneID": 9}, rows[0])
        self.assertEqual("ActionType : SetPosition\nZoneID : 9\nX : 5", rows[1]["Actions"])

    def tearDown(self):
        self.temp.cleanup()

    def write_doc(self, name, doc):
        (self.source / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")

    def test_unchanged_seed_compiles_to_no_updates(self):
        out = self.root / "definitions.sql"
        tables, rows = compile_sources(self.source, self.schema_path, out, self.seed)
        self.assertEqual((tables, rows), (1, 0))
        self.assertNotIn("INSERT INTO", out.read_text(encoding="utf-8"))

    def test_project_additions_do_not_imply_removal_or_allow_seed_replacement(self):
        doc = dict(self.doc, format="darkeden-sql-additions", rows=[{"MType": 2, "Name": "Beta"}])
        self.write_doc("MonsterInfo", doc)
        out = self.root / "update.sql"
        self.assertEqual((1, 1), compile_sources(self.source, self.schema_path, out, self.seed))
        self.assertEqual([[2, "Beta"]], parse_seed_rows(out.read_text(), "MonsterInfo"))
        doc["rows"][0]["MType"] = 1
        self.write_doc("MonsterInfo", doc)
        with self.assertRaisesRegex(SqlContentError, "existing seed identities"):
            compile_sources(self.source, self.schema_path, out, self.seed)
        doc.update(rows=[], delete=[[1]])
        self.write_doc("MonsterInfo", doc)
        with self.assertRaisesRegex(SqlContentError, "cannot delete"):
            compile_sources(self.source, self.schema_path, out, self.seed, allow_deletions=True)

    def test_selected_table_validation_skips_unrelated_source_documents(self):
        # Map overlays need only a few definitions; malformed unrelated source
        # tables must not block opening a map or force a full project compile.
        self.write_doc("Player", {"not": "a supported SQL source"})
        self.assertEqual((1, 0), validate_sources(self.source, self.schema_path,
                                                  self.seed, tables={"MonsterInfo"}))

    def test_windows_crlf_seed_matches_lf_source_without_rebasing(self):
        windows_seed = self.root / "seed-windows.sql"
        windows_seed.write_bytes(self.seed.read_bytes().replace(b"\n", b"\r\n"))
        out = self.root / "windows-definitions.sql"
        self.assertEqual((1, 0), compile_sources(self.source, self.schema_path, out, windows_seed))
        self.assertNotIn("INSERT INTO", out.read_text(encoding="utf-8"))

    def test_newline_normalization_does_not_accept_changed_seed_content(self):
        changed_seed = self.root / "changed-windows.sql"
        changed_seed.write_bytes(self.seed.read_bytes().replace(b"Alpha", b"Beta").replace(b"\n", b"\r\n"))
        with self.assertRaisesRegex(SqlContentError, "source baseline hash differs"):
            compile_sources(self.source, self.schema_path, self.root / "changed.sql", changed_seed)

    def test_seed_statement_boundary_ignores_semicolons_in_script_text(self):
        sql = ("INSERT INTO `Script` VALUES (1,'owner','hello; there','it\\'s; fine'),"
               "(2,'owner','double quote','it''s; fine');")
        self.assertEqual(parse_seed_rows(sql, "Script"), [
            [1, "owner", "hello; there", "it's; fine"],
            [2, "owner", "double quote", "it's; fine"],
        ])

    def test_complete_seed_and_reported_records_parse_without_loss(self):
        repo = Path(__file__).resolve().parents[2]
        seed = repo / "initdb" / "DARKEDEN.sql"
        self.assertEqual(verify_database_seed(seed), (374, 234, 65397))

        raw = seed.read_text(encoding="utf-8")
        castle_rows = parse_seed_rows(raw, "CastleSymbolObject")
        self.assertEqual(len(castle_rows[1516]), 13)
        self.assertEqual(len(list(parse_catalog_seed_rows(raw, "CastleSymbolObject"))[1516]), 13)

        coat_rows = parse_seed_rows(raw, "CoatInfo")
        coat_source = json.loads((repo / "content" / "src" / "sql" / "CoatInfo.json").read_text(encoding="utf-8"))
        self.assertEqual(len(coat_rows), len(coat_source["rows"]))
        self.assertEqual([dict(zip(coat_source["columns"], row)) for row in coat_rows], coat_source["rows"])
        self.assertEqual(len(list(parse_catalog_seed_rows(raw, "CoatInfo"))), len(coat_source["rows"]))

    def test_seed_count_comparison_uses_exact_mixed_case_keys_not_order_or_locale(self):
        expected = "ARInfo\t15\nARObject\t7\nAbnormalList\t2\nAdvancementClassEXPInfo\t4\n"
        actual = "AbnormalList\t2\nAdvancementClassEXPInfo\t4\nARObject\t7\nARInfo\t15\n"
        for locale_name in ("C", "C.UTF-8"):
            with self.subTest(locale=locale_name), patch.dict(os.environ, {"LC_ALL": locale_name}):
                compare_table_counts(expected, actual)

    def test_seed_count_comparison_rejects_missing_additional_case_changed_and_wrong_counts(self):
        expected = "ARInfo\t15\nAbnormalList\t2\n"
        with self.assertRaisesRegex(TableCountMismatch, "missing tables"):
            compare_table_counts(expected, "abnormalList\t2\n")
        with self.assertRaisesRegex(TableCountMismatch, "additional tables: 'arinfo'"):
            compare_table_counts(expected, "AbnormalList\t2\narinfo\t15\n")
        with self.assertRaisesRegex(TableCountMismatch, "row-count mismatches: 'ARInfo' expected 15, got 16"):
            compare_table_counts(expected, "AbnormalList\t2\nARInfo\t16\n")
        with self.assertRaisesRegex(TableCountMismatch, "duplicate table name"):
            compare_table_counts(expected, "ARInfo\t15\nARInfo\t15\nAbnormalList\t2\n")

    def test_database_identity_parses_separate_mysql_batch_columns(self):
        self.assertEqual(
            parse_database_identity("DARKEDEN\t47603b6b4e0d\t5.7.44\n"),
            ("DARKEDEN", "47603b6b4e0d", "5.7.44"),
        )

    def test_database_identity_rejects_mysql_escaped_tabs_inside_one_field(self):
        # CONCAT(..., CHAR(9), ...) is escaped by mysql -B as literal backslash-t.
        with self.assertRaisesRegex(DatabaseIdentityError, "exactly three"):
            parse_database_identity(r"DARKEDEN\t47603b6b4e0d\t5.7.44")
        for malformed in ("DARKEDEN\t\t5.7.44", "DARKEDEN\thost", "USERINFO\thost\t5.7.44",
                          "DARKEDEN\thost\t5.7.44\textra"):
            with self.subTest(value=malformed), self.assertRaises(DatabaseIdentityError):
                parse_database_identity(malformed)

    def test_edit_compiles_to_only_keyed_upsert(self):
        edited = json.loads(json.dumps(self.doc))
        edited["rows"][0]["Name"] = "Alpha II"
        self.write_doc("MonsterInfo", edited)
        out = self.root / "definitions.sql"
        self.assertEqual(compile_sources(self.source, self.schema_path, out, self.seed), (1, 1))
        sql = out.read_text(encoding="utf-8")
        self.assertEqual(parse_seed_rows(sql, "MonsterInfo"), [[1, "Alpha II"]])
        second = self.root / "definitions-again.sql"
        compile_sources(self.source, self.schema_path, second, self.seed)
        self.assertEqual(out.read_bytes(), second.read_bytes())
        executable = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
        for forbidden in ("DELETE ", "TRUNCATE", "DROP TABLE", "CREATE TABLE"):
            self.assertNotIn(forbidden, executable.upper())

    def test_duplicate_keys_and_deletions_require_explicit_opt_in(self):
        duplicate = json.loads(json.dumps(self.doc))
        duplicate["rows"].append(dict(duplicate["rows"][0]))
        self.write_doc("MonsterInfo", duplicate)
        with self.assertRaisesRegex(SqlContentError, "duplicate upsert identity"):
            compile_sources(self.source, self.schema_path, self.root / "out.sql", self.seed)
        self.write_doc("MonsterInfo", self.doc)
        deleted = json.loads(json.dumps(self.doc))
        deleted["rows"] = []
        self.write_doc("MonsterInfo", deleted)
        with self.assertRaisesRegex(SqlContentError, "marked for deletion"):
            compile_sources(self.source, self.schema_path, self.root / "out.sql", self.seed)
        self.assertEqual(compile_sources(self.source, self.schema_path,
                                         self.root / "deletions.sql", self.seed,
                                         allow_deletions=True), (1, 1))
        sql = (self.root / "deletions.sql").read_text(encoding="utf-8")
        self.assertIn("DELETE FROM `MonsterInfo` WHERE `MType`=1;", sql)
        self.assertIn("Explicit deletion mode", sql)

    def test_player_data_cannot_be_deployed(self):
        player_meta = self.schema["tables"]["Player"]
        player = {"format": "darkeden-sql-table", "version": 1, "database": "DARKEDEN",
                  "table": "Player", "primary_key": ["ID"], "upsert_key": ["ID"],
                  "deployable": False, "seed_sha256": self.seed_hash,
                  "columns": ["ID"], "rows": [{"ID": 1}]}
        self.write_doc("Player", player)
        out = self.root / "out.sql"
        compile_sources(self.source, self.schema_path, out, self.seed)
        self.assertNotIn("INSERT INTO `Player`", out.read_text(encoding="utf-8"))

    def test_explicit_deletion_can_target_non_seed_content(self):
        edited = json.loads(json.dumps(self.doc))
        edited["delete"] = [[99]]
        self.write_doc("MonsterInfo", edited)
        with self.assertRaisesRegex(SqlContentError, "pass --allow-deletions"):
            compile_sources(self.source, self.schema_path, self.root / "out.sql", self.seed)
        out = self.root / "deletions.sql"
        self.assertEqual(compile_sources(self.source, self.schema_path, out, self.seed,
                                         allow_deletions=True), (1, 1))
        self.assertIn("DELETE FROM `MonsterInfo` WHERE `MType`=99;",
                      out.read_text(encoding="utf-8"))

    def test_checked_in_seed_round_trips(self):
        repo = Path(__file__).resolve().parents[2]
        tables, rows = verify_seed_roundtrip(
            repo / "initdb" / "DARKEDEN.sql",
            repo / "content" / "src" / "sql",
            repo / "content" / "schema" / "sql-content-tables.json")
        self.assertEqual(tables, 83)
        self.assertGreater(rows, 3000)


if __name__ == "__main__":
    unittest.main()
