# SQL definition verification on Tower

This workflow uses only the existing `darkeden-selfbuilt` Compose project and
its `darkeden_selfbuilt_world` volume. It leaves the production project and
volume untouched. The Codex workspace has no Docker daemon, so the database
steps below must run on Tower.

## Published checkout and offline checks

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
git fetch origin selfbuilt
git switch --detach <MILESTONE_COMMIT>
standalone/verify-publication.sh <MILESTONE_COMMIT>
python3 -m unittest discover -s content_tools/tests -v
python3 -m content_tools sql-verify-seed
python3 -m content_tools sql-validate
python3 -m content_tools sql-compile --output /tmp/darkeden-definitions.sql
```

The publication script checks `origin/selfbuilt` with `git ls-remote`, verifies
HEAD, then compares sizes and SHA-256 hashes for the seed, schema inventory,
and all editable SQL JSON files against the commit's Git objects. Expected:
49 tests pass; full seed 374 tables / 234 populated / 65,397 rows; all 83
sources and 7,046 records validate; baseline compile has zero DML.

## Combined server/client resource catalog comparison

This comparison uses the established Python 3.12.8 container image used by the
content-builder stage. It needs no host Python, server rebuild, database access,
or installed-client writes. The old catalog generator is checked out from the
pre-consolidation commit while both runs use the same Tower client source and
installed-client directories. Outputs go under a separate review directory.

Run on Tower from the published checkout after the consolidation commit is
available:

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
git fetch origin selfbuilt
git switch --detach <CONSOLIDATION_COMMIT>

BASELINE_COMMIT=cfa16781db6fbdb177de0a2f061aa42ffe96e362
BASELINE_DIR=/tmp/darkeden-catalog-before-$BASELINE_COMMIT
CLIENT_SOURCE=/mnt/user/appdata/darkeden-selfbuilt/darkclient
CLIENT_INSTALL=/mnt/user/appdata/darkeden-selfbuilt/DarkEden-Windows-x64/DARKEDEN/DARKEDEN
OUT=/mnt/user/appdata/darkeden-selfbuilt/catalog-review
mkdir -p "$OUT"
git worktree add --detach "$BASELINE_DIR" "$BASELINE_COMMIT"

# Confirm server resource inputs did not change between the two generators.
git diff --exit-code "$BASELINE_COMMIT" HEAD -- \
  initdb/DARKEDEN.sql data content/src/sql content/projects/project-mang/server/output

docker run --rm -v "$BASELINE_DIR:/workspace:ro" \
  -v "$CLIENT_SOURCE:/client-source:ro" -v "$CLIENT_INSTALL:/client-install:ro" \
  -v "$OUT:/out" -w /workspace python:3.12.8-slim-bookworm \
  python3 -m content_tools resource-catalog \
    --client-root /client-source --client-root /client-install \
    --sql-source content/src/sql --output /out/catalog-before.json.gz
docker run --rm -v "$BASELINE_DIR:/workspace:ro" -v "$OUT:/out" \
  -w /workspace python:3.12.8-slim-bookworm \
  python3 -m content_tools verify-resource-catalog --catalog /out/catalog-before.json.gz

docker run --rm -v "$PWD:/workspace:ro" \
  -v "$CLIENT_SOURCE:/client-source:ro" -v "$CLIENT_INSTALL:/client-install:ro" \
  -v "$OUT:/out" -w /workspace python:3.12.8-slim-bookworm \
  python3 -m content_tools resource-catalog \
    --client-root /client-source --client-root /client-install \
    --sql-source content/src/sql --output /out/catalog-after.json.gz
docker run --rm -v "$PWD:/workspace:ro" -v "$OUT:/out" \
  -w /workspace python:3.12.8-slim-bookworm \
  python3 -m content_tools verify-resource-catalog --catalog /out/catalog-after.json.gz
docker run --rm -v "$PWD:/workspace:ro" -v "$OUT:/out" \
  -w /workspace python:3.12.8-slim-bookworm \
  python3 -m content_tools compare-resource-catalogs \
    --before /out/catalog-before.json.gz --after /out/catalog-after.json.gz

sha256sum "$OUT/catalog-before.json.gz" "$OUT/catalog-after.json.gz"
git worktree remove "$BASELINE_DIR"
```

The comparator checks edge identity and full edge metadata (`status`,
`condition`, `evidence`, and `occurrences`) plus endpoint `kind`, `source`, and
`record_id` provenance. It reports added and removed edges separately and does
not treat a removed edge as a resolution. Existing unresolved rows are matched
by source/reference/field. A vanished unresolved row is called resolved only
when a verified edge from the same source now points to an entity whose ID,
record ID, or source exactly matches the old reference; otherwise it is
reported as disappeared without proof. Reason changes on a persistent row are
reported as reclassifications. Review the printed rows, not only their counts.

The checked-in generator's default server tree and `content/src/sql` are
compared across the two commits by the `git diff --exit-code` guard. The client
source and installed client are the same read-only Tower directories in both
runs. The baseline cannot contain the newly added record-level client
relationships, so increased resolution in those specific relationship
families is expected; any other input difference should be investigated before
attributing graph changes to the consolidation. Aggregate totals are useful
context but are not a pass criterion.

## Fresh seed initialization

```bash
standalone/sql-content-verify.sh fresh-init-check
```

This starts only MySQL under a unique temporary Compose project and volume,
compares every actual table row count with the checked-in seed, then removes
only that temporary project/volume, including when verification exits with an
error or receives an interrupt. Expected: 374 tables, 234 populated,
65,397 rows match. It does not use either permanent database volume.

If a temporary project was left behind by an older verifier version, inspect
its Compose labels before removing anything:

```bash
docker ps -a --filter 'label=com.docker.compose.project' \
  --format 'table {{.ID}}\t{{.Names}}\t{{.Label "com.docker.compose.project"}}'
docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }} {{range .Mounts}}{{if eq .Destination "/var/lib/mysql"}}{{.Name}}{{end}}{{end}}' <container-id>
```

Only for a confirmed `darkeden-sqlfresh-*` project with its matching
`darkeden-sqlfresh-*-world` volume, remove that exact container and volume:

```bash
docker rm -f <confirmed-container-id>
docker volume rm <confirmed-temporary-volume>
```

### MySQL stale bind-mount recovery

If the existing selfbuilt MySQL container reports
`/opt/darkeden-admin: Stale file handle` after a Git update, recreate only that
service. This keeps its named database volume and does not recreate the game
service or production stack:

```bash
docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt \
  -f standalone/compose.selfbuilt.yaml up -d --force-recreate --no-deps odk-mysql
standalone/sql-content-verify.sh target
```

Do not add `down -v`; it would remove the persistent selfbuilt database volume.

## Target identity and recovery checkpoint

Stop only the selfbuilt game service, leaving its database running:

```bash
docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt \
  -f standalone/compose.selfbuilt.yaml stop game
standalone/sql-content-verify.sh target
```

Expected identity is project `darkeden-selfbuilt`, service `odk-mysql`, volume
`darkeden_selfbuilt_world`, database `DARKEDEN`. Any mismatch exits before
writes. Create a private mode-600 dump of both `DARKEDEN` and `USERINFO`:

```bash
umask 077
mkdir -p /mnt/user/appdata/darkeden-selfbuilt/checkpoints
CHECKPOINT="/mnt/user/appdata/darkeden-selfbuilt/checkpoints/sql-authoring-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
standalone/sql-content-verify.sh checkpoint "$CHECKPOINT"
sha256sum "$CHECKPOINT"
cat "${CHECKPOINT}.manifest"
```

The dump contains private account/character records; do not commit or share it.
The checkpoint and deployment fingerprint helpers pass `--no-tablespaces` to
`mysqldump`, avoiding the MySQL 5.7 PROCESS-privilege warning without changing
the captured table data.
To restore, keep the game stopped, rerun `target`, verify the sidecar SHA-256,
then replay only to the selfbuilt container:

```bash
EXPECTED_SHA=$(awk -F= '$1=="sha256" {print $2}' "${CHECKPOINT}.manifest")
printf '%s  %s\n' "$EXPECTED_SHA" "$CHECKPOINT" | sha256sum -c -
gzip -dc "$CHECKPOINT" | docker compose --env-file standalone/.env.selfbuilt \
  -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml exec -T odk-mysql \
  bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle
```

Restore replaces both database schemas' tables and is deliberately manual.

## Migration: duplicate, partial, repeat-safe

```bash
standalone/sql-content-verify.sh migrate "$CHECKPOINT"
standalone/sql-content-verify.sh migrate "$CHECKPOINT"
```

The helper stops before DDL if `(ZoneID,NPCID)` or `(SkillType,Parent)` has
any duplicates or nullable/missing identity fields. It adds a missing unique
index independently and accepts an already matching index. Since MySQL 5.7
commits each `ALTER TABLE` separately, rerunning after a partial failure adds
only the missing index. It never deletes or merges rows. Expected: both keys
present and second run no-op. `SkillTreeInfo` manager remains dormant.

## Generated deployment safeguards

Compile, inspect and hash the SQL, then deploy only the byte-identical
compiler output with a verified checkpoint. The game must stay stopped.
Before/after snapshots cover every non-allowlisted `DARKEDEN` table and every
`USERINFO` table.

```bash
python3 -m content_tools sql-compile --output /tmp/darkeden-definitions.sql
cat /tmp/darkeden-definitions.sql
SQL_SHA=$(sha256sum /tmp/darkeden-definitions.sql | awk '{print $1}')
standalone/sql-content-verify.sh deploy content/src/sql \
  /tmp/darkeden-definitions.sql "$SQL_SHA" "$CHECKPOINT"
```

For actual generated insert, update, deletion, repeat, and rollback coverage,
use the disposable probe fixture. Save the original target row first; restore
it and remove the probe row before restarting the server:

```bash
umask 077
PROBE_DIR=$(mktemp -d /tmp/darkeden-sql-probe.XXXXXX)
TARGET_ID=4
DB=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml exec -T odk-mysql)
"${DB[@]}" bash /opt/darkeden-admin sql mysqldump --no-tablespaces --protocol=tcp -h127.0.0.1 -uelcastle \
  --no-create-info --replace --skip-comments --skip-dump-date --skip-add-locks \
  --where="MType=$TARGET_ID" DARKEDEN MonsterInfo \
  > "/mnt/user/appdata/darkeden-selfbuilt/checkpoints/MonsterInfo-$TARGET_ID-before.sql"
NEW_ID=$("${DB[@]}" bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle \
  -D DARKEDEN -Nse 'SELECT COALESCE(MAX(MType),0)+1 FROM MonsterInfo')
python3 standalone/make-sql-content-probe.py --output "$PROBE_DIR" --new-id "$NEW_ID" --target-id "$TARGET_ID"
SQL_SHA=$(sha256sum "$PROBE_DIR/probe-upsert.sql" | awk '{print $1}')
standalone/sql-content-verify.sh deploy "$PROBE_DIR/upsert-source" \
  "$PROBE_DIR/probe-upsert.sql" "$SQL_SHA" "$CHECKPOINT"
standalone/sql-content-verify.sh deploy "$PROBE_DIR/upsert-source" \
  "$PROBE_DIR/probe-upsert.sql" "$SQL_SHA" "$CHECKPOINT"
```

The two deploys exercise update, insert, and repeat idempotence. Each must end
with `DEPLOYMENT OK`. The generated rollback file changes those same rows, then intentionally
inserts into a nonexistent table. Require an error, and verify the earlier
upserts were rolled back by checking the values still show `-SQLCHK` and
`SQLVERIFY<id>`:

```bash
set +e
"${DB[@]}" bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle \
  -D DARKEDEN < "$PROBE_DIR/probe-rollback-failure.sql"
ROLLBACK_STATUS=$?
set -e
test "$ROLLBACK_STATUS" -ne 0
"${DB[@]}" bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle \
  -D DARKEDEN -e "SELECT MType,EName FROM MonsterInfo WHERE MType IN ($TARGET_ID,$NEW_ID) ORDER BY MType"
```

Then deploy the exact-key delete twice and restore the saved row:

```bash
SQL_SHA=$(sha256sum "$PROBE_DIR/probe-delete.sql" | awk '{print $1}')
standalone/sql-content-verify.sh deploy "$PROBE_DIR/delete-source" \
  "$PROBE_DIR/probe-delete.sql" "$SQL_SHA" "$CHECKPOINT" --allow-deletions
standalone/sql-content-verify.sh deploy "$PROBE_DIR/delete-source" \
  "$PROBE_DIR/probe-delete.sql" "$SQL_SHA" "$CHECKPOINT" --allow-deletions
# Confirm the temporary key is absent, then restore the saved MType=4 row.
"${DB[@]}" bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle \
  -D DARKEDEN < "/mnt/user/appdata/darkeden-selfbuilt/checkpoints/MonsterInfo-$TARGET_ID-before.sql"
"${DB[@]}" bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle \
  -D DARKEDEN -e "DELETE FROM MonsterInfo WHERE MType=$NEW_ID; SELECT COUNT(*) AS must_be_zero FROM MonsterInfo WHERE MType=$NEW_ID"
```

## Runtime, ownership, and dialogue status

After restoring data, start selfbuilt `game` and inspect its startup logs. This
checks baseline loaders against the migrated indexes; it does not claim
practical custom gameplay validation. Catalog relationships already verify
exact `Script.OwnerID`/`NPC.Name` joins while keeping quest NPC IDs and
ScriptIDs distinct. Client static dialogue uses `NPCScript.inf` indexed by
script ID and subject/content index. Its installed binary and Tower file-def
binding are absent from this workspace, so string-level alignment remains
unresolved.

The inventory currently classifies 82 static tables, one dormant definition,
24 runtime-state tables, 20 persistent/telemetry tables, six legacy/dormant
candidates, and 241 `unclassified_preserved` tables. Those 241 remain outside
the authoring allowlist until loader and write-path evidence establishes
ownership. No practical custom-content milestone is included.

The verified Tower results and the precise remaining limitations are recorded
in [`SQL_AUTHORING_CHECKPOINT.md`](SQL_AUTHORING_CHECKPOINT.md).
