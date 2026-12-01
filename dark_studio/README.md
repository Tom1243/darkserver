# Dark Eden Studio — V1 map-rendering proof of concept

This is the first runnable Studio milestone. It reads the shared unified catalog, discovers project manifests, and opens readable MAP sources plus installed binary MAP resources through shared map codecs. With an installed-client catalog it renders the actual Tile and ImageObject artwork, not only geometry or sprite IDs. Map tiles, placed objects, IDs, occupied cells, and movement-property bytes are inspectable; panning, zooming, selection, layer toggles, and catalog dependency browsing are available.

The checked-in catalog snapshot does not contain installed-client asset entities, so by default the canvas uses an explicit geometry/ID diagnostic view. To draw authentic art, generate a combined catalog from the installed client root and launch with both `--catalog` and `--client-root`; the canvas follows catalog edges to active Tile, ImageObject, shadow, and animation resources. It does not guess pack paths. The command below defers full decoding of every installed sprite pack to avoid large transient memory use. Studio decodes only referenced indexed sprite records through shared codecs and reports missing or incompatible records in Validation. The canvas displays the first frame of a valid animation set; timed playback is not implemented. Editing, compiling, and deployment workflows remain future milestones.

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

The catalog command scans and fingerprints the installed Data tree, follows exact active FileDef paths, and adds map-to-active-pack relationships. `--defer-client-visual-decode` leaves full summaries of installed visual packs out of the catalog-generation pass; MAP, Zone.inf, FileDef.inf, and animation-set references are still inspected, and the viewer validates each sprite it reads. It uses shared MAP, SPK, SPKI, and AFrame codecs; RGB565 Tile and ImageObject sprites render directly. Indexed sprite palette/color-set semantics remain conditional until their active associations are established.

In the installed Data set supplied for this proof of concept, Mang Hollow's eight animated MAP objects reference frame IDs 341–450 while the active `AnimationObject.afpk` contains five sets. Studio reports these compatibility warnings and omits those eight animation images; terrain and static object artwork render. This is specific to the supplied client resources and should be compared with the exact Windows client build before being treated as a general client limitation.

Server and client-source resources have separate logical roots too. Configure them when you want the dependency inspector to resolve those catalog paths:

```powershell
.\\.venv-studio\\Scripts\\python.exe dark_studio\\app.py --catalog dark_studio\\workspace\\resource-catalog.json.gz --client-root $client --server-root 'C:\\src\\darkserver' --client-source-root 'C:\\src\\darkclient'
```

## Workspace setup

On first launch Studio loads `content\catalogs\resource-catalog.json.gz` and discovers manifests under `content\projects`. Use **Tools → Set resource catalog** for an installed-client combined catalog. Use **Tools → Set installed client root** to record a local root containing `Data`; resource filenames stay relative to that configured root. User settings live in `%APPDATA%\DarkEdenStudio\settings.json`.

Project Mang is registered at `content\projects\project-mang\studio-project.json`. The manifest records project identity, base-game dependency, source groups, outputs, native identity claims, overrides, and provenance; it stores no decoded resource properties. Studio validates the manifest paths and discovers its client MAP sources automatically.

## Current scope

- Maps: shared MAP decoder, real Mang Hollow 64×64 / 332 objects, 2:1 client map-cell geometry, tile/object selection, properties, collision overlay, pan/zoom.
- Installed-client preview: catalog-resolved active Tile and ImageObject packs, lazy sprite decoding, and visible warnings for unresolved sprites or animation set references.
- NPCs, Monsters, Items, Quests, Dialogue, Assets: searchable catalog entity browsers with decoded catalog properties and incoming/outgoing dependency edges.
- Projects: discovered project manifests and resolved source paths.
- No editing or compilation yet. No actual NPC/spawn placement layer is authored in the source MAP format.
