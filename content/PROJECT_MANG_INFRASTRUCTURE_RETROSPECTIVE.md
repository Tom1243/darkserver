# Project Mang infrastructure review

## Scope and evidence

This review uses commit 7d3d0e20c4a0dab376ebbb9b79054129b6040633 as the pre-project cutoff. It is the parent of Project Mang milestone 341f545858d62fb14266d3f1405f0f113d232d19. I compared that tree, its generated catalog, source history, current reusable tooling, Mang artifacts and troubleshooting record, plus client/server source available in the workspace. Installed Windows behavior is evidence for the tested client build only.

At the start of this review, the checked-in catalog was byte-identical to the pre-project snapshot at content/catalogs/resource-catalog.json.gz, SHA-256 771adae92afdfe320c8222579959543e158383977957e728425dad856fbe3742. It contained 67,700 entities, 46,212 dependency edges (46,166 verified, 46 inferred), 1,316 unresolved references, 374 database tables, 545 zones, 635 monsters, 108 NPCs, 108 SQL quest models, 65 XML quest models, and 249 treasure source/fixture/binary resources. It had no Mang-specific identities or supplied installed-client tables. The catalog itself was not updated during Mang, so these counts establish the earlier baseline.

## Infrastructure utilization

| Area | Available before and used by Mang | Honest assessment |
|---|---|---|
| Catalog and dependencies | Catalog already joined ZoneInfo to server SMP/SSI names, zones to monster spawns, MonsterKillQuestInfo.TargetSType to all matching MonsterInfo.SType rows, monsters to three race-named treasure files, quests to rewards/NPCs, and Script.OwnerID to NPC names. Mang reused these for the server IDs and definitions. | Effective for server definitions. Client identity rows, active FileDef paths, conditional race selection, and client/server zone registration were absent from the graph. |
| Map/zone codecs | content_tools.maps already handled SMP, SSI and client MAP fields. Mang reused these formats for the 64x64 SlayerPK-derived map and 332 placements. | Suitable codecs existed. Strict collision-grid comparison and client Zone.inf authoring/linkage did not. A zone parser viewer existed, but it was not an integrated compile or cross-resource validation workflow. |
| SQL authoring | Seed export, schema validation, seed comparison, safe SQL compilation, and catalog overlays of authored rows existed. These authored ZoneInfo, MonsterInfo, quest, reward and Script data. | Effective and reused. NPC/trigger SQL remained a separate SQL source. Docker selectively copied old modules and failed once the package expanded; this was a packaging defect, fixed while preserving the separate cached content and C++ build stages. |
| Treasure authoring | JSON format, item/option catalog, binary decoder/compiler, byte round-trip checks and 249 fixtures existed. Mang authored three race-specific files and verified generated binaries. | Highly effective. The catalog listed all three table files but did not say which killer race selected each. The 100000 chance endpoint was a server selector defect, fixed in C++, not a missing codec. |
| Sprite/animation | visual.py decoded/encoded sprite packs and creature frame packs, including action, direction, frame and sprite IDs. Pack/index offsets and frame sprite ranges were checked. | Binary tools existed and were suitable. The NPCID to Creature.inf to CreatureSprite.inf to active pack path was not joined. The installed frame pack was only supplied during troubleshooting. |
| NPC/dialogue | Server NPC, trigger, Script, NPC assignment and static/dynamic dialogue relationships were modeled or documented. Client macros and viewers existed. | Server dialogue tooling was used. Client Creature.inf/NPC.inf parsers, portrait checks, FileDef interpretation and NPC frame compatibility did not exist. Installed resources were absent from the original source checkout and arrived through targeted uploads. |
| Quest/scripting | SQL/XML quest models, runtime tag inventory, rewards, Script ownership and TargetSType ambiguity were cataloged. Mang reused these and did not need a final C++ quest-target change. | Suitable server quest definitions were used. A reusable NPC race versus quest race check did not exist. NPC faction gate, quest race/grade, enabled state, free quest slot and meet-NPC objectives are distinct runtime gates. |
| Validation/deployment | SQL, map, treasure, visual, Lua and catalog checks existed. | Useful pieces existed, but not an integrated project artifact verifier. Mang added that script, checksums, generated client tables, specific regression tests and deployment instructions. General rules belong in shared modules; Mang paths and rollback SQL remain project-specific. |

## Rediscovered relationships and findings

| Discovery | Was it present before Mang? | What evidence established and where it stands |
|---|---|---|
| Map registration | Server ZoneInfo-to-SMP/SSI and client MAP-header ID matches were cataloged. Zone.inf row to explicit map/minimap paths was not. | Zone.inf names exact map and minimap paths. Numeric client/server zone ID parity remains inferred because the tables are separate. Zone 8002 was verified live. The shared catalog now follows FileDef to Zone.inf, exact paths, and inferred server ID parity using the existing Zone.inf codec. |
| Placements and collision | Client MAP objects/tiles and server SMP flags were decodable; no strict pair check existed. | Mang has 332 placed objects and matching collision at all 4,096 cells. The shared pair verifier checks collision directly. Visual map and server movement remain separate resources. Test tile (32,30) is independent from character start and resurrection points. |
| Monster identity versus art | MType, SType and target-subtype ambiguity were already cataloged. The catalog explicitly said multiple monsters can share an SType. Client Creature.inf identity was absent. | Mang uses MType 13361, unique SType 249, and reused artwork/animation 40. Unique SType drives exact quest tracking; visual reuse does not merge monster identities. This existing ambiguity warning was available and suitable, not newly discovered. |
| Treasure selection | Three race-specific table files were known, but their selector condition was not modeled. | MonsterInfo loads all three variants; MonsterManager selects by treasure owner/last-hit race. Catalog edges now carry condition=treasure_owner_race:<race>, verified in server source. |
| NPC identity and appearance | Server NPC rows and client asset paths existed separately; NPCID-to-Creature.inf lookup was not in the graph. | Source tracing established the client uses NPCID to choose the Creature.inf row; packet SpriteType does not choose its body. Shared catalog now links identity-only NPC, creature, sprite-type and frame records without duplicating decoded row properties. |
| Portraits | No NPC.inf record-to-portrait dependency was cataloged. | NPC.inf SpriteID is distinct from the world body. Shared catalog now links NPC records to the configured NPCFace pack and reports missing/range-invalid associations. Mang copied the portrait association of NPC 108 and verified it live. |
| Active versus inactive client files | Visual pairs and macro declarations were indexed; installed FileDef paths and commented alternatives were not. | Uploaded FileDef showed active Creature pack paths and inactive Creature2 alternatives. Catalog now resolves exact configured FileDef paths against installed Data files. A declaration is not automatically called runtime-active unless its consumer or tested installation confirms use. Installation hashes still matter where source and binary may differ. |
| Animation action and direction | The CFpK codec already exposed direction arrays; linking the NPC identity to active frame data and validating chosen direction were absent. | Frame 42 stand direction 1 has frames; direction 0 has none. MangKeeper's server trigger chose 0, causing invisibility and no hit rectangle. Direction 1 fixed both. The reusable client-npc-facing-check takes creature, action and direction and checks all body frames. This is conditional validation, not a universal property of an NPC. |
| NPC race and quest eligibility | Race fields existed; no cross-layer validator existed. | Faction NPC race blocked other races before dialogue. Neutral race 4 permits all three to reach quest selection. validate_npc_quest_race_compatibility is now reusable, but it does not validate slots, grade, quest toggle or active quest state. |
| Quest progression | Target subtype candidate mapping and ambiguity warning were already in catalog. | Unique SType 249 isolates Mang kill progression despite visual reuse. Existing target behavior and existing quest rows were left unchanged. |
| Static/dynamic dialogue | Script row ownership, ** segment splitting, local NPCScript ID lookup, inline dynamic packets and client quest XML were already described. | The transport split was not newly discovered. Static client resource comparison was limited because the supplied NPCScript table was truncated. Dynamic Mang text needed no new static NPCScript IDs. |
| Client-generated quest introduction | Server quest sources and local quest XML were cataloged, but the shared quest-selector introduction was not. | Runtime/source showed the unrelated introduction is shared client behavior, not Mang Script text. Per-NPC customization was unavailable in the existing server content path; no executable change was made. |
| Multiline dialogue and 137-byte alignment | No multiline dynamic compiler existed. Supplied NPCScript space runs suggested 137-byte offsets but did not prove hard-break behavior. | Installed client ignored LF. Compiler emits CP949 rows padded on the 137-byte stride; live Windows test rendered MangKeeper's three intended lines and kept both options visible. This verifies the representation for that build, not a hard-break opcode or universal font-width rule. |
| Original-language text | Source seed and supplied client localization differed. The supplied static NPCScript extraction was incomplete. | Raw-byte notes preserve what was observed. Complete original-language active NPCScript.inf behavior remains unverified; do not generalize the English patch from one supplied client. |

### Candid categories

- Functionality genuinely absent before Mang: client binary table codecs/compilers, identity-chain dependencies, FileDef resolution, Zone.inf path linkage, collision-pair comparison, direction compatibility and multiline dynamic compilation.
- Information existed but was hard to join: CFpK direction arrays, NPCID packet handling, FileDef declarations, NPC race branches, race-specific treasure filenames and NPC portrait IDs.
- Information unavailable until supplied or live-tested: installed active packs, exact Build 9200 resources, packet logs, visible line rendering and Windows visual verification.
- Correct and suitable before Mang: treasure binary compilation, server SQL authoring, server/client map decoding, visual codecs, spawn/quest target mapping, and the warning that subtype targets can be ambiguous.
- Easy to overlook: source viewers, parser direction fields, exact server packet handlers and the catalog's explicit multi-match warning. The architecture made cross-layer evidence difficult to retrieve together, even where low-level evidence existed.

## Shared infrastructure updated in this review

- content_tools.client_dependencies now parses installed FileDef paths and uses the existing Zone.inf, Creature.inf, CreatureSprite.inf and NPC.inf decoders to add identity-only catalog nodes and edges. Exact client map/minimap path edges and Zone.inf-to-MAP-header ID checks are verified; matching client/server zone numbers are inferred.
- NPC metadata is kept separate from the Creature.inf world-model identity. Creature rows link to sprite type and configured frame records; NPC portrait rows link to configured face packs. Missing dependencies remain unresolved.
- Catalog dependency edges accept a condition. Race-specific treasure-table dependencies now state the owner race proven by MonsterManager.
- New focused catalog tests cover FileDef path resolution, client Zone.inf map/minimap registration, and separate NPC/body/frame identities. Shared explanation is in CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md; MAP_ZONE_FOUNDATION.md and RESOURCE_CATALOG.md now point to the new relationships.
- Existing reusable dialogue compiler, direction check and NPC/quest race check were verified rather than duplicated.

The default compressed catalog was regenerated from the available Darkclient source checkout, but no installed client root was available for this catalog build. It will show only supplied catalog inputs unless an installed client root is passed. Project-specific output trees are outside the default server/data and global SQL-source scan. A generic, multi-project source/output registration convention remains a real gap; it should be designed against agreed shared conventions rather than hard-coded to Mang paths.

Regenerating the checked-in snapshot with the same Darkclient commit exposed one pre-existing provenance wrinkle: the baseline catalog recorded a 336,644-byte ServerSelect.spk asset from a dirty Darkclient checkout, while the current checkout at that same commit is clean and the untracked file is absent. The regenerated snapshot therefore has 67,699 entities and omits only that stale asset; it includes the new conditional treasure metadata. The server catalog verifier validates graph integrity, not bit-for-bit regeneration from an unavailable dirty client tree.

The regenerated snapshot SHA-256 is e946f6973130e8047a3f21770227f7e81ccd0ff9f990c31ad65424ac2b699256. It still contains no installed-client assets; run catalog generation with the target client root to include its active FileDef and binary resources.

## Future Studio integration

| Operation | Foundation usable now | Genuine remaining gap |
|---|---|---|
| Map/zone | Lossless MAP/SMP/SSI codecs, JSON source, zone SQL, collision comparison, Zone.inf compiler and dependency edges. | Visual editor, object palette semantics, standard project roots and guided export of coordinated client/server files. |
| Monster, spawn and loot | SQL compiler/catalog, spawn parser, treasure compiler/item catalog, conditional race edges, unique SType objective relationships. | UI for safe ID allocation, spawn simulation and loot probability simulation. |
| Reused visuals | Visual codecs, FileDef path scan, client identity graph and explicit facing validator. | Preview against exact target client, broader wear/part compatibility and automatic direction derivation from all trigger forms. |
| NPC/dialogue | Server NPC/trigger/Script authoring, client Creature/NPC table compilers, portrait/frame dependencies, race check, multiline compiler. | General NPC authoring interface, complete NPCScript parser/localization flow, full runtime-state validation and automated live UI verification. |
| Quest | SQL/XML quest catalog, target identity map, rewards and existing Lua/reference parsing. | Quest-state simulation, full eligibility checks, RPK/client XML synchronization and per-NPC selector copy customization, which current content does not expose. |
| Deployment | Deterministic artifacts, checksums, checkpointed SQL workflow, Docker build split, client paths and rollback instructions. | Generic project manifest and automatic compare-to-installed-client workflow. Executable changes need a separate binary/source compatibility process; Mang required none. |

Another comparable project can now avoid several Mang investigations: it can author maps/loot/SQL through existing codecs, preserve gameplay versus visual IDs, validate NPC identity/portrait/direction, check race compatibility and compile tested multiline dialogue. This is materially better, but it is not Studio-ready end-to-end: project source/output roots are not standardized, not every client table or trigger grammar is decoded, the catalog is not a simulator, and some behavior remains specific to the tested Windows/Tower installation.

## Verification boundary

Consolidation changes are intentionally uncommitted and unpublished for review. Verification completed:

- `python3 -m unittest discover -s content_tools/tests -v`: 73 tests passed.
- `standalone/verify-project-mang.sh`: 16 focused tests passed; 83 SQL source tables/sets validated and 9 deployment DML operations generated; all six client files, five server artifacts, and five SQL outputs matched their checksums; all 4,096 client/server collision cells matched.
- `python3 -m content_tools verify-resource-catalog`: passed with 46,166 verified dependencies.
- `git diff --check`: passed.

These checks rebuild and inspect local artifacts. They do not repeat a Tower database deployment, Windows installation, or live game test. No production database, client, server, or deployment target was changed.
