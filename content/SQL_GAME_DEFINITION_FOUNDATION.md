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
generated script has explicit `INSERT ... ON DUPLICATE KEY UPDATE` statements
for changed or new rows from allowlisted `DARKEDEN` definitions. All
allowlisted tables use InnoDB, and output is wrapped in a transaction. Absent
rows are preserved by default. Intentional removals can be listed as exact key
tuples in a source table's `delete` array and compiled with `--allow-deletions`;
removals from the seed baseline also require the flag. Only allowlisted static
tables can generate exact-key deletes. Persistent player and account tables
cannot enter that path. Unchanged seed rows are omitted from generated output.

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
game-object model. The seed export currently includes 83 tables and 7,046 rows,
including empty definition tables so authors can add their first rows:

- 55 item/equipment definition tables mapped from the existing treasure
  `ItemClass` registry, plus `ItemClass`, `OptionInfo`, option defaults, and
  grade ratios.
- Additional runtime-backed definitions: `ItemMineInfo`, `ItemRewardInfo`,
  `PetTypeInfo`, `PetFoodInfo`, and `PetEnchantOptionRatioInfo`. These have
  declared primary keys. `UniqueItemInfo.CurrentNumber` is mutable runtime
  stock, so that mixed config/state table remains protected from deployment.
- `QuestItemInfo`, a separate item class definition table not in the 55-class
  treasure mapping; its runtime item-info manager loads it at startup.
- `MonsterInfo`.
- `ZoneInfo`, `ZoneGroupInfo`, `RegenZonePosition`, `PKZoneInfo`, and
  `MasterLairInfo`.
- `SkillDomainInfo` and `SkillBalance`.
- The three simple quest definition tables: `MonsterKillQuestInfo`,
  `GatherItemQuestInfo`, and `MeetNPCQuestInfo`.
- Additional keyed quest/event definitions: `MiniGameQuestInfo`,
  `EventQuestLootingInfo`, `EventQuestRewardInfo`, and
  `SlayerWeaponRewardInfo`. Runtime reads are present in the quest managers.
  `EventQuestRewardSchedule.Count`, player quest advances/saves, and event
  status tables remain protected because they contain mutable runtime state.
- `Script`, the server's startup-loaded dynamic dialogue table, keyed by its
  declared `ScriptID` primary key. The SQL tuple reader now correctly handles
  semicolons inside quoted dialogue text.
- `NPC` uses `(ZoneID,NPCID)` as its verified composite identity: runtime loads
  rows per zone and the seed has no duplicate pairs. `SkillTreeInfo` uses
  `(SkillType,Parent)` and retains multiple parents per skill. The checked-in
  seed now declares unique indexes for both pairs. `SkillTreeInfo`'s manager
  exists, but startup initialization is commented out; it is deployable while
  remaining dormant in the current startup path.
- The 55 item tables are the families mapped by the existing treasure
  `ItemClass` infrastructure. Other special/event item tables remain in the
  schema inventory until their runtime ownership and identities are traced.

`SkillBalance.Type` already has a unique index and is the runtime loader's
identity. Type 395's exact English `Name` is `Big Rockfall (Asteroid Bomber)`,
30 characters, matching `varchar(30)`. The earlier apparent 31-character
overrun was a counting error; no truncation or schema change is needed. The
runtime copies this field into `std::string`. The source now includes the full
table with normal length validation.

`sql-verify-seed` also validates the complete `DARKEDEN.sql` dump, not only the
editable source subset: every parsed `INSERT` row must match its declared table
shape. The current seed has 374 tables, 234 populated tables, and 65,397 rows.

Some seed tables use a primary key; `SkillBalance`, `NPC`, and `SkillTreeInfo`
illustrate unique-index identities, including scoped/composite keys. The
compiler accepts a declared primary key, or otherwise a declared unique key,
and rejects duplicate/NULL identities.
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

NPC presentation (`NPCManager`) and triggers are loaded with the NPC's name;
`NPC::load()` asks `TriggerManager` for that same name. `NPCScript.inf` is a
separate client-side static dialogue table: the client transports a script ID
and subject/content index and looks up local strings. The server's `Script`
table is dynamic dialogue: `ScriptManager` loads `ScriptID`, `OwnerID`,
`Subject`, and `Content`, groups records by owner, and dynamic quest packets
carry inline text. The catalog verifies exact `Script.OwnerID` to `NPC.Name`
matches where present. Quest database rows are also queried by NPC name;
`MeetNPCQuestInfo.TargetNPCID` and `SecondNPCID` carry NPC IDs. These are
separate edges, not one universal dialogue identity. Quest XML/property
triggers can refer to server ScriptIDs and remain a separate authoring source.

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

# Use this flag only after reviewing exact source delete-key tuples.
python3 -m content_tools sql-validate --allow-deletions

# Generate deterministic, changed-row-only SQL under build/ (ignored by Git).
python3 -m content_tools sql-compile

# Intentional source removals use exact key tuples plus an explicit flag.
python3 -m content_tools sql-compile --allow-deletions \
  --output /tmp/darkeden-reviewed-deletions.sql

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
an isolated test database after backup. Older installed databases must first
receive the two unique-index additions in
`content/migrations/2026-11-static-definition-identities.sql`; clean installs
get them from the seed. Tower verification for this milestone remains offline.
No live deployment or practical custom-content validation is included.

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
`sql-verify-seed` should report all 374 tables and 65,397 full-seed rows, then
83 authored sources and 7,046 matching source/compiled records.

## Open work

- Continue mapping the remaining `DARKEDEN` tables with loader and write-path
  evidence. The inventory intentionally leaves many unresolved; event state,
  schedule, reward-record, and per-player quest tables must not be inferred as
  static from their names.
- Expand special item and event authoring only after distinguishing static
  definitions from mutable counters and runtime item-object tables. Additional
  verified definitions are now included. `UniqueItemInfo.CurrentNumber` stays
  protected runtime stock; `QuestItemObject` and similar instance tables are
  separate persistent/runtime data.
- If `SkillTreeInfo`'s manager is re-enabled, make its query order explicit
  (`SkillType, Parent`): the current grouping loop assumes consecutive rows,
  while its query has no `ORDER BY`.
- Client static dialogue is indexed through `NPCScript.inf`. Server `Script`
  rows are loaded by `ScriptManager` and supplied as dynamic quest dialogue.
  `Script.OwnerID` exactly matches NPC names in the catalog where present.
  Quest trigger property/XML files also reference server ScriptIDs and remain
  a separate authoring format to investigate.
- Source-side relationship validation still needs to gate deployment,
  including NPC dialogue/quest references and map/spawn links. The catalog
  carries verified, inferred, and unresolved edges, but does not yet validate
  each edited SQL source as a precondition to compilation.
- Verify index migration, transactional updates, and rollback on a disposable
  MySQL server. No MySQL server/client is available in this workspace, so this
  checkpoint verifies seed semantics and generated SQL offline only.
- No Tower DB was changed and practical custom-content validation was not
  started.
