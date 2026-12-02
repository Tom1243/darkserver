# Visual resource foundation

The visual codecs and catalog integration are development-time tooling. The game
runtime does not load their JSON models or pay any catalog parsing cost.

## Formats covered

`content_tools.visual` reads and writes the following serialized resources:

| Format | Information preserved | Interpretation status |
| --- | --- | --- |
| `.spk` | Ordered sprite slots, width/height, raw RGB565 row words, trailing bytes | RGB565 run layout is checked; unusual row payloads remain preserved and are reported unresolved |
| `.ispk` | Ordered indexed sprite slots and raw indexed/direct-color row words | Same lossless raw representation; palette interpretation remains separate |
| `.aspk` | Alpha/color row words | Raw alpha representation preserved |
| `.sspk` | Shadow row words | Raw shadow representation preserved; rows are transparent-run/shadow-run masks, not RGB565 pixels |
| `.spki`, `.ispki` | Sprite record offsets and trailing bytes | Compared against decoded record boundaries when paired |
| `.cfpk` | Creature/action/direction/frame nesting, sprite slots and signed X/Y offsets | Frame references are checked against a same-stem indexed sprite pack when available |
| `.cfpki` | Creature record offsets | Compared against decoded creature boundaries |
| `.efpk` | Effect/direction/frame nesting, sprite slots, signed offsets and the original light/flag byte | Frame references are compared with compatible same-stem sprite packs where available |
| `.efpki` | Effect record offsets | Compared against decoded effect boundaries |
| `.afpk` | Map image-object animation sets, sprite IDs, and signed X/Y offsets | Frame IDs and sprite IDs can be checked against active map dependencies |
| `.afpki` | Animation set offsets | Compared against decoded animation-set boundaries |

Every recognized document retains ordered identifiers and unrecognized trailing
bytes. Sprite and frame records are represented as raw fields; a successful
decode/re-encode check proves byte preservation, not that all row encodings or
gameplay bindings have been semantically identified. The JSON model intentionally
does not flatten sprites to PNG. A raster preview is derivative data and is not
a reconstruction source.

Palette packs (`.ppk`) have a shared lossless codec that preserves RGB565 palette
words; resource packs (`.rpk`) and legacy palette/color sidecars are inventoried
but not fully decoded. `rasterize_rgb565_sprite` creates a preview from verified
SPK rows using the legacy viewer color-key behavior. `rasterize_shadow_sprite`
separately expands SSPK's transparent/shadow runs into a translucent black
editor overlay; its alpha is a preview setting, not a claim about the client's
exact blending equation. Indexed sprite families can
require palette/color-set metadata that is not yet universally joined to every
frame or map; those associations remain conditional or unresolved unless an
explicit runtime declaration is available. Raster previews are derived views,
not proof that every palette binding is understood.

## Use

Round-trip all supported packed visual files and paired offsets in an installed
client (the root can be the installation root or its `Data` directory):

```sh
python3 -m content_tools verify-visual-resources \
  --client-root /path/to/DARKEDEN/DARKEDEN
```

Export and recompile one binary resource without altering its raw records:

```sh
python3 -m content_tools visual-export /path/to/Creature.ispk /tmp/Creature.json
python3 -m content_tools visual-compile /tmp/Creature.json /tmp/Creature.roundtrip.ispk
cmp /path/to/Creature.ispk /tmp/Creature.roundtrip.ispk
```

`verify-visual-resources` reports exact round trips, recognized format totals,
unknown row semantics, unsupported packed formats and failed index checks. It
does not modify the installation. `resource-catalog --client-root` uses the
same decoders to attach compact format summaries to client asset entities. Exact
sidecar offset matches are verified dependencies; same-stem animation-to-sprite
pack associations are marked inferred until confirmed against installed assets
or runtime loading declarations. MAP tile and drawable image-object dependencies
are verified when the installed `FileDef.inf` selects the pack/index paths and
the MAP codec resolves their sprite IDs. Filename-token role hints (such as “item” or
“effect”) are also inferred rather than asserted as gameplay facts.

The codecs follow the client `SpriteLib`, `framelib`, and `tools/engine/sprite`
record layouts. Their purpose is to give later exporters, editors and pack
rebuilders one shared raw model without changing the client renderer.
