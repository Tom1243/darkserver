# Dark Eden Studio — interactive map editor development

Studio reads the shared unified catalog, discovers project manifests, and opens readable MAP sources plus installed binary MAP resources through shared map codecs. With an installed-client catalog it renders active Tile and ImageObject resources. Tiles, pixel anchors, occupied cells, and collision bytes use separate coordinate/property views. Sprite hit-testing uses the sprite transparency mask; the canvas draws the selected sprite bounds and occupied-cell footprint separately. The map toolbar supports a tile grid, hover coordinates, object move/place/duplicate/delete, terrain painting, collision painting/erasing, undo/redo, readable-source saving, and isolated staging compilation. When a project has a same-named SMP source, collision strokes edit both grids as one undoable change and saving writes both readable sources.

The checked-in catalog snapshot may not contain the installed-client visual edges. Generate a combined catalog from the installed root and launch with both `--catalog` and `--client-root`; Studio follows the shared catalog edges rather than maintaining pack filenames. It defers decoding until a sprite is needed. The canvas displays the first frame of an animation set; timed playback is not implemented.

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

Server and client-source resources have separate logical roots too. Configure them when you want the dependency inspector to resolve those catalog paths:

```powershell
.\\.venv-studio\\Scripts\\python.exe dark_studio\\app.py --catalog dark_studio\\workspace\\resource-catalog.json.gz --client-root $client --server-root 'C:\\src\\darkserver' --client-source-root 'C:\\src\\darkclient'
```

## Workspace setup

On first launch Studio loads `content\catalogs\resource-catalog.json.gz` and discovers manifests under `content\projects`. Use **Tools → Set resource catalog** for an installed-client combined catalog. Use **Tools → Set installed client root** to record a local root containing `Data`; resource filenames stay relative to that configured root. User settings live in `%APPDATA%\DarkEdenStudio\settings.json`.

Project Mang is registered at `content\projects\project-mang\studio-project.json`. The manifest records project identity, base-game dependency, source groups, outputs, native identity claims, overrides, and provenance; it stores no decoded resource properties. Studio validates the manifest paths and discovers its client MAP sources automatically.

## Current scope and limitations

- Maps: shared MAP decoder/compiler, Mang Hollow 64×64 / 332 objects, 2:1 coordinate mapping, sprite-mask selection, snapped object movement, placement from known map object templates, duplication/deletion, terrain/collision paint, independent collision layer, hover coordinates, optional grid, undo/redo.
- Safe source workflow: edits remain in memory until saved as readable JSON. The shared `save_map_document_source` codec validates source before writing; **Save** updates the project MAP and paired SMP source when available, and **Compile to staging** calls the shared map compiler and checks client/server collision equality in a separate chosen output directory. No client/server installation or live database is written.
- Server overlay: project/catalog ZoneInfo and MonsterInfo definitions produce a configured monster-population region; manifest-declared SQL sources contribute NPC definitions and trigger `SetPosition` coordinates. MangKeeper appears at (34,30), direction 1. These are configured definitions, not live server simulations.
- Asset browser: category-filtered terrain, static-object, animated-object, NPC, and monster entries with one-at-a-time lazy thumbnails; at most 300 matches are displayed. Object placement clones a known MAP object template so the binary's image-object identity and other metadata are preserved; a standalone pack sprite without a MAP object association cannot yet be placed safely. NPC and monster palette entries are preview-only; server-side placement editing is not implemented.
- Installed-client preview: catalog-resolved Tile, ImageObject, animation, and creature resources, lazy sprite decoding, palette-aware NPC/monster stand frames, and visible warnings for unresolved sprites or animation set references.
- NPCs, Monsters, Items, Quests, Dialogue, Assets: searchable catalog entity browsers with decoded catalog properties and incoming/outgoing dependency edges. Map overlays resolve MangKeeper's server position and identity through project SQL and render the active client stand frame when those catalog-linked resources are available.
- Projects: discovered project manifests and resolved source paths.
- NPC stand frames render from active Creature.inf, CreatureSprite.inf, Creature.cfpk, and Creature.ispk relationships, with color sets applied from server definitions; assets without resolvable visual dependencies retain a labeled placeholder. Monster spawn counts are visible as a zone-level configured region because the authored `MonsterList` does not establish live point positions. Timed animation playback and individual simulated monster positions are not implemented.
- The inspector provides contextual readable values but its raw decoded JSON remains available in the same panel; rich per-field forms for NPC/quest editing are not part of this map-editor checkpoint.
- Multi-resource consistency checks for simultaneous MAP/SMP/SSI edits and project-wide export manifests remain future work; current staging compilation is for readable MAP source directories and does not deploy server SQL. Object collision remains independently editable because the MAP footprint does not establish collision semantics.
