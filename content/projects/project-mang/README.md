# Project Mang: Mang Hollow

Mang Hollow is a new 64×64 SlayerPK-derived zone (zone 8002). It has 332 placed map objects: 324 static and 8 animated. The client MAP and server SMP collision grids match across all 4,096 cells. `(32,30)` is clear for GM testing. Character starts and race resurrection points are unchanged.

## Implementation

- Mang uses monster type `13361`, the existing Golemer client artwork/animation (sprite 40), and unique server sprite type `249`.
- Zone 8002 has ten Mang spawns. Each race-specific treasure file guarantees one Tool Kit on every Mang kill. The server's 100000 chance is made unconditional by the existing loot selector, including the lower endpoint of the weighted class range.
- MangKeeper (`NPCID=8002`) appears near `(34,30)` and uses neutral server NPC race `4` (`NPC_RACE_UNKNOWN`) so Slayer, Vampire, and Ousters can all open its dialogue. The race-specific quest rows still restrict each character to their own five-Mang quest; each awards one Gemstone. Other monsters sharing sprite 40 do not count.
- The original 63 monster kill quest rows are byte-for-value unchanged from the seed. Quest progression already matches the exact server sprite type; the Mang rows use the new value 249. The C++ change in this milestone is limited to guaranteed treasure selection.

## Files

- `maps/source/` and `maps/assets/`: editable client map, server collision map/index, and minimap source.
- `client/reference/Data/Info/`: uploaded baseline `Creature.inf`, `CreatureSprite.inf`, `NPC.inf`, `QuestInfo.inf`, and `Zone.inf` used to validate and build the client resources.
- `client/output/Data/`: six deployable Windows files (`Info/Creature.inf`, `Info/NPC.inf`, `Info/QuestInfo.inf`, `Info/Zone.inf`, `Map/MangHollow.map`, `Map/MangHollow.mip`). `Creature.inf` maps MangKeeper's NPCID 8002 to the existing NPC sprite 44 and Mang's MType 13361 to the reused Golemer animation 40. `NPC.inf` maps MangKeeper to the existing NPC-face sprite association used by working NPC 108.
- `server/source/treasure/`: race-specific loot JSON. `server/output/data/` contains the three compiled Mang loot binaries and map collision resources.
- `server/source/sql/` and `server/output/sql/`: dedicated NPC/trigger SQL, deterministic generated content SQL, and selective Project Mang rollback SQL.
- `server/source/tables/*.json`: project-owned additive SQL source rows for monster, zone, quest, reward, and dialogue script data.
- `SHA256SUMS`: hashes for every deployable output file.

## Rebuild and verify

From the `darkserver` repository root:

```sh
standalone/verify-project-mang.sh
```

This runs focused tests, rebuilds the maps, client tables, loot binaries, and SQL into a temporary directory, compares the generated outputs with the committed deployment files, checks all 4,096 collision cells, and checks the deployment checksum manifest. It validates both legacy NPCID-keyed client tables (`Creature.inf` for the world model and `NPC.inf` for dialogue portrait/metadata), verifies sprite 44's client animation metadata, and checks that an NPC's race restriction does not block any race represented by its quest rows. It does not connect to a database or build the C++ server. Tower's Docker image build compiles the C++ server and overlays the committed Mang server resources.
MangKeeper's source greeting is authored as three normal LF-separated lines. The SQL compiler converts those lines to the legacy padded representation: CP949 byte rows aligned to 137-byte offsets. In the complete records readable from the supplied client resource, 119 long dialogue fields contain 573 repeated-space runs ending on this same stride, and the live dynamic test showed a visible wrap after reaching byte offset 137. Spaces remain whitespace rather than a hard-break token, so the exact Windows client must still be used to verify the three rendered lines.

## GM access

The operator command syntax is `*warp <zone> <x> <y>`.

- Enter Mang Hollow: `*warp 8002 32 30`
- Leave as Slayer: `*warp 64 27 220`
- Leave as Vampire: `*warp 61 102 220`
- Leave as Ousters: `*warp 1311 24 73`

These exit locations are the pre-existing race resurrection destinations. No public portal is added.

## Deployment and rollback

Follow [TOWER_DEPLOYMENT.md](TOWER_DEPLOYMENT.md) for the exact selfbuilt Tower update, integrity checks, checkpointed SQL deployment, image rebuild/restart, Windows client destinations, in-game checklist, and recovery/removal commands. The instructions keep the production database and its volume separate from selfbuilt testing.
