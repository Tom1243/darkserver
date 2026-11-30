# SQL game-definition authoring foundation

This is a build-time authoring path for the MySQL definitions shipped in the
server seed. The tools read SQL files and JSON sources, then write a reviewable
SQL script to a staging path. They do not connect to a database.

## What the repository contains

`initdb/DARKEDEN.sql` declares 374 tables. `initdb/USERINFO.sql` declares seven
account and point tables. The full schema inventory is in
`schema/sql-content-tables.json`, including columns, primary keys, secondary
indexes, engines, ownership assessment, and loader notes. Many relationships
are implicit: the seed declares no foreign keys. The ownership assessment is
deliberately conservative. Explicitly reviewed definition tables are marked
static; names alone do not establish the role of the remaining tables, which
stay preserved as unresolved or unclassified inventory.

The server uses both startup and gameplay reads. For example,
`ObjectManager.cpp` initializes item, monster, zone, skill, and other managers
during server startup. Zone groups are queried to assign zones to server
groups; `NPCManager` reads NPC rows as a zone loads; `MonsterManager` reads the
zone's raw `MonsterList` and `EventMonsterList`; and quest managers query
quest-definition rows. Several managers use `MAX(id)` or sequence tables when
allocating runtime entities. The authoring compiler does not allocate IDs: it
preserves source IDs and keys, including the stored values of auto-increment
columns. The SQL schema contains no general foreign-key constraints, so a
successful SQL compile does not prove every game-level reference is valid.

Account, character, inventory, guild, log, save, event-state, and other runtime
tables are not in the deployment allowlist. `USERINFO` is inventory-only. The
generated script has only explicit `INSERT ... ON DUPLICATE KEY UPDATE`
statements for changed or new rows from allowlisted `DARKEDEN` definitions. It
does not delete rows absent from source. A source deletion is rejected and must
be handled as a separately reviewed migration. Unchanged seed rows are omitted
from generated output, so routine content updates do not rewrite the full
definition set or touch player state.

Known configuration tables include `WorldDBInfo`, `WorldInfo`,
`GameServerGroupInfo`, `GameServerInfo`, `ClientVersion`, and `AttrInfo`; they
remain inventoried but outside the definition deployment allowlist because
they configure server/world operation. Backup/copy tables such as `*_bak` and
`*_copy` remain present as legacy candidates. These examples do not claim that
every table in either family has been exhaustively classified.

## Editable sources and coverage

`src/sql/<Table>.json` keeps the SQL table's column names and ordering; each
record is a named-field object. Record order is retained. This generic record
representation fits the relational source better than inventing a new uniform
game-object model. The seed export currently includes 71 tables and 3,368 rows,
including empty definition tables so authors can add their first rows:

- 55 item/equipment definition tables mapped from the existing treasure
  `ItemClass` registry, plus `ItemClass`, `OptionInfo`, option defaults, and
  grade ratios.
- `MonsterInfo`.
- `ZoneInfo`, `ZoneGroupInfo`, `RegenZonePosition`, `PKZoneInfo`, and
  `MasterLairInfo`.
- `SkillDomainInfo`.
- The three simple quest definition tables: `MonsterKillQuestInfo`,
  `GatherItemQuestInfo`, and `MeetNPCQuestInfo`.
- `NPC` and `SkillTreeInfo` are retained as source-only. Neither table has a
  database primary or unique key, so safe idempotent upserts cannot be
  generated from their actual schema.
- The 55 item tables are the families mapped by the existing treasure
  `ItemClass` infrastructure. Other special/event item tables remain in the
  schema inventory until their runtime ownership and identities are traced.

`SkillBalance` is present in the full schema and is read by `SkillInfo`, but is
not exported to deployment sources yet. The seed contains a 31-character
`Name` in a declared `varchar(30)` column (Type 395). The compiler enforces
declared lengths and will not hide this inconsistency. Verify how the supported
MySQL server stored this row before bringing that table into authored output.

Some seed tables use a primary key; `SkillBalance` illustrates that a unique
index can also establish identity. The compiler accepts a declared primary
key, or otherwise a declared unique key, and rejects duplicate/NULL identities.
It validates column shape, nullability, integer ranges, decimal literals, and
text length before producing SQL. Current editable rows round-trip semantically
against the original SQL seed and compiled SQL output. Existing IDs and source
ordering are retained; the tool never invents replacement IDs.

## Relationships and resources

Keep using `content_tools.resources` and the existing resource catalog rather
than creating a parallel relationship graph. It already links zone groups,
zone map filenames, monster spawn records, monster treasure resources, quest
targets/rewards, NPC assignments, and dialogue owners where source/runtime
evidence supports them. Exact joins are marked verified; ambiguous or missing
references remain unresolved. `ZoneInfo.MonsterList` and
`ZoneInfo.EventMonsterList` retain their original raw text in editable JSON;
the resource catalog parses the runtime tuple syntax and validates those
relationships. Map and client sprite links are not promoted beyond the
catalog's current evidence status.

Pass `--sql-source content/src/sql` to overlay validated authored table rows
onto the seed-backed resource graph after an intentional content change. The
catalog records a digest of those JSON sources and rebuilds the item labels,
definition entities, and dependencies from the edited rows. Review its
dependency diff. Do not describe a relationship as verified if the catalog
marks it inferred or unresolved.

## Workflow

From the repository root:

```bash
# Rebuild the all-table schema inventory and initial editable seed sources.
# Existing JSON files are protected; use a new --output directory or explicitly
# pass --overwrite only when you intend to replace those sources.
python3 -m content_tools sql-export-seed --output /tmp/darkeden-sql-seed-sources

# To replace the repository's checked-in JSON with untouched seed copies, use
# this explicit destructive option only when that is what you intend:
# python3 -m content_tools sql-export-seed --overwrite

# Validate authored rows and report how many differ from the seed baseline.
python3 -m content_tools sql-validate

# Generate deterministic, changed-row-only SQL under build/ (ignored by Git).
python3 -m content_tools sql-compile

# Verify untouched authoring sources against the original seed and SQL output.
# This fixture check is expected to report differences after authoring edits.
python3 -m content_tools sql-verify-seed

# Verify the existing graph and its evidence-tagged dependencies.
python3 -m content_tools resource-catalog --sql-source content/src/sql \
  --output build/content/resource-catalog.json.gz
python3 -m content_tools verify-resource-catalog --catalog build/content/resource-catalog.json.gz
```

For a real edited deployment, review the JSON diff, run `sql-validate`, compile
to a staging file, and inspect every generated statement. Execute only against
an isolated test database after a separate approval and backup. The Tower
verification for this milestone must remain offline: do not apply the generated
SQL to Tower's running database. No live deployment, new gameplay test, or
custom-content validation is included in this foundation.

## Tower offline verification

With the committed checkout, Tower can run:

```bash
python3 -m unittest discover -s content_tools/tests -v
python3 -m content_tools sql-validate
python3 -m content_tools sql-compile --output /tmp/darkeden-definitions.sql
python3 -m content_tools sql-verify-seed
```

The baseline `sql-compile` produces a transaction with no data statements,
because all sources match the seed. To check a proposed edit, edit a copied
source tree and compile that directory to a separate temporary file. Report
the generated SQL hash and row count; do not execute it on the live Tower DB.

## Open work

- Map every `DARKEDEN` table to startup-loaded definitions, gameplay queries,
  persistent state, configuration, or dormant/legacy status using loader and
  write-path evidence. The all-table inventory intentionally leaves unresolved
  ownership visible.
- Resolve the `SkillBalance` seed length inconsistency and add its values and
  verified `Type` identity to the authoring path.
- Decide a safe source identity for `NPC` (runtime loads by zone and avoids
  duplicate names in a zone, but the SQL schema has no unique constraint).
- Investigate whether `SkillTreeInfo` is intentionally dormant; its old loader
  call is commented out and the table has no primary key.
- Expand static authoring to other discovered configuration/quest/event tables
  and special item tables only after tracing their runtime use and stable
  keys. Current simple quest coverage does not include every event, XML, Lua,
  or mission representation.
- Add source-side relationship validation for changed definitions, reusing the
  evidence rules and exact/inferred/unresolved classifications in the resource
  catalog. Current catalog validation checks its graph; it does not yet gate
  every SQL source edit.
- Design a later isolated deployment protocol and prove rollback and update
  behavior on a disposable selfbuilt database. No practical custom-content
  milestone was started here.
