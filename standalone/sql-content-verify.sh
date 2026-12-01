#!/usr/bin/env bash
# Guarded SQL content verification for the isolated darkeden-selfbuilt stack.
set -Eeuo pipefail
export LC_ALL=C

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml)
EXPECTED_VOLUME=darkeden_selfbuilt_world
DB_SERVICE=odk-mysql
FRESH_COMPOSE=()
FRESH_OVERRIDE=
FRESH_TMP=
FRESH_CLEANUP_DONE=false

die() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }
usage() {
  cat >&2 <<'EOF'
Usage:
  standalone/sql-content-verify.sh target
  standalone/sql-content-verify.sh checkpoint /mnt/user/appdata/darkeden-selfbuilt/checkpoints/name.sql.gz
  standalone/sql-content-verify.sh migrate CHECKPOINT.sql.gz
  standalone/sql-content-verify.sh deploy SOURCE_DIR SQL_FILE SHA256 CHECKPOINT.sql.gz [--allow-deletions]

Run only on Tower. The script pins project darkeden-selfbuilt, service odk-mysql,
and volume darkeden_selfbuilt_world. The game service must be stopped for all
write operations. Checkpoint and compile review are required before writes.
EOF
  exit 2
}

[[ -f standalone/.env.selfbuilt ]] || die "standalone/.env.selfbuilt is missing; copy the private Tower config into place first"

dc() { "${COMPOSE[@]}" "$@"; }
db_client() { dc exec -T "$DB_SERVICE" bash /opt/darkeden-admin sql "$@"; }
db_query() { db_client mysql --protocol=tcp -h127.0.0.1 -uelcastle -N -B -D DARKEDEN "$@"; }

cleanup_fresh() {
  [[ "$FRESH_CLEANUP_DONE" == false ]] || return 0
  FRESH_CLEANUP_DONE=true
  "${FRESH_COMPOSE[@]}" down -v >/dev/null 2>&1 || true
  rm -f "$FRESH_OVERRIDE"
  rm -rf "$FRESH_TMP"
}

target_guard() {
  local cid project service volume identity identity_fields_text
  local -a identity_fields
  cid=$(dc ps -q "$DB_SERVICE")
  [[ -n "$cid" ]] || die "selfbuilt database service is not running"
  project=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$cid")
  service=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.service" }}' "$cid")
  volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/mysql"}}{{.Name}}{{end}}{{end}}' "$cid")
  [[ "$project" == darkeden-selfbuilt ]] || die "database container belongs to Compose project '$project'"
  [[ "$service" == "$DB_SERVICE" ]] || die "unexpected database service label '$service'"
  [[ "$volume" == "$EXPECTED_VOLUME" ]] || die "database uses volume '$volume', expected '$EXPECTED_VOLUME'"
  identity=$(db_query -e 'SELECT DATABASE(), @@hostname, VERSION()')
  if ! identity_fields_text=$(python3 - "$identity" <<'PY'
import sys
from content_tools.sql_verify import DatabaseIdentityError, parse_database_identity
try:
    print("\n".join(parse_database_identity(sys.argv[1])))
except DatabaseIdentityError as exc:
    print(exc, file=sys.stderr)
    raise SystemExit(1)
PY
  ); then
    die "database identity check failed: $identity"
  fi
  mapfile -t identity_fields <<< "$identity_fields_text"
  ((${#identity_fields[@]} == 3)) || die "database identity check failed: $identity"
  printf 'TARGET OK: project=%s service=%s volume=%s database=%s\n' "$project" "$service" "$volume" "${identity_fields[0]}"
  printf 'SERVER: %s %s\n' "${identity_fields[1]}" "${identity_fields[2]}"
  printf '%s\n' "$cid"
}

require_game_stopped() {
  local game
  game=$(dc ps -q game)
  if [[ -n "$game" ]] && [[ $(docker inspect -f '{{.State.Running}}' "$game") == true ]]; then
    die "game service is running; stop only the selfbuilt game service before SQL verification writes"
  fi
}

check_checkpoint() {
  local dump=$1 manifest="${1}.manifest" sum volume
  [[ -f "$dump" && -f "$manifest" ]] || die "checkpoint or its manifest is missing: $dump"
  sum=$(sha256sum "$dump" | awk '{print $1}')
  grep -Fxq "sha256=$sum" "$manifest" || die "checkpoint hash does not match manifest"
  volume=$(awk -F= '$1=="volume" {print $2}' "$manifest")
  [[ "$volume" == "$EXPECTED_VOLUME" ]] || die "checkpoint was made for volume '$volume'"
  grep -Fxq 'database=DARKEDEN,USERINFO' "$manifest" || die "checkpoint does not include both game databases"
}

write_checkpoint() {
  local dump=$1 temporary
  target_guard >/dev/null
  require_game_stopped
  mkdir -p "$(dirname "$dump")"
  [[ ! -e "$dump" && ! -e "${dump}.manifest" ]] || die "refusing to overwrite existing checkpoint files"
  umask 077
  temporary=$(mktemp "${dump}.partial.XXXXXX")
  trap 'rm -f "$temporary"' RETURN
  db_client mysqldump --no-tablespaces --protocol=tcp -h127.0.0.1 -uelcastle \
    --single-transaction --hex-blob \
    --skip-comments --skip-dump-date --databases DARKEDEN USERINFO | gzip -n > "$temporary"
  mv "$temporary" "$dump"
  trap - RETURN
  chmod 600 "$dump"
  local sum bytes commit
  sum=$(sha256sum "$dump" | awk '{print $1}')
  bytes=$(wc -c < "$dump" | tr -d ' ')
  commit=$(git rev-parse HEAD)
  {
    printf 'format=darkeden-selfbuilt-sql-checkpoint-v1\n'
    printf 'created_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf 'commit=%s\nvolume=%s\ndatabase=DARKEDEN,USERINFO\nbytes=%s\nsha256=%s\n' \
      "$commit" "$EXPECTED_VOLUME" "$bytes" "$sum"
  } > "${dump}.manifest"
  chmod 600 "${dump}.manifest"
  printf 'CHECKPOINT: %s (%s bytes, sha256 %s)\n' "$dump" "$bytes" "$sum"
  printf 'MANIFEST: %s\n' "${dump}.manifest"
}

index_matches() {
  local table=$1 columns=$2
  db_query -e "SELECT COUNT(*) FROM (SELECT INDEX_NAME, NON_UNIQUE, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX SEPARATOR ',') AS cols FROM information_schema.STATISTICS WHERE TABLE_SCHEMA='DARKEDEN' AND TABLE_NAME='$table' GROUP BY INDEX_NAME, NON_UNIQUE) AS i WHERE i.NON_UNIQUE=0 AND i.cols='$columns'"
}

ensure_index() {
  local table=$1 name=$2 columns=$3 exists named
  named=$(db_query -e "SELECT CONCAT(NON_UNIQUE, ':', GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX SEPARATOR ',')) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA='DARKEDEN' AND TABLE_NAME='$table' AND INDEX_NAME='$name' GROUP BY INDEX_NAME, NON_UNIQUE")
  if [[ -n "$named" && "$named" != "0:$columns" ]]; then
    die "$table.$name exists with unexpected definition '$named'"
  fi
  exists=$(index_matches "$table" "$columns")
  if (( exists > 0 )); then
    printf 'INDEX OK: %s (%s) already present\n' "$table" "$columns"
    return
  fi
  printf 'ADDING INDEX: %s.%s (%s)\n' "$table" "$name" "$columns"
  db_query -e "ALTER TABLE \`$table\` ADD UNIQUE KEY \`$name\` ($(sed 's/,/`, `/g;s/^/`/;s/$/`/' <<< "$columns"))"
  [[ $(index_matches "$table" "$columns") -gt 0 ]] || die "$table index verification failed after ALTER"
}

migrate_indexes() {
  local checkpoint=$1 npc_dupes skill_dupes nullable
  target_guard >/dev/null
  require_game_stopped
  check_checkpoint "$checkpoint"
  npc_dupes=$(db_query -e 'SELECT COUNT(*) FROM (SELECT ZoneID,NPCID FROM NPC GROUP BY ZoneID,NPCID HAVING COUNT(*)>1) AS d')
  skill_dupes=$(db_query -e 'SELECT COUNT(*) FROM (SELECT SkillType,Parent FROM SkillTreeInfo GROUP BY SkillType,Parent HAVING COUNT(*)>1) AS d')
  if (( npc_dupes || skill_dupes )); then
    db_query -e 'SELECT ZoneID,NPCID,COUNT(*) AS duplicates FROM NPC GROUP BY ZoneID,NPCID HAVING COUNT(*)>1; SELECT SkillType,Parent,COUNT(*) AS duplicates FROM SkillTreeInfo GROUP BY SkillType,Parent HAVING COUNT(*)>1;'
    die "duplicate composite identities found; no migration changes were attempted"
  fi
  nullable=$(db_query -e "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='DARKEDEN' AND ((TABLE_NAME='NPC' AND COLUMN_NAME IN ('ZoneID','NPCID') AND IS_NULLABLE<>'NO') OR (TABLE_NAME='SkillTreeInfo' AND COLUMN_NAME IN ('SkillType','Parent') AND IS_NULLABLE<>'NO'))")
  (( nullable == 0 )) || die "identity columns are nullable or missing; migration stopped"
  ensure_index NPC NPC_content_u1 ZoneID,NPCID
  ensure_index SkillTreeInfo SkillTreeInfo_content_u1 SkillType,Parent
  printf 'MIGRATION OK: both keyed identities are present; safe to rerun after partial completion.\n'
}

unrelated_snapshot() {
  local output=$1
  mapfile -t tables < <(python3 - <<'PY'
from content_tools.sql_content import DEPLOYABLE_TABLES
for table in sorted(DEPLOYABLE_TABLES):
    print(table)
PY
  )
  local ignores=()
  local table
  for table in "${tables[@]}"; do ignores+=("--ignore-table=DARKEDEN.$table"); done
  db_client mysqldump --no-tablespaces --protocol=tcp -h127.0.0.1 -uelcastle \
    --single-transaction --skip-comments --skip-dump-date --skip-add-locks \
    --skip-extended-insert --order-by-primary "${ignores[@]}" \
    --databases DARKEDEN USERINFO | sha256sum | awk '{print $1}' > "$output"
}

deploy_sql() {
  local source=$1 sql_file=$2 expected=$3 checkpoint=$4 allow=${5:-}
  target_guard >/dev/null
  require_game_stopped
  check_checkpoint "$checkpoint"
  [[ -f "$sql_file" ]] || die "reviewed SQL file not found: $sql_file"
  [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die "expected SHA256 must be 64 lowercase hex characters"
  local actual tmp before after
  actual=$(sha256sum "$sql_file" | awk '{print $1}')
  [[ "$actual" == "$expected" ]] || die "reviewed SQL hash mismatch (actual $actual)"
  tmp=$(mktemp)
  before=$(mktemp)
  after=$(mktemp)
  trap 'rm -f "$tmp" "$before" "$after"' RETURN
  local compile=(python3 -m content_tools sql-compile --source "$source" --output "$tmp")
  if [[ "$allow" == --allow-deletions ]]; then compile+=(--allow-deletions); fi
  "${compile[@]}"
  cmp -s "$tmp" "$sql_file" || die "reviewed SQL is not byte-identical to deterministic compiler output"
  local validation=(python3 -m content_tools sql-validate --source "$source")
  if [[ "$allow" == --allow-deletions ]]; then validation+=(--allow-deletions); fi
  "${validation[@]}" >/dev/null
  # Content deployment needs both composite keys even when this source does not
  # currently include NPC or SkillTreeInfo rows.
  [[ $(index_matches NPC ZoneID,NPCID) -gt 0 ]] || die "NPC composite key migration is incomplete"
  [[ $(index_matches SkillTreeInfo SkillType,Parent) -gt 0 ]] || die "SkillTreeInfo composite key migration is incomplete"
  unrelated_snapshot "$before"
  printf 'APPLYING: %s (sha256 %s)\n' "$sql_file" "$actual"
  db_client mysql --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN < "$sql_file"
  unrelated_snapshot "$after"
  if ! cmp -s "$before" "$after"; then
    printf 'BEFORE: '; cat "$before"
    printf 'AFTER:  '; cat "$after"
    die "unrelated DARKEDEN definitions or USERINFO/persistent data changed"
  fi
  printf 'DEPLOYMENT OK: unrelated definitions and USERINFO data are byte-stable under dump comparison.\n'
}

fresh_init_check() {
  local stamp project volume
  stamp=$(date -u +%Y%m%d%H%M%S)-$$
  project="darkeden-sqlfresh-$stamp"
  volume="${project}-world"
  FRESH_OVERRIDE=$(mktemp)
  FRESH_TMP=$(mktemp -d)
  FRESH_CLEANUP_DONE=false
  cat > "$FRESH_OVERRIDE" <<EOF
volumes:
  selfbuilt_world:
    name: $volume
EOF
  FRESH_COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p "$project" -f standalone/compose.selfbuilt.yaml -f "$FRESH_OVERRIDE")
  # EXIT handles die/errexit paths too; RETURN only runs on a normal function
  # return and previously left the disposable MySQL container behind on errors.
  trap cleanup_fresh EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  "${FRESH_COMPOSE[@]}" up -d --wait "$DB_SERVICE"
  local cid label mounted
  cid=$("${FRESH_COMPOSE[@]}" ps -q "$DB_SERVICE")
  label=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$cid")
  mounted=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/mysql"}}{{.Name}}{{end}}{{end}}' "$cid")
  [[ "$label" == "$project" && "$mounted" == "$volume" ]] || die "fresh-init container/volume identity mismatch"
  printf 'FRESH TARGET: project=%s volume=%s\n' "$label" "$mounted"
  # Use the same credential-extracting helper mounted into this service.
  python3 - "$FRESH_TMP/expected.tsv" "$FRESH_TMP/query.sql" <<'PY'
import sys
from pathlib import Path
from content_tools.sql_content import DEFAULT_SEED, parse_schema, parse_seed_rows
raw = DEFAULT_SEED.read_text(encoding="utf-8")
tables = parse_schema(raw)["tables"]
counts = {name: len(parse_seed_rows(raw, name)) for name in tables}
Path(sys.argv[1]).write_text("".join(f"{name}\t{counts[name]}\n" for name in sorted(tables)), encoding="utf-8")
queries = [f"SELECT '{name}', COUNT(*) FROM DARKEDEN.`{name}`" for name in sorted(tables)]
Path(sys.argv[2]).write_text(" UNION ALL\n".join(queries) + ";\n", encoding="utf-8")
PY
  "${FRESH_COMPOSE[@]}" exec -T "$DB_SERVICE" bash /opt/darkeden-admin sql mysql \
    --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -N -B < "$FRESH_TMP/query.sql" > "$FRESH_TMP/actual.tsv"
  python3 - "$FRESH_TMP/expected.tsv" "$FRESH_TMP/actual.tsv" <<'PY'
import sys
from pathlib import Path
from content_tools.sql_verify import TableCountMismatch, compare_table_counts
try:
    compare_table_counts(Path(sys.argv[1]).read_text(encoding="utf-8"),
                         Path(sys.argv[2]).read_text(encoding="utf-8"))
except TableCountMismatch as exc:
    print(f"FRESH SEED COUNT MISMATCH: {exc}", file=sys.stderr)
    raise SystemExit(1)
PY
  local table_count populated row_count
  read -r table_count populated row_count < <(python3 - "$FRESH_TMP/expected.tsv" <<'PY'
import sys
rows = [line.rstrip("\n").split("\t") for line in open(sys.argv[1], encoding="utf-8")]
print(len(rows), sum(int(count) > 0 for _, count in rows), sum(int(count) for _, count in rows))
PY
  )
  [[ "$table_count" == 374 && "$populated" == 234 && "$row_count" == 65397 ]] || die "repository seed totals changed: $table_count/$populated/$row_count"
  printf 'FRESH INIT OK: %s tables, %s populated, %s data rows match the SQL seed exactly.\n' "$table_count" "$populated" "$row_count"
  cleanup_fresh
  trap - EXIT INT TERM
}

case "${1:-}" in
  target)
    [[ $# == 1 ]] || usage
    target_guard
    ;;
  checkpoint)
    [[ $# == 2 ]] || usage
    target_guard
    write_checkpoint "$2"
    ;;
  migrate)
    [[ $# == 2 ]] || usage
    target_guard >/dev/null
    migrate_indexes "$2"
    ;;
  deploy)
    [[ $# == 5 || $# == 6 ]] || usage
    [[ $# == 5 || "$6" == --allow-deletions ]] || usage
    deploy_sql "$2" "$3" "$4" "$5" "${6:-}"
    ;;
  fresh-init-check)
    [[ $# == 1 ]] || usage
    fresh_init_check
    ;;
  *) usage ;;
esac
