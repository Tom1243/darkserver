# Client resource dependency foundation

The shared resource catalog can inventory an installed client alongside the
server seed and authored SQL. It uses the client codecs and records dependency
edges without copying decoded table properties into a second catalog model.
The row values remain available through `client_zone`, `client_creature`, and
`client_npc` parsers.

```sh
python3 -m content_tools resource-catalog \
  --client-root /path/to/installed/DARKEDEN/DARKEDEN \
  --output /tmp/resource-catalog.json
python3 -m content_tools verify-resource-catalog \
  --catalog /tmp/resource-catalog.json
```

## What the installed-client graph resolves

- `FileDef.inf` declarations link to exact files under the scanned `Data/`
  tree. The relation means “this configuration property names this resource”; a
  property is called runtime-active only where the consuming client source or
  the target installation has been checked. Commented properties are ignored.
- The configured `FILE_INFO_ZONE` table is decoded with the lossless Zone.inf
  codec. Each zone record links to its explicit `filename` map and
  `info_filename` minimap when those exact paths exist.
- A client MAP resource is decoded. Its tile IDs link to the active Tile
  pack/index. Object type 3 links to regular ImageObject sprites; type 4 links
  to shadow sprites. Types 5 and 7 use `AnimationObject.afpk/.afpki` and regular
  ImageObject sprites; type 6 uses `AnimationObjectShadow.afpk/.afpki` and the
  shadow sprite pack. The catalog checks referenced animation set and sprite
  ranges when the active packs are available. The client source confirms type
  dispatch in `MZone.cpp`, frame-pack loading and draw selection in
  `MTopView.cpp`, and type 7's inheritance from `MAnimationObject`. These
  relationships are absent when Studio uses a catalog generated without the
  matching installed client.
- A client Zone.inf record and server `ZoneInfo` row with the same numeric ID
  are linked as **inferred**. The codebases store separate tables; parity was
  observed in Project Mang, but matching numbers alone do not establish an
  engine-level binding for every client/server build.
- Client NPC and creature records remain distinct. An `NPC.inf` record links
  to a `Creature.inf` row with the same NPCID, then the creature row links to
  its `CreatureSprite.inf` records and their configured `Creature.cfpk` frame
  records. These edges follow explicit table indices and fields.
- NPC portrait metadata remains separate from the world body. Where
  `FileDef.inf` configures `FILE_SPRITE_NPCFACE`, the catalog records the
  NPC metadata dependency on that portrait pack. This preserves the distinction
  between a missing portrait association and a body-rendering failure.
- The existing visual codec checks indexed pack offsets, frame sprite ranges,
  and packed record boundaries. `client-npc-facing-check` additionally checks
  that the actual action/direction selected by the server has frames for every
  creature body sprite. A valid frame ID does not guarantee every direction
  exists.

Dependency status remains evidence-based. Exact FileDef paths, record indices, decoded table fields, and MAP-to-pack
relationships sourced from the active client configuration and map parser are
verified relationships. Same-number server/client
zone IDs are inferred. Direction compatibility is a conditional validation
because it requires the server-selected action/direction. Runtime use is
installation-specific: the checked-in source documents `FileDef.inf` and
loose-file access, while an installed executable may differ and should be
identified by build and resource hashes when behavior is in question.

## Operational and behavior boundaries

- File identities distinguish `file:server:`, `file:client-source:`, and
  `file:client-install:` roots. Their `source` paths are relative to the
  corresponding configured root; absolute workspace extraction paths do not
  belong in dependency identities.

- Client loose `.inf`, `.map`, `.mip`, `.cfpk`, and sprite-pack resources are
  not interchangeable with RPK contents. The source client opens configured
  tables and map files as loose paths; `CRarFile` separately maps an `.rpk` to
  its same-stem directory for archive members. Cataloging an archive does not
  establish that it overrides a loose file.
- Client zone files and server SMP/SSI files have different roles. The client
  map controls rendered tiles/objects; the server SMP controls movement
  blocking and portals; SSI supplies level rectangles. Use
  `map-verify-pair` for collision parity rather than assuming identical-looking
  maps imply identical collision.
- `Creature.inf` identity and `CreatureSprite.inf` appearance are separate
  identities. Monster `MType`, server `SType`, client creature row, sprite
  type, frame ID, and pack sprite IDs must remain distinct in authoring and
  validation.
- Database quest objective targeting by `TargetSType` resolves to every
  matching monster definition in the catalog. A shared appearance does not
  make a target unique; use a unique server SType when exact kill tracking is
  intended. Race/grade eligibility, NPC interaction race, open quest slots,
  and quest-enabled state are different gates. The reusable NPC/quest race
  validator checks only the early NPC faction gate against the quest races.
- Static NPC dialogue uses local `NPCScript.inf` identifiers; dynamic
  `AskDynamic` carries server-authored text inline. GQuest XML behavior is
  server-side while quest presentation is resolved from client-local XML. The
  shared quest catalog describes those paths but cannot prove that an arbitrary
  dynamic string renders correctly in a particular executable.
- Project Mang verified a legacy dynamic-dialogue authoring convention: LF was
  ignored in the installed Windows client, while padding intermediate CP949
  text rows to byte boundaries on a 137-byte stride rendered three intentional
  lines in its live test. The compiler supports multiline source and produces
  that padded representation. The evidence does not establish a hard-break
  opcode or universal pixel-width behavior across client builds and fonts.
- The client-generated quest-selection introduction is shared behavior and
  was not customizable per NPC through the existing server definitions. The
  authored Mang greeting/options are English; that inherited text is outside
  Mang's Script rows.

## Remaining limits

The graph does not yet decode every client `Info/*.inf` layout, map every
indexed palette/color-set selector to its visual palette semantics, perform a
full client executable/version compatibility matrix, parse arbitrary client scripts,
or infer all packet-driven behavior from server definitions. Installed inputs
are evidence snapshots, not guarantees about a different Windows installation.
The direction validator currently requires the selected direction to be
provided by the authoring or deployment workflow; it does not statically derive
all runtime NPC directions from every trigger grammar.
