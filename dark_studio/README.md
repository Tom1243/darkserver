# Dark Eden Studio — interactive map editor development

Studio reads the shared unified catalog, discovers project manifests, and opens readable MAP sources plus installed binary MAP resources through shared map codecs. With an installed-client catalog it renders active Tile and ImageObject resources. Tiles, pixel anchors, occupied cells, and collision bytes use separate coordinate/property views. Sprite hit-testing uses the sprite transparency mask; the canvas draws the selected sprite bounds and occupied-cell footprint separately. The map toolbar supports a tile grid, hover coordinates, object move/place/duplicate/delete, terrain painting, collision painting/erasing, undo/redo, readable-source saving, and isolated staging compilation. When a project has a same-named SMP source, collision strokes edit both grids as one undoable change and saving writes both readable sources.

The checked-in catalog snapshot may not contain the installed-client visual edges. Generate a combined catalog from the installed root and launch with both `--catalog` and `--client-root`; Studio follows the shared catalog edges rather than maintaining pack filenames. It defers decoding until a sprite is needed. The canvas displays the first frame of an animation set; timed playback is not implemented.

## Stock entities and display language

The map overlay resolves stock NPC placement through catalog-linked `Triggers.Actions SetPosition` records and their `ZoneID`, then draws the client appearance when its catalog dependencies resolve. It presents `ZoneInfo.MonsterList` as a configured spawn population region; the seed definitions do not provide exact live monster coordinates, so the region is deliberately not rendered as individual monsters. Use the map toolbar's **Names** selector to switch between **English** and **Source** display. English NPC names come from exact `NPCID` localization links (or catalog-linked client `NPC.inf` resources); source text is decoded for display only. English dialogue and choices are shown in the Dialogue browser as ScriptID candidates until segment-level identity is verified. After updating the checkout, refresh the prepared resource workspace from **Tools → Prepare resource workspace** so its catalog incorporates the current localization inputs and catalog logic.

## Windows run

From a clean Windows checkout with Python 3.11+ installed:

```bat
dark_studio\run_windows.bat
```

The launcher creates `.venv-studio` at the repository root and installs PySide6 and Pillow from `dark_studio\requirements.txt`. It then starts the app. No Docker, WSL, server connection, or game client executable is needed.

For a standalone Windows executable after confirming the environment:

```bat
.venv-studio\Scripts\python.exe -m pip install pyinstaller
.venv-studio\Scripts\pyinstaller.exe --noconfirm --windowed --name DarkEdenStudio --paths . --add-data "content;content" dark_studio\app.py
```

The deliverable is `dist\DarkEdenStudio\DarkEdenStudio.exe` (one-folder bundle). PyInstaller packaging has not been executed in this Linux workspace.

## Load the installed client and render its resources

Run these commands in PowerShell from the checkout root. Replace the client path with the folder containing `Data/`:

```powershell
$client = 'C:\DarkEden\DARKEDEN'
py -3.11 -m venv .venv-studio
.\.venv-studio\Scripts\python.exe -m pip install -r dark_studio\requirements.txt
New-Item -ItemType Directory -Force dark_studio\workspace | Out-Null
.\.venv-studio\Scripts\python.exe -m content_tools resource-catalog --client-root $client --defer-client-visual-decode --output dark_studio\workspace\resource-catalog.json.gz
.\.venv-studio\Scripts\python.exe dark_studio\app.py --catalog dark_studio\workspace\resource-catalog.json.gz --client-root $client
```

The catalog command scans and fingerprints the installed Data tree, follows exact active FileDef paths, and adds map-to-active-pack relationships. `--defer-client-visual-decode` leaves full summaries of installed visual packs out of the catalog-generation pass; MAP, Zone.inf, FileDef.inf, and animation-set references are still inspected, and the viewer validates each sprite it reads. It uses shared MAP, SPK, SPKI, and AFrame codecs; RGB565 Tile and ImageObject sprites render directly. Creature stand previews use the active frame and sprite packs and apply the color sets selected by server definitions.

In the installed Data set supplied for this proof of concept, Mang Hollow's eight animated MAP objects reference frame IDs 341–450 while the active `AnimationObject.afpk` contains five sets. Studio reports these compatibility warnings and omits those eight animation images; terrain and static object artwork render. This is specific to the supplied client resources and should be compared with the exact Windows client build before being treated as a general client limitation.

For the supplied installed packs, MAP static object type 3 uses `ImageObject.spk` RGB565 records and type 4 uses `ImageObject.sspk` shadow masks. Both sample packs were checked record-by-record against `guild_army_1F.map` and `castle_octavus.map`. Studio now rasterizes SSPK rows with the shared shadow-mask codec instead of misclassifying them as RGB565; the shadow alpha is only a preview choice. The warning for the cited sprites was therefore a viewer interpretation defect, not malformed installed artwork. Catalog browsers keep resource IDs unchanged in their selected identity and tooltip while showing decoded/translated text as the primary label.

On Windows, SQL source compilation accepts either the exact baseline hash or the same UTF-8 SQL after line-ending/BOM normalization. Any content change still fails baseline validation and requires a deliberate re-export/rebase; Studio does not overwrite authored SQL. This also allows project server overlays to load authored rows, including Mang's configured monster population, on Windows checkouts with CRLF endings.

Server and client-source resources have separate logical roots too. Configure them when you want the dependency inspector to resolve those catalog paths:

```powershell
.\\.venv-studio\\Scripts\\python.exe dark_studio\\app.py --catalog dark_studio\\workspace\\resource-catalog.json.gz --client-root $client --server-root 'C:\\src\\darkserver' --client-source-root 'C:\\src\\darkclient'
```

## Workspace setup

On first launch Studio loads `content\catalogs\resource-catalog.json.gz` and discovers manifests under `content\projects`. Use **Tools → Set resource catalog** for an installed-client combined catalog. Use **Tools → Set installed client root** to record a local root containing `Data`; resource filenames stay relative to that configured root. User settings live in `%APPDATA%\DarkEdenStudio\settings.json`.

## Stage 1: performance and resource workspace

In **Tools → Prepare resource workspace**, choose a directory outside the original client/server folders. Studio remembers that workspace and builds a persistent `resource-catalog.json.gz`, a flushed, batched `cache\client-inventory.jsonl`, and `cache\decoded-map-models.jsonl`. The catalog is built by the shared `content_tools.resources` builder with visual-pack deep decoding deferred. It keeps catalog identities root-relative and uses the configured server, client source, and installed client roots. The worker runs off the UI thread and reports the current phase, scanned-file count, and reused hashes. After a successful preparation it activates the combined catalog and decoded resources immediately. On later launches, Studio opens the prepared catalog first and incrementally refreshes it in the background.

When the inventory is prepared again, unchanged files reuse their previous SHA-256 when their path, size, and modification time match. Changed or new files are hashed again. The hash itself remains the stored content fingerprint; timestamps are only a local cache invalidation hint. If a client root moves, its local checkpoint is conservatively invalidated and rebuilt.

The optional prepared-map cache writes supported `.map`, `.smp`, and `.ssi` decodes under `prepared\readable\` using the shared map codecs. Unchanged files reuse decoded outputs; source additions, changes, and removals refresh the cache and its manifest. Unsupported or damaged individual files are recorded in `preparation-errors.json` and do not stop other supported map resources from being prepared. Generated caches live separately from project-authored sources and a full refresh only clears generated caches. The catalog relationship graph is rebuilt globally on refresh so cross-root and cross-family links remain consistent; map binary models and client content hashes are reused by fingerprint when unchanged. For one packed text resource, **Tools → Extract RPK archive** invokes the existing `content_tools extract-rpk` command and compatible UnRAR, writing to the destination you choose. Extraction needs `DARKEDEN_RPK_PASSWORD` in the environment used to launch Studio. It does not rebuild the RPK. Other visual packs are decoded lazily; Studio does not expand every creature frame into a huge readable dump.

The renderer paints diagnostic tile fills, collision tint, and the optional tile grid as viewport-aware graphics layers rather than thousands of per-cell scene objects. Sprite records are cached across maps by source/index fingerprint, rendered pixmaps use Qt's bounded 128 MiB memory cache plus a persistent 512 MiB LRU PNG cache under `cache\rendered-sprites`, and object drags update only the selected object's visuals and undo record. Prepared maps and raster cache keys are derived from source fingerprints. Original resources remain read-only; authored sources and generated workspace resources are separate.

Preparation defaults to incremental refresh. Choosing **Full resource rebuild** discards only the workspace inventory, decoded map models, prepared map outputs, and rendered raster cache before rebuilding. It never removes files under `content\projects` or under configured original roots. The resource workspace is rejected if it is located inside a configured original root. Preparation failures are listed with root-relative resource IDs, source filenames, and reasons in `preparation-errors.json`.

### Stage 1 performance sample

Headless Qt measurements on the Linux development container, with the installed client Data directory unavailable in this checkout. Times are milliseconds for scene load and a full canvas rebuild; each row is a single run and is indicative rather than a Windows benchmark.

| Workload | Before: scene items / load / rebuild | After: scene items / load / rebuild |
| --- | ---: | ---: |
| Mang Hollow, 64×64, 332 objects | 10,166 / 230.4 / 200.4 | 335 / 43.7 / 55.2 |
| Limbo Lair SE, 256×256 SMP collision grid | 6,651 / 296.7 / 324.0 | 3 / 269.8 / 263.5 |
| Drobeta NE, 256×256 SMP collision grid | 13,797 / 281.5 / 371.1 | 3 / 192.0 / 193.3 |
| Eslania SW, 256×256 SMP collision grid | 10,437 / 229.7 / 283.7 | 3 / 173.3 / 180.1 |

The Mang Hollow scene has about 97% fewer graphics items and loaded about 5.3× faster in this sample. A synthetic snapped drag of one Mang object took 14.1 ms and left the scene item count unchanged; undo/redo reuses the same scene objects. On the large stock grids, collision scene items fell by over 99.9%; total time remains dominated by copying and indexing 65,536 tile records. The stock rows use real repository SMP collision files projected into the canvas tile model, because the corresponding installed client MAP and sprite packs are not available in this restored checkout. They measure grid/collision scaling, not authentic-art decode or Windows GPU performance. Client-art cache behavior is regression-tested with cache-key invalidation fixtures, but still needs Thomas's installed-client comparison.

The stock “before” values were captured after consolidating diagnostic base tiles and removing hidden grid items, but just before the collision layer was consolidated; the Mang “before” values are from the original pre-optimization scene. Treat the rows as a staged profile, not as one perfectly identical benchmark build.

Preparation activates the combined catalog and refreshes the map browser automatically. The next launch reuses the selected workspace, inventory, map decode cache, and rendered rasters, then refreshes changed resources in the background. No server restart or database changes are part of this stage.

Project Mang is registered at `content\projects\project-mang\studio-project.json`. The manifest records project identity, base-game dependency, source groups, outputs, native identity claims, overrides, and provenance; it stores no decoded resource properties. Studio validates the manifest paths and discovers its client MAP sources automatically.

## Stage 3: resource inspection and visual authoring

The right-side inspector now defaults to a contextual **Properties** view, with raw decoded JSON retained under **Advanced JSON**. Map summaries organize counts and warnings; selected map tiles, objects, NPCs, and configured monster populations expose readable identity, position, appearance, animation, and collision facts. NPC, monster, item, quest, and dialogue catalog records use decoded or catalog-linked English labels and resource-specific summaries. Dependency rows show readable names and double-click navigation selects the related catalog resource when it has a browser entry.

NPC and monster entries attempt a lazy appearance preview using the shared active-resource relationships and codecs. When those configured client roots/resources are unavailable, the inspector reports the unresolved dependency instead of hiding the resource. For a resolved creature, the animation inspector exposes each action and all eight directions as **available**, **partial**, or **missing**, with frame selection and component-level diagnostics. A missing direction can be previewed as a mirrored in-memory draft from an available direction; frame IDs, sprite type/ID, vertical offset, and reflected horizontal placement are shown. This is a preview only: the native frame pack remains untouched and the generated draft cannot yet be saved or exported.

Catalog browsers include indexed searchable records, match counts, readable labels, and stable IDs in their tooltips. Search text is indexed once when the catalog or display language changes, rather than serializing every catalog entity on each keystroke. Monster spawn groups are summarized by distinct MType while retaining configured record counts and the explicit distinction from simulated live positions.

This checkpoint includes project-owned resource authoring. NPC, monster, item, quest, and dialogue browsers merge project source records with stock catalog entries and label each project entry with its provenance. For a project-owned record, the Properties tab now exposes direct text, numeric, checkbox, and dropdown controls; **Save project changes** writes the owning project's readable source, and **Discard edits** restores it. Changing selection with unsaved edits asks whether to save, discard, or cancel. **Full editor…**, **Duplicate selected into project**, and **Create new resource** remain available for the larger typed authoring form. Selecting an NPC on the map and selecting it in the NPC browser open the same project resource state, so its controls and selection-dependent validation stay synchronized.

#### Quest and dynamic dialogue editors

The **Quests** browser now lists quest definitions (runtime XML quest definitions and the SQL-backed mission definitions) instead of treating every quest-named support table as a quest. Reward, trigger, and other supporting records remain available through the shared dependency graph. SQL simple missions use a table-aware project editor: kill/gather quests edit their native target and goal; meet-NPC quests edit the NPC identities; mini-game quests edit the native game type. All expose native identity, quest giver, race/grade eligibility, time limit, event/level values, reward class, and an editable related ItemRewardInfo row. The editor preserves each table's actual columns. Target selectors use catalog identities and show when several monsters share a native SType target. Project presentation title/description are stored separately from native SQL fields.

The native `MonsterKillQuestInfo`, `GatherItemQuestInfo`, `MeetNPCQuestInfo`, and `MiniGameQuestInfo` records do not carry general prerequisite lists, a quest-zone field, or player-facing title/description fields. A quest's NPC determines where it is offered. The editor labels its project-only title/description as presentation metadata and does not invent unsupported native mechanics. Parsed XML quests remain accessible through the generic project editor; a complete structured XML quest authoring form is not included in this checkpoint.

The **Dialogue** browser now contains Script rows and linked English translation candidates, ordered/searchable by NPC owner and script identity; schema-only Script table entities are excluded. Script editing uses the server's native dynamic dialogue shape: one `Subject` prompt and up to 15 `Content` choices separated by `**`. The editor provides a branch tree, an in-game-style preview, and the shared 137-byte legacy dialogue compiler preview, while retaining normal multiline project text and the original source. English candidates are shown as unverified candidates and never replace source-language text.

Choice actions follow the server's actual Trigger mechanics. `AnsweredBy` associates an answer number with a ScriptID; `AskDynamic` takes another ScriptID. `SelectQuest` opens the quests eligible for that NPC and `QuestReward` uses that NPC's reward manager; neither action targets a single quest ID. Those actions are represented with their native semantics in the editor. Trigger branches are retained as project-owned `studio_dialogue` authoring metadata alongside the native Script row. This checkpoint does not yet compile those metadata branches into deployable Trigger SQL, nor compile a newly authored mission and its reward records into a server package; those remain part of the later connected export workflow. Existing source SQL and original installations are not modified.

Project NPC controls include name, identity, server appearance type, race restriction, color sets, numeric affiliation code, zone/minimap settings, description, appearance source, position, and saved facing direction. Race values are labeled as Slayer-only (0), Vampire-only (1), Ousters-only (2), Monster (3), and all player races (4 / `NPC_RACE_UNKNOWN`). The server source stores `ClanType` as a 16-bit code but provides no verified NPC-specific label set, so Studio keeps that value numeric instead of guessing meanings. **Saved facing direction** updates the project placement and map overlay on save; **Animation preview direction** and mirrored animation preview are explicitly preview-only. Missing-direction availability is shown beside the saved facing choice.

Authored rows are stored under the owning manifest's `studio_resources` source group, not in the generated resource catalog, prepared caches, stock client files, or base-game SQL. MangKeeper is the first registered example; its project record remains discoverable in the NPC browser and its edits/placement feed the map overlay. Project resources are saved atomically and carry the base resource/provenance association when duplicated. Native identity conflicts are rejected against matching catalog table records.

This is an authoring checkpoint, not a deployment/export implementation. Project-owned NPC edits are used by Studio's preview and overlay; the server SQL compiler/export path does not yet compile these generic resource records into deployment-ready SQL. Quest and dialogue models that lack a structured editable schema remain available through a structured-data field inside the project editor, and their relationship validation is not yet a complete quest workflow. Generated mirrored animation directions are still preview-only. The MAP readable-source save/export workflow remains the only project-resource compiler in this checkpoint. English labels depend on locale/client resources being present in the active catalog; when they are absent, native text may still be mojibake and the raw record remains available in Advanced JSON.

## Current scope and limitations

- Maps: shared MAP decoder/compiler, Mang Hollow 64×64 / 332 objects, 2:1 coordinate mapping, sprite-mask selection, snapped object movement, placement from known map object templates, duplication/deletion, terrain/collision paint, independent collision layer, hover coordinates, optional grid, undo/redo.
- Safe source workflow: edits remain in memory until saved as readable JSON. The shared `save_map_document_source` codec validates source before writing; **Save** updates the project MAP and paired SMP source when available, and **Compile to staging** calls the shared map compiler and checks client/server collision equality in a separate chosen output directory. No client/server installation or live database is written.
- Server overlay: stock NPC identities and their positions/directions are resolved from the shared catalog's `NPC` and `Triggers` rows, including catalog-linked `SetPosition` actions. Project SQL overlays are included as well. Monster populations come from the selected zone's configured `MonsterList`; they are shown as populations/regions, not simulated live positions. When catalog-linked client creature resources are configured, NPC/monster previews use those resources; otherwise Studio marks the appearance as unavailable.
- The map toolbar's **Names** selector switches between English display labels and decoded source-language labels. English NPC labels use the catalog's exact NPCID translation links, then catalog-linked NPC.inf resources; monster/item definitions use their existing English-name fields. Original seed text remains unchanged. `content_tools.text_encoding.decode_legacy_text` decodes CP949 payloads and repairs the known UTF-8/Latin-1 mojibake layers for display only.
- Dynamic server dialogue remains distinct from client NPCScript.inf and RPK translations. The current RPK path supports extraction, but Studio does not yet provide identity-aware translations for every dialogue, quest, item, and skill string. In particular, it does not treat an NPCScript.inf record or an RPK member as translated merely because its numeric index or filename appears to match.
- Asset browser: category-filtered terrain, static-object, animated-object, NPC, and monster entries with one-at-a-time lazy thumbnails; at most 300 matches are displayed. Object placement clones a known MAP object template so the binary's image-object identity and other metadata are preserved; a standalone pack sprite without a MAP object association cannot yet be placed safely. NPC and monster palette entries are preview-only; server-side placement editing is not implemented.
- Installed-client preview: catalog-resolved Tile, ImageObject, animation, and creature resources, lazy sprite decoding, palette-aware NPC/monster stand frames, and visible warnings for unresolved sprites or animation set references.
- NPCs, Monsters, Items, Quests, Dialogue, Assets: searchable stock and project-owned browsers with contextual properties, available creature direction previews, and incoming/outgoing catalog dependency edges. Map NPC selection and browser selection share the same resource editor state. Map overlays resolve project-authored placement/identity and render the active client stand frame when those catalog-linked resources are available.
- Projects: discovered project manifests and resolved source paths.
- NPC stand frames render from active Creature.inf, CreatureSprite.inf, Creature.cfpk, and Creature.ispk relationships, with color sets applied from server definitions; assets without resolvable visual dependencies retain a labeled placeholder. Monster spawn counts are visible as a zone-level configured region because the authored `MonsterList` does not establish live point positions. Timed animation playback and individual simulated monster positions are not implemented.
- The inspector defaults to contextual readable values and keeps raw decoded JSON on an Advanced JSON tab. Project NPC/monster/item/quest/dialogue edits are source-only at this checkpoint; generic server compilation, quest authoring workflows, and persisted mirrored animation output remain future work.
- Multi-resource consistency checks for simultaneous MAP/SMP/SSI edits and project-wide export manifests remain future work; current staging compilation is for readable MAP source directories and does not deploy server SQL. Object collision remains independently editable because the MAP footprint does not establish collision semantics.
