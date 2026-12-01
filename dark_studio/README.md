# Dark Eden Studio — initial development milestone

This folder is the first working Windows desktop shell for the proposed Studio. It reads the shared unified catalog, discovers project manifests, and opens readable MAP sources plus installed binary MAP resources through shared map codecs. Map tiles, placed objects, IDs, occupied cells, and movement-property bytes are inspectable; panning, zooming, selection, layer toggles, and catalog dependency browsing are available.

The checked-in catalog snapshot does not contain installed-client asset entities, so by default the canvas uses an explicit geometry/ID diagnostic view. To draw authentic art, generate a combined catalog from the installed client root and launch with both `--catalog` and `--client-root`; the canvas follows catalog edges to active Tile, ImageObject, shadow, and available animation resources. It does not guess pack paths. The canvas displays the first frame of an animation set; timed playback is not implemented. The initial app is read-only; editing, compiling, and deployment workflows are later milestones.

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
.\.venv-studio\Scripts\python.exe -m content_tools resource-catalog --client-root $client --output dark_studio\workspace\resource-catalog.json.gz
.\.venv-studio\Scripts\python.exe dark_studio\app.py --catalog dark_studio\workspace\resource-catalog.json.gz --client-root $client
```

The catalog command scans the installed Data tree, follows exact active FileDef paths, and adds verified map visual relationships. The map canvas lazily decodes only referenced indexed sprites. It uses shared MAP, SPK, SPKI, and AFrame codecs; raster color-key behavior is matched to the existing client viewer source. RGB565 Tile and ImageObject sprites render directly; indexed sprite palette/color-set semantics remain conditional until their active associations are established.

Server and client-source resources have separate logical roots too. Configure them when you want the dependency inspector to resolve those catalog paths:

```powershell
.\\.venv-studio\\Scripts\\python.exe dark_studio\\app.py --catalog dark_studio\\workspace\\resource-catalog.json.gz --client-root $client --server-root 'C:\\src\\darkserver' --client-source-root 'C:\\src\\darkclient'
```

## Workspace setup

On first launch Studio loads `content\catalogs\resource-catalog.json.gz` and discovers manifests under `content\projects`. Use **Tools → Set resource catalog** for an installed-client combined catalog. Use **Tools → Set installed client root** to record a local root containing `Data`; resource filenames stay relative to that configured root. User settings live in `%APPDATA%\DarkEdenStudio\settings.json`.

Project Mang is registered at `content\projects\project-mang\studio-project.json`. The manifest records project identity, base-game dependency, source groups, outputs, native identity claims, overrides, and provenance; it stores no decoded resource properties. Studio validates the manifest paths and discovers its client MAP sources automatically.

## Current scope

- Maps: shared MAP decoder, real Mang Hollow 64×64 / 332 objects, 2:1 client map-cell geometry, tile/object selection, properties, collision overlay, pan/zoom.
- NPCs, Monsters, Items, Quests, Dialogue, Assets: searchable catalog entity browsers with decoded catalog properties and incoming/outgoing dependency edges.
- Projects: discovered project manifests and resolved source paths.
- No editing or compilation yet. No actual NPC/spawn placement layer is authored in the source MAP format.
