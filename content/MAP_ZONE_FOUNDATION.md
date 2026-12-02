# Map and zone catalog foundation

Map resources are included in the shared resource catalog. The server and
client formats describe different parts of a playable zone, so the catalog
keeps them as distinct assets and connects them through verified or inferred
references.

## Resource formats

- Server `.smp` files provide a zone header, dimensions, per-tile movement
  blocking flags, and portal records. The header zone ID, portal targets, and
  movement bits are decoded from the server format used by
  `src/server/gameserver/Zone.cpp`.
- Server `.ssi` files provide level-region rectangles as level/left/top/right/
  bottom records. The loader is `Zone::load` in the same server source file.
- Client `.map` files provide the client zone header, tile sprite IDs,
  properties and light values, plus placed image objects and their occupied
  tile positions. The decoder follows the reusable client parser at
  `tools/engine/sprite/src/zone.c` and its `MZone`/`MImageObject` serializers.
- `ZoneInfo` rows supply map filenames, zone access and gameplay restrictions,
  resurrection coordinates, and regular/event monster spawn definitions.
  NPC rows link to zones by their explicit `ZoneID`; NPC tile coordinates are
  not present in the seed table.

The build-time codec in `content_tools/maps.py` losslessly decodes and
re-encodes every server SMP/SSI fixture in the repository. It also decodes and
re-encodes supported client MAP tiles and image objects, retaining unknown
trailing bytes and legacy header width variants. `Zone::reload` consumes only
the portal type byte for unrecognized values (including 4 and 135), declines
to create a portal, and continues to the next cell. The codec preserves these
as opaque no-payload markers; round-trip support does not imply that the game
implements their behavior. Unknown image-object types still fail closed and
remain unresolved. Existing `tools/viewers/map_viewer` and
`tools/viewers/zone_parser` remain available for visual inspection and parser
cross-checking.

## Catalog relationships and status

`ZoneInfo.SmpFileName` and `ZoneInfo.SsiFileName` link to matching server map
assets. SMP portals link to target `ZoneInfo` rows by their embedded zone ID.
Portal coordinates and SSI rectangles are checked against available map
dimensions; questionable values remain unresolved for investigation.
Installed client MAP headers that match a server `ZoneInfo.ZoneID` are linked
as inferred because a source declaration connecting those files is not
available in the installed client layout. Numeric tile/object sprite IDs stay
visible in each client MAP model; their packed image-resource mapping is not
currently decoded.

When an installed client's `FileDef.inf` and `Zone.inf` are available, the
catalog also follows the configured zone table and its exact `filename` and
`info_filename` paths to the client MAP and minimap resources. It retains the
client Zone.inf record identity and links matching server ZoneInfo IDs as
inferred; numeric parity between two separate client/server tables is not by
itself proof of a universal runtime binding. Project Mang verified that
registration path for zone 8002 on its target client/server. The client MAP
header is identity evidence, while Zone.inf's explicit resource path is the
client-side file association.

SMP bit flags are retained as raw values. Runtime code interprets `0x01` as
underground blocked, `0x02` as ground blocked, `0x04` as flying blocked, and
`0x80` as a portal record; other bits are not normalized away. Zone access,
pay, premium, PK, portal, holy-land, availability, and opening-level fields
remain attached to the original seed row and a normalized zone model.

## Scan source checkouts and installations

The same `--client-root` option accepts either layout; repeat it to scan both
without losing source macro declarations:

```sh
python3 -m content_tools resource-catalog \
  --client-root /path/to/darkclient \
  --client-root /path/to/installed/DARKEDEN/DARKEDEN
python3 -m content_tools verify-resource-catalog
python3 -m content_tools verify-client-maps \
  --client-root /path/to/installed/DARKEDEN/DARKEDEN
```

Installed-client detection looks for a `Data/` tree at the root or beneath the
common `DARKEDEN/DARKEDEN` nesting. All files under that tree are inventoried
with relative path, size and SHA-256. This work is development-time only and
does not change server gameplay or client runtime behavior. The MAP verification
command decodes and re-encodes every `.map` file in the installed `Data/` tree,
then compares the complete byte streams and reports any unsupported or
non-lossless file with its path.

MAP object placement and server movement collision are separate inputs. The
map codec retains the 332 Project Mang image objects and per-cell tile data;
the strict pair verifier compares the full client blocking grid with the
server SMP movement flags. Keep resurrection destinations and character start
locations in their own database definitions; they are not map collision
properties.

## Editor boundary

This is catalog and codec groundwork, not the visual editor. The current
formats support independent tile flags and placements; a future editor can
expose reusable object definitions with per-instance overrides only after the
packed image-object metadata and all instance fields are mapped. Server SMP
collision/portal data and client visual MAP data will need coordinated export
validation. The installed client assets on Tower should be scanned to measure
coverage and check whether its MAP files use any additional legacy variants.
