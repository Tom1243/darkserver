# Mang Hollow Windows client crash triage

## What the current evidence establishes

The server packet log shows the Mang Hollow entry update followed by
`GCSetPosition` and `GCAddNPC` for NPCID 8002 / SpriteType 44 immediately
before the crash report. In the checked-in legacy client handler,
`GCAddNPCHandler::execute` indexes `Creature.inf` by NPCID and gets the sprite
from that row; the packet's SpriteType is not used to choose the animation.
The original reserved row 8002 pointed at sprite 555, while sprite 44 is the
existing NPC animation used by the new server definition. The generated
`Creature.inf` now replaces that verified unused placeholder with the client
NPC record for sprite 44. Mang remains at client creature ID 13361 with sprite
40.

This is a confirmed client-content contract defect and has a focused regression
test. The specific access violation at `0x00595e00` is not yet symbolicated:
the workspace does not contain the installed Build 9200 executable, a matching
PDB/linker map, or a crash dump. The only checked-in `darkclient/windows/DarkEden.exe`
is a small PE32+ x86-64 console binary with a different image layout; it cannot
be used to map the reported address. The source address alone also does not
account for the crashed module's actual load base/relocation.

The checked-in client source opens the configured `Creature.inf`,
`QuestInfo.inf`, `Zone.inf`, and zone `.map` as loose files through
`FileOpenBinary` (direct `ifstream::open`). In this source path, the UI RPK
readers do not override those files. Because the installed Build 9200 binary
has not been matched to this source, the targeted collection below includes
the installed `FileDef.inf` and resource hashes to confirm what it actually
uses.

The uploaded `project-mang-client-inputs.tar.gz` is the original baseline
resource bundle, not a post-install snapshot: its three `.inf` files are
byte-identical to the saved references, and its only `Data/Map` file is
`devt.map` (it has no Mang map/minimap). It therefore cannot confirm which
generated files were present in the crashing Windows installation.

## Targeted Windows collection

Set `$ClientRoot` to the actual `DARKEDEN` directory. This records only the
client executable identity and the relevant loose definitions/maps; it does
not copy the whole client folder:

```powershell
$ClientRoot = 'C:\Games\DarkEden\DARKEDEN'
$Executable = Join-Path $ClientRoot 'DarkEden.exe'

Get-Item $Executable | Select-Object FullName, Length, LastWriteTime,
  @{Name='FileVersion';Expression={$_.VersionInfo.FileVersion}},
  @{Name='ProductVersion';Expression={$_.VersionInfo.ProductVersion}},
  @{Name='OriginalFilename';Expression={$_.VersionInfo.OriginalFilename}}
Get-FileHash $Executable -Algorithm SHA256

$RelevantFiles = @(
  'Data\Info\FileDef.inf',
  'Data\Info\Creature.inf',
  'Data\Info\QuestInfo.inf',
  'Data\Info\Zone.inf',
  'Data\Map\MangHollow.map',
  'Data\Map\MangHollow.mip'
)
foreach ($RelativePath in $RelevantFiles) {
  $Path = Join-Path $ClientRoot $RelativePath
  if (Test-Path $Path) { Get-FileHash $Path -Algorithm SHA256 }
  else { Write-Output "MISSING: $Path" }
}
```

For a full dump of the next reproduction, enable Windows Error Reporting local
dumps for this executable, enter Mang Hollow once, and send only the resulting
dump plus the command output above. Run in the same Windows user account as the
game:

```powershell
$DumpFolder = Join-Path $env:LOCALAPPDATA 'CrashDumps'
$DumpKey = 'HKCU:\Software\Microsoft\Windows\Windows Error Reporting\LocalDumps\DarkEden.exe'
New-Item -ItemType Directory -Path $DumpFolder -Force | Out-Null
New-Item -Path $DumpKey -Force | Out-Null
New-ItemProperty -Path $DumpKey -Name DumpFolder -PropertyType ExpandString -Value $DumpFolder -Force | Out-Null
New-ItemProperty -Path $DumpKey -Name DumpType -PropertyType DWord -Value 2 -Force | Out-Null
New-ItemProperty -Path $DumpKey -Name DumpCount -PropertyType DWord -Value 2 -Force | Out-Null
```

After reproducing, identify the newest `DarkEden.exe.*.dmp` in `$DumpFolder`
and send that file. It should preserve the exception record, module list/load
bases, and thread stacks needed for address mapping. If this registry key
already had settings before this test, export it first and restore those
settings afterward. Otherwise remove the temporary key when collection is
finished:

```powershell
Remove-Item -Path $DumpKey -Recurse -Force
```
