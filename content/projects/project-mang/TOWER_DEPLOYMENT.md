# Project Mang Tower deployment and recovery

This runbook deploys only to the isolated `darkeden-selfbuilt` stack and its
`darkeden_selfbuilt_world` volume. It does not target the production Compose
project or its database. Keep the normal production deployment stopped only if
its game process owns the same client ports; never stop or modify its database.

## 1. Update and verify the published commit

Run on Tower from the selfbuilt checkout. Replace the value with the full
40-character commit printed after the push:

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
MANG_COMMIT=REPLACE_WITH_FULL_40_CHARACTER_COMMIT_SHA
git fetch origin selfbuilt
git switch --detach "$MANG_COMMIT"
standalone/verify-publication.sh "$MANG_COMMIT" \
  Dockerfile.selfbuilt \
  src/server/gameserver/Treasure.cpp \
  content/src/sql/ItemRewardInfo.json \
  content/src/sql/MonsterInfo.json \
  content/src/sql/MonsterKillQuestInfo.json \
  content/src/sql/Script.json \
  content/src/sql/ZoneInfo.json \
  content/projects/project-mang/SHA256SUMS \
  content/projects/project-mang/client/output/Data/Info/Creature.inf \
  content/projects/project-mang/client/output/Data/Info/NPC.inf \
  content/projects/project-mang/client/output/Data/Info/QuestInfo.inf \
  content/projects/project-mang/client/output/Data/Info/Zone.inf \
  content/projects/project-mang/client/output/Data/Map/MangHollow.map \
  content/projects/project-mang/client/output/Data/Map/MangHollow.mip \
  content/projects/project-mang/server/output/data/Mang.ousters.bin \
  content/projects/project-mang/server/output/data/Mang.slayer.bin \
  content/projects/project-mang/server/output/data/Mang.vampire.bin \
  content/projects/project-mang/server/output/data/manghollow.smp \
  content/projects/project-mang/server/output/data/manghollow.ssi \
  content/projects/project-mang/server/output/sql/project-mang-upserts.sql \
  content/projects/project-mang/server/output/sql/NPC.sql \
  content/projects/project-mang/server/output/sql/Triggers.sql \
  content/projects/project-mang/server/output/sql/project-mang-rollback.sql
standalone/verify-project-mang.sh
python3 -m unittest discover -s content_tools/tests -v
python3 -m content_tools sql-verify-seed
python3 -m content_tools sql-validate
```

`verify-project-mang.sh` rebuilds maps, client tables, treasure bins, and the
SQL file into a temporary directory, compares each byte-for-byte with the
published outputs, checks the 4,096 client/server collision cells, verifies the
SHA-256 manifest, and runs focused regression tests. The full test suite and
SQL checks above are also expected to pass before database writes.
To validate the actual installed client's directional frame dependency too,
pass its root (or `Data` directory) to the verifier:

```bash
standalone/verify-project-mang.sh \
  --client-root /mnt/user/appdata/darkeden-selfbuilt/DarkEden-Windows-x64/DARKEDEN/DARKEDEN
```

This checks that the MangKeeper `Creature.inf`/`CreatureSprite.inf` association
has a stand frame in the configured direction in the installed `Creature.cfpk`.

### Client-only correction when Mang SQL and server content are already deployed

The NPC client-table correction changes no SQL rows, server binaries, or map
resources. For an already-deployed Tower, fetch and validate the commit without
re-running SQL deployment, rebuilding C++, or restarting the game service:

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
MANG_FIX_COMMIT=REPLACE_WITH_PUBLISHED_FIX_COMMIT
git fetch origin selfbuilt
git switch --detach "$MANG_FIX_COMMIT"
standalone/verify-publication.sh "$MANG_FIX_COMMIT" \
  content/projects/project-mang/SHA256SUMS \
  content/projects/project-mang/client/output/Data/Info/Creature.inf \
  content/projects/project-mang/client/output/Data/Info/NPC.inf \
  content/projects/project-mang/client/output/Data/Info/QuestInfo.inf \
  content/projects/project-mang/client/output/Data/Info/Zone.inf \
  content/projects/project-mang/client/output/Data/Map/MangHollow.map \
  content/projects/project-mang/client/output/Data/Map/MangHollow.mip
standalone/verify-project-mang.sh
sha256sum content/projects/project-mang/client/output/Data/Info/Creature.inf
sha256sum content/projects/project-mang/client/output/Data/Info/NPC.inf
```

Install the corrected `Creature.inf` and new `NPC.inf` on Windows. Keep the
already deployed `QuestInfo.inf`, `Zone.inf`, `MangHollow.map`, and
`MangHollow.mip` in place. Back up the current `Creature.inf`, copy both
published files to `<DARKEDEN>\Data\Info\`, verify their hashes printed on
Tower, then restart the client before testing. `NPC.inf` adds the ID 8002
dialogue portrait association; it does not change the server or Mang's model.
If the NPC body is still absent, collect the targeted evidence listed in
[CLIENT_CRASH_TRIAGE.md](CLIENT_CRASH_TRIAGE.md).
No Tower database or running service changes are part of this correction.

### MangKeeper facing-direction correction when Project Mang is already deployed

Frame ID 42 has 166 stand frames at direction 1 and no stand frames at
direction 0. MangKeeper's initial trigger now uses direction 1. When the Mang
database rows are already deployed, only update TriggerID 16001; do not rerun
the Project Mang database deployment or rebuild C++. Stop and start the
selfbuilt game service so the NPC reloads its `AtFirst` trigger from MySQL.

From the selfbuilt checkout on Tower:

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml)
standalone/verify-project-mang.sh \
  --client-root /mnt/user/appdata/darkeden-selfbuilt/DarkEden-Windows-x64/DARKEDEN/DARKEDEN
"${COMPOSE[@]}" stop game
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -e \
  "UPDATE Triggers SET Actions=REPLACE(Actions,'Dir : 0','Dir : 1') WHERE TriggerID=16001 AND NPC='MangKeeper' AND Actions LIKE '%Dir : 0%'; SELECT TriggerID,NPC,Actions FROM Triggers WHERE TriggerID=16001 AND NPC='MangKeeper';"
"${COMPOSE[@]}" start game
"${COMPOSE[@]}" logs --tail=200 game
```

Confirm the query shows `Dir : 1`, then enter Mang Hollow and verify
MangKeeper renders and can be selected. The server container reads the trigger
on NPC initialization; restarting the selfbuilt game service is required.
To revert the diagnostic change, stop the game, replace `Dir : 1` with
`Dir : 0` for only TriggerID 16001/NPC `MangKeeper`, verify the row, then start
the game again. Direction 0 is known to render invisibly with the installed
frame pack, so keep direction 1 as the corrected value after testing.

### Cross-race dialogue correction when Project Mang is already deployed

MangKeeper must have `NPC.Race=4` (`NPC_RACE_UNKNOWN`, the server's neutral
NPC race). With Race 0, the server returns a legacy Vampire refusal bubble
from `SSStringPool` ID 33 (`STRID_ALERT_VAMPIRE`) and exits before evaluating
MangKeeper's `TalkedBy` trigger. Race 4 bypasses the faction refusal checks;
`SelectQuest` then offers only the matching player's race quest through the
existing `MonsterKillQuestInfo` filter. This MangKeeper-only update preserves
all other NPC definitions and dialogue. Stop/start the selfbuilt game service
so it reloads the row. No C++ rebuild or Windows client file change is needed.
MangKeeper's three-line greeting is stored in the compiled padded form. The
server's `ScriptManager` loads the subject at startup, so
the targeted SQL below updates both values and does not reapply other Mang
quest or monster data.

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml)
standalone/verify-project-mang.sh
"${COMPOSE[@]}" stop game
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -e \
  "UPDATE NPC SET Race=4 WHERE ZoneID=8002 AND NPCID=8002 AND Name='MangKeeper' AND Race IN (0,4); UPDATE Script SET Subject=CONCAT('Welcome back to Mang Hollow. The old stone gates have opened once more.',REPEAT(' ',66),'Five Mangs now roam these halls. Defeat them and bring proof to me.',REPEAT(' ',70),'Only Mangs in this hollow count; return when your hunt is complete.') WHERE ScriptID=16001 AND OwnerID='MangKeeper'; SELECT Name,NPCID,ZoneID,Race FROM NPC WHERE ZoneID=8002 AND NPCID=8002 AND Name='MangKeeper'; SELECT ScriptID,OwnerID,LENGTH(Subject),Content FROM Script WHERE ScriptID=16001 AND OwnerID='MangKeeper'; SELECT ID,String FROM SSStringPool WHERE ID=33;"
"${COMPOSE[@]}" start game
"${COMPOSE[@]}" logs --tail=200 game
```

Verify the selected row reports Race 4. Test the dynamic dialogue and the
appropriate race quest on Slayer, Vampire, and Ousters characters. Quest
selection also requires room for another quest, quest-taking to be enabled,
and the character to meet the row's race and grade requirements. Existing
server code consumes an NPC click to satisfy an active global quest that
specifically has NPCID 8002 as its current meet-NPC objective; this separate
legacy path may take precedence while that objective is active.

### Verify the three-line MangKeeper greeting in the installed Windows client

The authored `Script.Subject` is readable multiline text; the content compiler
emits its client-compatible 137-byte padded rows. For this greeting those are
71 bytes plus 66 spaces, then 67 bytes plus 70 spaces, then the final 67-byte
line. The targeted SQL below applies exactly the generated representation; it
changes only MangKeeper's `Subject` and leaves quest answers, triggers, quest
rows, rewards, monsters, and map untouched. Stop/start the selfbuilt game so
`ScriptManager` reloads the row. Then click MangKeeper with the Windows client
and capture the dialogue panel. Confirm that the three sentences appear as
three separate visible message lines. `HEX(Subject)` validates stored bytes,
not rendered wrapping.

```bash
cd /mnt/user/appdata/darkeden-selfbuilt/source
COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml)
"${COMPOSE[@]}" stop game
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -e \
  "UPDATE Script SET Subject=CONCAT('Welcome back to Mang Hollow. The old stone gates have opened once more.',REPEAT(' ',66),'Five Mangs now roam these halls. Defeat them and bring proof to me.',REPEAT(' ',70),'Only Mangs in this hollow count; return when your hunt is complete.') WHERE ScriptID=16001 AND OwnerID='MangKeeper'; SELECT ScriptID,OwnerID,LENGTH(Subject),HEX(Subject) FROM Script WHERE ScriptID=16001 AND OwnerID='MangKeeper';"
"${COMPOSE[@]}" start game
"${COMPOSE[@]}" logs --tail=100 game
```

This three-line greeting is now the authored Project Mang version, so after
the screenshot no restoration is needed if all lines render as intended. If
you need to restore the exact short greeting that was deployed before this
test, use the same selfbuilt database and restart sequence:

```bash
"${COMPOSE[@]}" stop game
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -e \
  "UPDATE Script SET Subject='Kill five Mangs in this hollow, and I will reward you with a Gemstone.' WHERE ScriptID=16001 AND OwnerID='MangKeeper'; SELECT ScriptID,OwnerID,Subject FROM Script WHERE ScriptID=16001 AND OwnerID='MangKeeper';"
"${COMPOSE[@]}" start game
```

To restore the new authored three-line greeting after that fallback, rerun
the three-line `UPDATE` above. The exact 137-byte row stride is supported by
the supplied resource and the one live dynamic test; visual confirmation of
all three lines remains pending on the installed Windows client. The current
source's renderer wraps using pixel width, so byte alignment is a repeatable
authoring convention, not a client-independent hard-break guarantee.

To revert only this compatibility correction, stop the game and run:

```bash
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -e \
  "UPDATE NPC SET Race=0 WHERE ZoneID=8002 AND NPCID=8002 AND Name='MangKeeper' AND Race=4; SELECT Name,NPCID,ZoneID,Race FROM NPC WHERE ZoneID=8002 AND NPCID=8002 AND Name='MangKeeper';"
"${COMPOSE[@]}" start game
```
This restores Slayer-only interaction and its inherited Vampire refusal.
Use complete removal instructions below only when removing Project Mang.

The long introductory paragraph on the quest-selection screen is separate:
the client chooses it from a race-specific string in `MGameStringTable.cpp`
when it receives `GCSelectQuestID`. That packet contains quest IDs and has no
per-NPC prompt field. In the existing client flow this paragraph cannot be
customized per NPC through SQL, `Script`, or `NPCScript.inf`; changing it
requires changing shared client text (which affects that race's quest menus)
or changing the client executable. A server-only per-NPC alternative would
need a new quest-start action that bypasses `SelectQuest` and starts a selected
quest directly; the current trigger action set has no such action, so this
content update deliberately retains the working stock quest-selection path.

## 2. Check IDs and stop the selfbuilt game

Use the selfbuilt Compose project explicitly. First confirm whether the target
IDs are absent or already contain the Project Mang rows. Any row with one of
these IDs that is not recognizably Mang content must be investigated before
continuing; do not overwrite unrelated data.

```bash
COMPOSE=(docker compose --env-file standalone/.env.selfbuilt -p darkeden-selfbuilt -f standalone/compose.selfbuilt.yaml)
"${COMPOSE[@]}" ps
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN -e "
SELECT MType,EName,SType FROM MonsterInfo WHERE MType=13361 OR SType=249;
SELECT ZoneID,FullName,MonsterList FROM ZoneInfo WHERE ZoneID=8002;
SELECT QuestID,NPC,TargetSType,Goal FROM MonsterKillQuestInfo WHERE QuestID IN (109,110,111);
SELECT RewardID,NPC,RewardClass,IClass,IType FROM ItemRewardInfo WHERE RewardID IN (174,175,176);
SELECT ScriptID,OwnerID FROM Script WHERE ScriptID=16001;
SELECT ZoneID,NPCID,Name FROM NPC WHERE ZoneID=8002 AND NPCID=8002;
SELECT TriggerID,NPC FROM Triggers WHERE TriggerID IN (16001,16002,16003,16004);
"
"${COMPOSE[@]}" stop game
standalone/sql-content-verify.sh target
```

The database helper verifies the Compose project, `odk-mysql` service, and
`darkeden_selfbuilt_world` volume before it writes. The `target` check must
identify database `DARKEDEN` on that volume.

## 3. Checkpoint, migration, and SQL deployment

The checkpoint includes both `DARKEDEN` and `USERINFO`, is mode 600, and has a
hash manifest. Keep it private. The shared indexes below are existing
selfbuilt deployment infrastructure; they are additive and are not removed by
the Project Mang rollback.

```bash
umask 077
mkdir -p /mnt/user/appdata/darkeden-selfbuilt/checkpoints
CHECKPOINT="/mnt/user/appdata/darkeden-selfbuilt/checkpoints/project-mang-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
standalone/sql-content-verify.sh checkpoint "$CHECKPOINT"
standalone/sql-content-verify.sh migrate "$CHECKPOINT"
SQL_FILE=content/projects/project-mang/server/output/sql/project-mang-upserts.sql
SQL_SHA=$(sha256sum "$SQL_FILE" | awk '{print $1}')
standalone/sql-content-verify.sh deploy content/src/sql "$SQL_FILE" "$SQL_SHA" "$CHECKPOINT"
```

Then apply the dedicated NPC and trigger records to `DARKEDEN`:

```bash
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN \
  < content/projects/project-mang/server/output/sql/NPC.sql
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN \
  < content/projects/project-mang/server/output/sql/Triggers.sql
```

The generated content deployment checks that the SQL exactly matches the
compiler output, requires the checkpoint and migrated keys, and compares
non-project `DARKEDEN` definitions plus all `USERINFO` records before and after.
The small NPC/trigger SQL files use the reviewed fixed IDs shown above. The ID
query must show either no records or the expected Mang records before applying.

## 4. Rebuild, inspect image resources, and restart

Keep the old local image as a recovery point, rebuild from the checked-out
commit, and verify that the compiled server resources inside the image match
the committed output binaries exactly:

```bash
MANG_PRE_IMAGE="darkeden-selfbuilt:pre-mang-${MANG_COMMIT:0:12}"
docker image inspect darkeden-selfbuilt:local >/dev/null

docker image tag darkeden-selfbuilt:local "$MANG_PRE_IMAGE"
./standalone/build-selfbuilt.sh
DARKEDEN_IMAGE=darkeden-selfbuilt:local standalone/verify-project-mang.sh --image
"${COMPOSE[@]}" up -d --no-build --force-recreate game
"${COMPOSE[@]}" ps
"${COMPOSE[@]}" logs --tail=200 game
```

Confirm all three server processes start and the game service becomes healthy.
The image check reads all five generated server binaries/resources from the
image and byte-compares them to the checksum-verified files in Git. If any
server reports a missing map, treasure, monster, or quest resource, stop the
selfbuilt game and use the recovery section before retrying.

## 5. Windows client files

Install these six files into the existing client's `DARKEDEN` directory,
keeping the relative paths and capitalization shown. For example, if the game
is installed at `C:\Games\DarkEden\DARKEDEN`, the destination is
`C:\Games\DarkEden\DARKEDEN\Data\...`:

| Published file | Windows destination relative to `DARKEDEN` |
| --- | --- |
| `client/output/Data/Info/Creature.inf` | `Data\Info\Creature.inf` |
| `client/output/Data/Info/NPC.inf` | `Data\Info\NPC.inf` |
| `client/output/Data/Info/QuestInfo.inf` | `Data\Info\QuestInfo.inf` |
| `client/output/Data/Info/Zone.inf` | `Data\Info\Zone.inf` |
| `client/output/Data/Map/MangHollow.map` | `Data\Map\MangHollow.map` |
| `client/output/Data/Map/MangHollow.mip` | `Data\Map\MangHollow.mip` |

Back up the current versions of the four `.inf` files before replacing them.
The two Mang map files are new; retain any pre-existing files if present. Ship
the files together through the normal client updater so everyone connects
with matching zone, creature, and quest tables. Do not edit other client files.

## 6. In-game verification

Use a GM character on the selfbuilt server. Entry and exit commands are:

- Enter: `*warp 8002 32 30`
- Leave as Slayer: `*warp 64 27 220`
- Leave as Vampire: `*warp 61 102 220`
- Leave as Ousters: `*warp 1311 24 73`

Checklist:

1. Enter at `(32,30)`. Confirm Mang Hollow renders as the 64×64 SlayerPK-derived map, including static and animated objects; the source contains 332 placed objects (324 static, 8 animated).
2. Walk around the GM landing area and edited map features. Confirm movement-blocking and walkable cells behave as expected and no collision appears shifted relative to the rendered map.
3. Find Mang. Confirm it renders and animates using the existing Golemer artwork; its server identity is MType 13361 / SType 249.
4. Confirm the zone produces Mang spawns, and that they respawn after being killed. The configured zone list is ten Mang instances.
5. Kill Mang mobs and confirm each kill grants one Tool Kit. Test on each race if the server has race-specific loot behavior enabled.
6. Find MangKeeper near `(34,30)`. Confirm the NPC is visible, highlightable, displays its name and portrait, and opens the English dynamic dialogue on click for each race. Check both dialogue options, then accept the available race-specific quest: kill five Mangs and receive a Gemstone reward.
7. With the quest active, kill a different monster using the same Golemer appearance / SType 40. Confirm progress does not change. Kill Mangs (SType 249) and confirm only those kills increment progress, one at a time, through exactly five.
8. Confirm the quest completes at five Mang kills, select the reward option, and confirm one Gemstone appears in inventory. Verify the quest cannot be claimed again after completion.
9. Repeat quest acceptance, progress, and reward delivery with Slayer, Vampire, and Ousters characters. Confirm each race gets its own quest row/reward and can leave using its listed return command.

## 7. Recovery and complete removal

### Runtime recovery

If the new image fails before database deployment, restore the prior image tag
and recreate only the selfbuilt game service:

```bash
docker image tag "$MANG_PRE_IMAGE" darkeden-selfbuilt:local
"${COMPOSE[@]}" up -d --no-build --force-recreate game
```

If Mang SQL has been applied and a selective rollback is preferred, keep the
game stopped and execute the committed removal SQL against the selfbuilt DB:

```bash
"${COMPOSE[@]}" stop game
"${COMPOSE[@]}" exec -T odk-mysql bash /opt/darkeden-admin sql mysql \
  --protocol=tcp -h127.0.0.1 -uelcastle -D DARKEDEN \
  < content/projects/project-mang/server/output/sql/project-mang-rollback.sql
```

This removes only the Mang zone, monster, three quests/rewards, keeper NPC,
script, and four triggers. It deliberately preserves the added shared indexes
and unrelated rows. Restore the prior image and restart the game as above.

For a full database restore (which also removes any changes made after the
checkpoint), first verify the checkpoint manifest, then replay the checkpoint
to the selfbuilt database only, as in `standalone/SQL_AUTHORING_VERIFICATION.md`:

```bash
EXPECTED_SHA=$(awk -F= '$1=="sha256" {print $2}' "${CHECKPOINT}.manifest")
printf '%s  %s\n' "$EXPECTED_SHA" "$CHECKPOINT" | sha256sum -c -
gzip -dc "$CHECKPOINT" | "${COMPOSE[@]}" exec -T odk-mysql \
  bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle
```

The full restore is destructive to later writes in both selfbuilt databases;
use the selective rollback when later selfbuilt data must be retained.

### Client recovery and permanent removal

Restore the backed-up `Creature.inf`, `NPC.inf`, `QuestInfo.inf`, and
`Zone.inf` files on each Windows client, and remove `Data\Map\MangHollow.map` and
`Data\Map\MangHollow.mip` if they were added by this deployment. Restart the
client after restoring. To remove the implementation from the published
branch after the rollout, revert the Project Mang milestone commit on
`selfbuilt`, push that revert, and repeat the publication/build process. Keep
the shared SQL migration indexes; they are unrelated deployment infrastructure.
