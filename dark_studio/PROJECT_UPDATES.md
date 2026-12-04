# Compile and export Project Mang

In Studio, choose **Project → Set clean client for compilation** and select the unmodified client folder containing Data. The installed client used for map previews can be a separate copy. Tools → Set server root selects the development source checkout containing the seed. The compiler checks the four client tables it needs and the server seed before producing an update.

1. Open Mang Hollow. Move MangKeeper to a clear tile, save his project properties, and save any map edits with Ctrl+S.
2. Choose **Project → Compile saved project**. Build output identifies the checkpoint and whether Studio reused it.
3. Choose **Project → Export compiled update**. Select a checkpoint and an output parent outside the installations. Sequence 0 exports loose files. A positive publication sequence also creates a ZIP under Updates. Assign a fresh sequence greater than earlier published updates.
4. For a manual install, copy the exported Client/Data over Data in a disposable development client. For a launcher-managed install, copy just the ZIP into the launcher's Updates directory. The launcher applies stock updates before the selected language. Its 2.1 manifest authenticates payload consistency through SHA-256. It does not enforce Studio's checkpoint dependencies. Install predecessors in order.

The first Mang package contains six complete client resources, five complete server data files and two SQL migrations. A placement-only edit changes the server trigger. A terrain edit changes the client MAP. Redeploy from the matching base or earlier configuration recorded in update.json. Choose a new export parent to export the same checkpoint a second time.

## Tower development deployment

Use an isolated selfbuilt stack with the maintained, already-built server image. The existing dedicated server guide gives the native identity preflight and database recovery steps in sections 2 and 7 of content/projects/project-mang/TOWER_DEPLOYMENT.md. Check the identities before applying any SQL. Stop if a claimed ID belongs to unrelated content. Keep the previous package and its image tag.

From the selfbuilt repository root, set PKG to the transferred folder containing update.json, Client and Server. The following commands assume the same authored project table sources as the Windows build. The deploy helper checks the regenerated SQL against the export. Run the block in Bash with the Docker development stack available.

```bash
set -euo pipefail
PKG=$(realpath "${PKG:?Set PKG to the transferred update folder}")
COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml)
python3 - "$PKG" <<'PY'
import hashlib, json, sys
from pathlib import Path
root = Path(sys.argv[1])
manifest = json.loads((root / "update.json").read_text())
if manifest["project"] != "project-mang":
    raise SystemExit("This deployment example expects the Mang update")
for name, expected in manifest["files"].items():
    if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Hash mismatch: {name}")
PY
stamp=$(date -u +%Y%m%dT%H%M%SZ)
prev="darkeden-selfbuilt:before-$stamp"
docker image tag darkeden-selfbuilt:local "$prev"
docker build -t "darkeden-selfbuilt:content-$stamp" -f - "$PKG/Server/data" <<EOF_IMAGE
FROM $prev
COPY . /home/darkeden/vs/data/
EOF_IMAGE
"${COMPOSE[@]}" stop game
standalone/sql-content-verify.sh target
umask 077
mkdir -p /mnt/user/appdata/darkeden-selfbuilt/checkpoints
backup="/mnt/user/appdata/darkeden-selfbuilt/checkpoints/before-$stamp.sql.gz"
standalone/sql-content-verify.sh checkpoint "$backup"
standalone/sql-content-verify.sh migrate "$backup"
sql="$PKG/Server/sql/01-definitions.sql"
standalone/sql-content-verify.sh deploy content/projects/project-mang/server/source/tables "$sql" "$(sha256sum "$sql" | cut -d' ' -f1)" "$backup"
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN < "$PKG/Server/sql/02-npcs.sql"
docker image tag "darkeden-selfbuilt:content-$stamp" darkeden-selfbuilt:local
"${COMPOSE[@]}" up -d --no-build --force-recreate game
"${COMPOSE[@]}" ps
```

This image build copies data onto the previous image and reuses the engine binaries. The database step updates game definitions. The package contains no account or player dump. On error, leave the game stopped and retain the backup and previous image. Reverting an image alone does not revert quest or NPC rows. Restoring a world checkpoint also rolls back player progress since that checkpoint. Before removing content in a persistent world, account for characters in the removed zone, active quests and inventory references. Automatic live rollback is outside this checkpoint.

## Baseline and coverage

Server content is pinned at 7d3d0e20c4a0dab376ebbb9b79054129b6040633, the direct parent of the first Mang commit. At the inspected Studio revision, data and initdb match the pin. The maintained engine includes the subsequent Treasure.cpp probability fix. Dockerfile.selfbuilt has a base-content target without the legacy Mang overlay. The final runtime target preserves existing installs. Engine and content compilation have independent stages.

The English 02 installer supplied fingerprints for 23 original files. All 23 were recoverable in the supplied installed Data archive. NPC.inf, NPCScript.inf and Help.inf also matched the independently supplied backups. Mang's historical NPC.inf reference matched English 07. The original and English tables have identical IDs, shops and portraits across all 109 entries. The new compiler extends the original and leaves English selection to the launcher. The remaining pre-Mang table references establish compatibility with this client. A complete vendor-content audit is still open. Run `python -m content_tools.baseline --client-root PATH` to inspect the recorded subset.

Of 35 server files listed by English Hotfix 04, 34 matched their pre-patch hashes in the inspected sources. EffectGDRLairClose.cpp matched the English replacement. Its original is recoverable at 0c7236cefa1248dbcf86b6955ea063f42bf5424a and matches the Hotfix 03 preimage. The engine still embeds those announcements. Selectable server localization remains pending.

The project compiler reads Mang's nine SQL additions from its own folder. Historical shared SQL snapshots and legacy deployment outputs remain for existing consumers. The Studio checkpoint supports saved placement and map edits. Other Studio records without a compiler binding cause compilation to stop. A later map project can pin an exact compiled predecessor and explicitly replace files by fingerprint. Startup selection, effective catalog switching, general new-project authoring and persistent-world rollback still need integration.
