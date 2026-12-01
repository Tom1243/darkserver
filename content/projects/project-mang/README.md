# Project Mang: Mang Hollow

Mang Hollow is a new 64×64 SlayerPK-derived zone (zone 8002). It has 332 placed map objects: 324 static and 8 animated. The client MAP and server SMP collision grids match across all 4,096 cells. `(32,30)` is clear for GM testing. Character starts and race resurrection points are unchanged.

## Implementation

- Mang uses monster type `13361`, the existing Golemer client artwork/animation (sprite 40), and unique server sprite type `249`.
- Zone 8002 has ten Mang spawns. Each race-specific treasure file guarantees one Tool Kit on every Mang kill. The server's 100000 chance is made unconditional by the existing loot selector, including the lower endpoint of the weighted class range.
- MangKeeper (`NPCID=8002`) appears near `(34,30)`. Its dialogue lets each race accept its five-Mang quest or claim the reward. Quests 109–111 target SType 249 and award one Gemstone after five kills. Other monsters sharing sprite 40 do not count.
- The original 63 monster kill quest rows are byte-for-value unchanged from the seed. Quest progression already matches the exact server sprite type; the Mang rows use the new value 249. The C++ change in this milestone is limited to guaranteed treasure selection.

## Files

- `maps/source/` and `maps/assets/`: editable client map, server collision map/index, and minimap source.
- `client/reference/Data/Info/`: uploaded baseline `Creature.inf`, `QuestInfo.inf`, and `Zone.inf` used to create the client tables.
- `client/output/Data/`: the five deployable Windows files (`Info/Creature.inf`, `Info/QuestInfo.inf`, `Info/Zone.inf`, `Map/MangHollow.map`, `Map/MangHollow.mip`). `Creature.inf` maps both MangKeeper's NPCID 8002 to the existing NPC sprite 44 and Mang's MType 13361 to the reused Golemer animation 40.
- `server/source/treasure/`: race-specific loot JSON. `server/output/data/` contains the three compiled Mang loot binaries and map collision resources.
- `server/source/sql/` and `server/output/sql/`: dedicated NPC/trigger SQL, deterministic generated content SQL, and selective Project Mang rollback SQL.
- `../../src/sql/*.json`: additive SQL source rows for monster, zone, quest, reward, and dialogue script data.
- `SHA256SUMS`: hashes for every deployable output file.

## Rebuild and verify

From the `darkserver` repository root:

```sh
standalone/verify-project-mang.sh
```

This runs focused tests, rebuilds the maps, client tables, loot binaries, and SQL into a temporary directory, compares the generated outputs with the committed deployment files, checks all 4,096 collision cells, and checks the deployment checksum manifest. It also validates the legacy client's NPCID-to-Creature.inf lookup contract. It does not connect to a database or build the C++ server. Tower's Docker image build compiles the C++ server and overlays the committed Mang server resources.

## GM access

The operator command syntax is `*warp <zone> <x> <y>`.

- Enter Mang Hollow: `*warp 8002 32 30`
- Leave as Slayer: `*warp 64 27 220`
- Leave as Vampire: `*warp 61 102 220`
- Leave as Ousters: `*warp 1311 24 73`

These exit locations are the pre-existing race resurrection destinations. No public portal is added.

## Deployment and rollback

Follow [TOWER_DEPLOYMENT.md](TOWER_DEPLOYMENT.md) for the exact selfbuilt Tower update, integrity checks, checkpointed SQL deployment, image rebuild/restart, Windows client destinations, in-game checklist, and recovery/removal commands. The instructions keep the production database and its volume separate from selfbuilt testing.
