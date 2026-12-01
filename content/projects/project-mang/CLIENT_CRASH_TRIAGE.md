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

## MangKeeper invisibility and click investigation

The new logs confirm that the client receives `GCAddNPC(ObjectID=10011,
NPCID=8002, SpriteType=44, X=34, Y=30)`. The minimap marker comes from the
separate NPC-info list in zone entry, so that marker only confirms server zone
metadata; it does not prove that the drawable object rendered.

The world model and click rectangle share a resource path. The NPC handler
uses NPCID 8002 to select its complete `Creature.inf` row, which supplies
SpriteType 44 and the Slayer NPC wear data. `MCreature::SetCreatureType`
resolves that sprite through `CreatureSprite.inf`; `DrawCreature` uses the
resulting frame and sprite to draw the body and set the screen rectangle that
`GetCreatureIDAtPixel` uses for clicks. MangKeeper's generated `Creature.inf`
row is a byte-for-byte clone of working NPC row 108 after the name field, so
the body animation, tribe fields, and wear association match the working
sprite-44 NPC. The cross-resource validator resolves the
Creature.inf → CreatureSprite.inf → frame/sprite-range relationship for any
creature ID. Its facing-direction check also validates an action/direction
against the decoded active frame pack. The earlier sprite-record check covered the alternate
`Creature2.ispk` family, which the supplied `FileDef.inf` comments out; it is
not evidence for this client's active `Creature.ispk` resource.

A separate, confirmed client dependency was missing: the baseline `NPC.inf`
had no ID 8002 row. This keyed table is used by the NPC dialogue UI for the
portrait, description, and shop metadata; it does not participate in world
body rendering or hit testing. Working NPC row 108 maps to `NPCFace.spk` entry
12. The generated `NPC.inf` now adds MangKeeper ID 8002 with that same portrait
association, no shop templates, and a short description. The dynamic Mang
dialogue itself is carried in dynamic packets, so it does not require new
`NPCScript.inf` rows. The added table and its portrait/sprite-table
relationships now have regression checks.

The active `Creature.cfpk` and `Creature.cfpki` have now been supplied and
match the installed-client hashes previously reported. The existing codec
decodes 287 frame records; frame 42's `cfpki` offset matches its decoded `cfpk`
record offset (231051). In action 0 (`ACTION_STAND`), its frame counts by
direction 0–7 are `[0, 166, 0, 0, 0, 0, 0, 0]`. Direction 1 uses sprite IDs
6338–6343, the range declared by `CreatureSprite.inf` row 44. This confirms the
runtime cause: MangKeeper's `AtFirst` trigger placed it facing direction 0,
which has no stand frame. The renderer therefore has no sprite from which to
set the screen rectangle used for clicking. Smairovich faces direction 1 and
uses the same frame association, which has 166 stand frames.

The MangKeeper trigger now uses direction 1. No map, collision, monster, or
client binary asset has changed. I added `client-npc-facing-check` to validate
the Creature.inf → CreatureSprite.inf → Creature.cfpk action/direction chain,
and `verify-project-mang.sh --client-root <installed-client>` runs it against
the active client frame pack. This catches a missing frame before deployment.
The `NPC.inf` row remains a separate dialogue portrait dependency and cannot
cause the missing world body or click rectangle.

## MangKeeper click response and cross-race dialogue

`CGNPCTalkHandler` first checks whether the click satisfies an active global
quest meet-NPC objective. Otherwise, outside Holy Land/castle handling, a
Vampire talking to an `NPC_RACE_SLAYER` NPC receives `GCNPCResponse` followed
by `GCNPCSayDynamic`, then returns before the NPC's `TalkedBy` trigger is
examined. The client displays that packet string above the NPC; it does not
open `PCTalkBox`. This matches the observed refusal bubble and missing menu.

The bubble's message is selected as `STRID_ALERT_VAMPIRE` (StringPool ID 33)
in server code and loaded at runtime from the Tower database's
`DARKEDEN.SSStringPool` table. It is inherited server localization, not text
from `NPC.inf`, `NPCScript.inf`, or another client resource. The repository's
legacy SQL seed includes only SSStringPool IDs 0–9, so the exact active
ID-33 wording is held in Tower's database; the screenshot shows the deployed
localized string. Mang's authored Script row and client quest title are
English. No original NPC or shared StringPool row was changed.

MangKeeper's authored NPC row now uses race value 4,
`NPC_RACE_UNKNOWN` (neutral). For ordinary zone 8002, Zone initialization
loads all NPC race values; the three faction refusal branches match only race
values 0, 1, and 2. With neutral race, the Vampire, Slayer, and Ousters all
reach `TalkedBy` → `AskDynamic`, which sends the English Script row 16001.
The client's `GCNPCAskDynamicHandler` opens the dialogue box from the packet
subject and answer strings. Selecting answer 1 runs `SelectQuest`; the
existing quest manager filters the three Mang quest rows by player race and
grade. Answer 2 runs `QuestReward`.

Quest selection still respects existing server requirements: quest-taking
must be enabled, the character needs an open quest slot, and race/grade must
match. An active global quest whose current meet-NPC target is NPCID 8002
consumes the click first; that is pre-existing generic behavior. The reusable
race compatibility validator now checks quest giver race against every
player race represented in its quest definitions.

For future comparison with the client's exact NPC packet state, the server's
`makeGCAddNPC` serializes object ID, name, NPCID, SpriteType, main/sub colors,
coordinates, and direction. `GCAddNPCHandler` uses object ID for deduplication,
NPCID for the Creature.inf row, coordinates for position, direction for frame
selection, and colors for body rendering; it ignores the packet SpriteType for
body selection. A dynamic object ID or packet name difference therefore does
not account for this reproducible empty frame slot.

The earlier collection commands below remain useful only if the installed
executable/source mismatch or a future crash needs investigation; the active
frame-pack pair is no longer outstanding evidence.

```powershell
$ClientRoot = 'C:\Games\DarkEden\DARKEDEN'
$Relevant = @(
  'Data\Info\Creature.inf',
  'Data\Info\NPC.inf',
  'Data\Info\CreatureSprite.inf',
  'Data\Info\FileDef.inf',
  'Data\Image\Creature.ispk',
  'Data\Image\Creature.ispki',
  'Data\Image\Creature.cfpk',
  'Data\Image\Creature.cfpki',
  'Data\Image\CreatureShadow.cfpk',
  'Data\Image\CreatureShadow.cfpki',
  'Data\UI\Spk\NPCFace.spk',
  'Data\UI\Spk\NPCFace.spki'
)
$Exe = Join-Path $ClientRoot 'DarkEden.exe'
Get-Item $Exe | Select-Object FullName, Length,
  @{Name='FileVersion';Expression={$_.VersionInfo.FileVersion}},
  @{Name='ProductVersion';Expression={$_.VersionInfo.ProductVersion}}
Get-FileHash $Exe -Algorithm SHA256
foreach ($Relative in $Relevant) {
  $Path = Join-Path $ClientRoot $Relative
  if (Test-Path $Path) {
    Get-Item $Path | Select-Object FullName, Length, LastWriteTime
    Get-FileHash $Path -Algorithm SHA256
  } else {
    Write-Output "MISSING: $Path"
  }
}
```

The pack pair has been verified against the installed hashes. If a later
client build reports a different `Creature.cfpk` or `.cfpki` hash, collect
that pair and the corresponding client log lines; no other image archive is
needed for this directional check.

## Targeted Windows collection

Set `$ClientRoot` to the actual `DARKEDEN` directory. This records only the
client executable identity, generated client tables, and the active resource
pack/index pairs from the supplied FileDef; it does not copy the whole client
folder:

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
  'Data\Info\CreatureSprite.inf',
  'Data\Info\NPC.inf',
  'Data\Info\QuestInfo.inf',
  'Data\Info\Zone.inf',
  'Data\Map\MangHollow.map',
  'Data\Map\MangHollow.mip',
  'Data\Image\Creature.ispk',
  'Data\Image\Creature.ispki',
  'Data\Image\Creature.cfpk',
  'Data\Image\Creature.cfpki'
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

## Dynamic NPC dialogue line breaks

MangKeeper's subject is sent by the `AskDynamic` action as `GCNPCAskDynamic`.
`ScriptManager` loads `Script.Subject`, splits only on `**`, and trims only
leading/trailing whitespace. The packet writes the subject's byte length and
raw bytes; the client packet reader reconstructs that string and
`GCNPCAskDynamicHandler` passes it unchanged to `PCTalkBox`. There is no
special newline token or separate line-count field in this protocol.

The inherited static `GCNPCAsk` path is different: it sends a script ID and
the client looks up an `MString` in `NPCScript.inf`. `MString` resources store
a 32-bit length followed by the string bytes, so the resource format can
preserve LF characters. Both paths ultimately call the same dialogue widget.
In the checked-in client source, `C_VS_UI_DIALOG::SetMessage` calls
`TextService::WrapText`, which treats LF as a hard break and also wraps long
words by measured width. The old manual split code in `UIDialog::PopupPCTalkDlg`
is commented out; actual layout is the widget's responsibility.

The installed Windows client ignored LF in a dynamic subject, so LF is not a
working hard-break mechanism on that build. The subsequent live test showed
that 74 ordinary spaces after a 63-byte ASCII prefix (ending at byte offset
137) produce a visible line transition. This matches the supplied static
resource's repeated-space layout. I parsed all complete records in the
supplied file using its declared `MNPCScriptTable`/`CTypeTable`/`MString`
structure: 119 long fields contain 573 repeated-space runs, and every run
ends at a multiple of 137 bytes.
For example, static ScriptID 15001 has six padding spans at byte offsets and
lengths `65/72`, `203/71`, `338/73`, `477/71`, `611/74`, and `750/72`; their
ends are offsets 137, 274, 411, 548, 685, and 822. The bytes are literal
ASCII spaces, with no LF, CR, tab, NUL, escape sequence, or special delimiter.

This establishes a 137-byte row stride in the supplied resource and dynamic
live test, not a universal renderer hard-break opcode. The checked-in
`TextService::WrapText` uses measured glyph width. The padding fills to the
observed row offset, after which ordinary whitespace and the client's panel
layout produce the visible wrap. The target client, font, panel width, and
encoded character widths can affect whether every authored boundary is shown
as intended. The new reusable `compile_legacy_dialogue` authoring helper
converts LF-authored paragraphs into rows wrapped at CP949 byte boundaries
and pads each intermediate row to 137 bytes. SQL generation stores the
resulting legacy bytes in the latin1 Script columns. Single-line strings are
left byte-for-byte unchanged.

MangKeeper's source greeting now has three intentional lines. Its generated
SQL contains the compiled three-row representation, with padding of 66 spaces
after the 71-byte first row and 70 spaces after the 67-byte second row. The
helper and deterministic output have passed local regression checks. The
Windows render remains an external verification: confirm three separate
message baselines inside the dialogue panel. A database `HEX(Subject)` check
proves only the stored bytes, not the visual result.

## Static NPC text sample available in the uploaded client resources

The uploaded `Data/Info/FileDef.inf` declares
`FILE_INFO_NPC_SCRIPT_INFO : Data\\Info\\NPCScript.inf`. `InitGameInfo()` opens
that path through `FileOpenBinary()`, which opens a loose file directly; this
code path has no RPK fallback. The supplied `NPCScript.inf` is 332,262 bytes
with SHA-256
`eb6a66819973a543f098193849d77d44eccb2cb17acf105562cfe3816d80f7bf`.

For a long-dialogue comparison, static `ScriptID=15001`,
`OwnerID=Frederick`, `Subject[0]` is 866 bytes. This supplied client resource
is an English translation. Its matching server seed row stores the original
Korean as 542 CP949 bytes represented in JSON's Latin-1 codepoints; those
original bytes decode to Korean and include two LF bytes and four tab bytes.
The client resource's translated subject instead contains ASCII English,
with no CR, LF, tab, NUL, backslash escape, percent marker, or `**` delimiter.
It has six ordinary-space runs at offsets/lengths `65/72`, `203/71`,
`338/73`, `477/71`, `611/74`, and `750/72`. Each span ends on a 137-byte
boundary. For example, the first transition is:

```text
I'm not sure that you can't tell me about the details but it is[72 spaces]a little bit. Anyone has limits to growth.
```

The checked-in renderer measures glyph advances and wraps at pixel width; it
does not interpret padding as a delimiter. Its `TextService::NormalizeText`
keeps valid UTF-8 unchanged, otherwise tries CP949, EUC-KR, GBK, GB2312, then
Big5. `MString::LoadFromFile()` copies bytes unchanged on Windows in this
source; its GBK-to-UTF-8 conversion is only enabled on the Mac path. Therefore
glyph encoding can affect pixel measurements and which characters are
renderable, while the repeated spaces remain ordinary width-bearing spaces.
The current source can convert those long spaces into wrap/indent behavior
based on panel width, but they do not encode an unambiguous hard line break.

There is a data-integrity caveat: the supplied table header declares 1,436
scripts, but parsing according to the checked-in `MNPCScriptTable`/
`CTypeTable`/`MString` layout reaches EOF after 1,193 records, during the next
record ID. The archive checksum confirms the extracted file matches the
uploaded bundle; it does not prove this is the complete active Windows file.
The sample above occurs before the truncated tail. The provided client file
is localized English, so it cannot establish how the original Korean-language
client resource displays its original strings. To verify that exact resource,
provide the complete active Korean/original-language
`Data\Info\NPCScript.inf` and its size/SHA-256 from that installation. No
full client archive is needed.

The active resource can be checked with:

```powershell
$NpcScript = 'C:\Games\DarkEden\DARKEDEN\Data\Info\NPCScript.inf'
(Get-Item $NpcScript).Length
Get-FileHash $NpcScript -Algorithm SHA256
```
