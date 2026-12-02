# Unified resource catalog

`content/catalogs/resource-catalog.json.gz` is a generated, development-time index
of resource definitions and their dependencies. The server does not load it at
runtime. It leaves the existing database loading and resource behavior intact.
Its shared structure is described by `content/schema/resource-catalog.schema.json`.

## Generate and verify

From the server checkout:

```sh
python3 -m content_tools resource-catalog
python3 -m content_tools verify-resource-catalog
```

The checked-in snapshot is deterministic gzip-compressed JSON. To generate a
plain JSON working copy for an editor or inspection, pass an output path ending
in `.json`, for example `python3 -m content_tools resource-catalog --output
/tmp/resource-catalog.json`.

To include client declarations and any client assets available in that checkout:

```sh
python3 -m content_tools resource-catalog --client-root /path/to/darkclient
```

The builder also indexes the structured English translation checkpoint found
under the server root's `localization/` directory. Point at another copy with
`--localization-root /path/to/localization`; Studio can separately configure
the localization filesystem root under **Tools → Set English localization root**.

The client argument is optional. The catalog always indexes the server
definitions. When provided, it reads `VS_UI_filepath.h`, records known visual
tool locations, and indexes assets present under `English/Data` or
`DarkEden/`. The current client source checkout contains its resource macros
and viewers but not the full runtime asset collection; absent assets are
recorded as unresolved references.

`--client-root` also accepts an installed client root containing `Data/`, and
can be repeated to include both source declarations and installed assets. Map
formats and zone relationships are documented in [`MAP_ZONE_FOUNDATION.md`](MAP_ZONE_FOUNDATION.md).
Packed sprite and animation formats are documented in
[`VISUAL_RESOURCE_FOUNDATION.md`](VISUAL_RESOURCE_FOUNDATION.md).
Installed client identity, runtime path, and cross-resource requirements are
documented in [`CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md`](CLIENT_RESOURCE_DEPENDENCY_FOUNDATION.md).

## Stock NPC placement and display text

`NPC.ZoneID` identifies a server NPC definition's zone association, while
`Triggers.Actions` can establish the runtime zone, tile, and facing through a
`SetPosition` action. Catalog generation now decodes the action's MySQL escape
sequences, stores a parsed `trigger_model`, and links each uniquely name-matched
trigger to its NPC identity and destination zone. Studio follows those catalog
relationships when showing stock NPCs on a MAP. Multiple or unmatched trigger
owners are not promoted to verified NPC placement links.

The seed SQL file is UTF-8 text with legacy CP949 payloads represented through
Latin-1 code points. The catalog builder now reads the SQL syntax as UTF-8;
`content_tools.text_encoding.decode_legacy_text` repairs the known legacy
representations for display without rewriting source. For English NPC names,
the structured English checkpoint is indexed under a `localization` root and
joined to server NPC definitions by exact `NPCID`. Studio may also follow
`client-npc-record -> NPC.inf` catalog edges to use the installed client's
active/English name record. Existing `EName` fields remain the English source
for monsters and applicable database definitions. Script-level dialogue and
choice translations are indexed and linked to the exact `ScriptID` as inferred
candidates; the missing NPCScript.inf parser means segment identity is not
verified yet. Item/skill translations are not joined by filename similarity.

For a large installed `Data/` tree, inventory files in flushed JSONL batches
before the dependency join. Hashes are streamed and visual payloads can be
left unopened; batch size is configurable. The relationship checkpoint is
written after all resource families have been joined against the complete
entity inventory, so cross-batch targets are not treated as missing:

```sh
python3 -m content_tools resource-catalog \
  --client-root /path/to/installed-client \
  --defer-client-visual-decode \
  --inventory-checkpoint /tmp/darkeden-client-inventory.jsonl \
  --inventory-batch-size 64 \
  --output /tmp/resource-catalog.json.gz
python3 -m content_tools verify-resource-catalog \
  --catalog /tmp/resource-catalog.json.gz
```

The inventory checkpoint records logical root, root-relative path, size,
SHA-256, and an explicitly inferred coarse family hint. The companion
`.relationships.jsonl` records the final globally reconciled edges and
unresolved-reference batches, including endpoint identities. These files are
reproducible checkpoints, not a competing catalog format. The catalog remains
the authoritative graph. The generator holds compact graph metadata in memory;
it does not retain sprite or map payloads, and lazy visual access is used for
indexed pack inspection.

File entities carry root-qualified identities and root-relative `source`
paths: `file:server:<path>`, `file:client-source:<path>`, and
`file:client-install:<path>`. Registered projects and outputs use
`file:project/<project-id>:<path>` and
`file:generated/<project-id>/<artifact-kind>:<path>`. Catalog paths never
depend on a developer's workspace extraction location. Tools resolve a file
by mapping the identity's logical root to a user-configured directory. A
project manifest records dependencies, resource groups, generated outputs,
checksums, and native identity claims; the builder registers these in this
same graph and flags unregistered project dependencies and ID collisions for
review. `base-game` dependencies point to the supplied server, client-source,
and installed-client logical root entities rather than pretending the base
game is a separately authored content project.

Catalogs include a `tooling` selector registry that points from resource
roots, suffixes, entity kinds, or declared paths to existing parsers,
compilers, validators, commands, and documentation. Entries explicitly mark
inventory-only or unsupported formats; they do not duplicate decoded resource
properties. Studio derives project/generated root locations from loaded
manifests and resolves catalog identities through the user's configured roots.

## Current coverage

The generator reuses the SQL row parser and item/option ID map from
`content_tools.catalog`, and the lossless treasure decoder/compiler from
`content_tools.treasure`. It catalogs every table structure and every parsed
seed row in `initdb/DARKEDEN.sql`, alongside item definitions/options,
monsters, NPCs and dialogue, zones, triggers, skills, quests, and reward/looting
data. Table entities include their columns, primary key, seed row count, and
categories. Category evidence is marked verified when derived from explicit
definitions or an implemented resource parser, and inferred when based on a
legacy table naming convention. Seed rows remain attributed to the development
SQL dump, including rows in runtime and persistent-state tables. Item tables
are discovered from `ItemClass` names and their `ItemType` table shapes. Effect
class IDs come from the server's `Effect::EffectClass` enum, with links from
effect items and monster defaults where the IDs/names match.
It also inventories server `.bin`, `.ssi`, `.smp`, Lua source/bytecode, and XML
files. Quest XML records include prerequisites, action tags/attributes, and
dialogue text. Client declarations and available assets are joined into the
same entity/dependency graph.

For an installed client, the graph resolves exact `FileDef.inf` paths, decodes
`Zone.inf` through the shared codec, follows its explicit map/minimap paths,
and joins NPC/creature identity records through `CreatureSprite.inf` to the
configured frame pack. MAP tile IDs link to the active Tile pack/index. MAP
object type selects regular ImageObject sprites, shadow sprites, regular
animation frames, or shadow animation frames. The catalog follows active
`FileDef.inf` paths to the corresponding pack/index and checks referenced
sprite/frame ranges through shared codecs and client renderer dispatch. Type 7
interaction objects use the regular animation frame path through their
`MAnimationObject` base; the declared InteractionObject frame pack is not
treated as active because the client source does not load it in that path.
These links are built only when an installed client root supplies the active
`FileDef.inf` and MAP inputs. Direct RGB565 tile and image-object packs need no
separate palette pack; indexed visual families still require explicit
palette/color-set evidence. The codec remains the source of decoded properties;
catalog record nodes store identity and source only. See the client dependency
foundation for the evidence and conditional-validation boundaries.

Dependencies use `status: "verified"` only when they resolve through an
explicit ID, exact SQL name match, file declaration, or a runtime parsing rule
confirmed in the server source. Repeated identical edges are compacted and
carry an `occurrences` count. Unresolved references are listed separately in
`unresolved_references`, with the source field and reason. Plausible filename
or same-stem visual associations are explicitly marked `inferred` with their
evidence; consumers must not treat them as confirmed runtime bindings.
Where runtime selection depends on a condition, edges may carry a `condition`
alongside the evidence. Each race-specific monster treasure edge now records
the owner race that selects that file in `MonsterManager`; all three variants
are valid definitions, while a given death selects the matching race table.

## Known gaps

- `TravelWay.xml` uses numeric waypoint IDs, but `WayPointInfo` has no matching
  ID column. Those references remain unresolved rather than being joined by
  row order or coordinate guesses.
- Some quest and event resource IDs refer to dynamic zones or effect classes
  outside the parsed `Effect::EffectClass` enum.
- Lua references are linked when scripts explicitly declare item-class and
  option IDs or when `luaAllCompile` names a source/bytecode pair. Arbitrary
  computed Lua expressions are not evaluated.
- Client macro paths may be composed from symbols, and a source checkout may
  not include the full client asset pack. Macro expressions remain symbolic
  when they cannot be expanded safely.
- `MonsterKillQuestInfo.TargetSType` resolves to all matching `MonsterInfo`
  rows when several monster records share a sprite subtype. The graph preserves
  the candidate set; consumers should not treat the subtype as a unique
  monster identity.

These are relationship-resolution limits, not runtime validation failures.
Some client palette/resource pack variants and computed Lua references still
need dedicated parsers. Existing client-side viewers for items, creatures,
effects, maps, sprites, and zones remain reusable entry points for future editors.

The SQL catalog is generated from the original development schema and seed
records. It categorizes rather than drops database tables and rows: static game
definitions, database structures, default seed data, runtime/persistent state,
configuration resources, and legacy or semantically unresolved resources.

Quest/event normalization, dormant source retention, Lua dependency parsing, and
the server/client dialogue flow are described in
[`QUEST_EDITOR_FOUNDATION.md`](QUEST_EDITOR_FOUNDATION.md).
