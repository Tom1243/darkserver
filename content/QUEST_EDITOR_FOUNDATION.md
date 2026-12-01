# Quest and event catalog foundation

`quest_catalog` is embedded in the shared generated resource catalog. Quest and
event source files remain in their original XML formats. The normalized model
adds editor-friendly fields without replacing the original ordered XML tree.
Generate the compressed default snapshot and validate it with:

```sh
python3 -m content_tools resource-catalog --client-root /path/to/darkclient
python3 -m content_tools verify-resource-catalog
```

For an uncompressed working copy, pass `--output /tmp/resource-catalog.json`.

## Coverage and status

The catalog scans active, backup, test, and versioned quest/event XML files,
including parse failures and empty documents. It retains each source and its
status. Runtime-active status is based on server loaders: `SimpleGQuest.xml`
and `EventGQuest.xml` are loaded by `GQuestInfoManager`; `EventCheckPoint.xml`
is loaded by `GQuestCheckPoint`. Other copies remain marked dormant or legacy,
not discarded. XML decoding handles the UTF-8, CP949/EUC-KR, and stale Latin-1
declarations found in these files; each source keeps a raw-byte SHA-256.

XML quest entities include identity, name/description when present, race/level
and other `Happen` conditions, `CompleteQuest` prerequisites, starting and
ending NPC candidates, ordered completion steps, fail conditions, rewards,
dialogue strings, and the complete source tree. Server-supported element tags
are derived from `GQuestElementFactory`. Unsupported tags and missing IDs stay
visible as unresolved references. NPC and zone IDs that match seed definitions
are verified; starting/ending NPC roles based on first/last interaction order
are explicitly inferred.

The catalog also normalizes the older SQL-backed kill, gather, meet-NPC, and
mini-game quest rows. Fields absent from those definitions, such as names or
descriptions, remain null and are listed as unavailable instead of fabricated.
Top-level event records such as `EventCheckPoint` entries become event trigger
entities with zone relationships. Race-specific `Quest *.bin` files remain
inventoried and are marked legacy/unparsed until their binary layout is known.

## Dialogue flow

Quest behavior and quest presentation are split across the two repositories:

- The server loads `SimpleGQuest.xml` and `EventGQuest.xml`, evaluates their
  condition/action stages, then sends `GCExecuteElement` with quest ID, phase,
  and step index. It does not send that step's dialogue text in this packet.
- The client loads `QUEST_XML_FILE` and `QUEST_EVENT_XML_FILE` from
  `RPK_TUTORIAL_ETC` and resolves the displayed quest text from its local XML.
  English patches can therefore translate those client-side strings while the
  server keeps its own behavior XML. The source checkout contains the macro
  declarations, not the packed XML payloads, so byte-for-byte client/server
  text correspondence remains unresolved.
- Legacy `GCNPCSay` and `GCNPCAsk` packets carry script IDs and indices; client
  handlers look up strings in `MNPCScriptTable` (`NPCScript.inf`, selected by
  the runtime `FILE_INFO_NPC_SCRIPT_INFO` file definition). The commented
  `Data/Info/NPCScript.inf` path in `Client/MFileDef.h` is only a legacy hint.
- `GCNPCSayDynamic` and `GCNPCAskDynamic` carry text strings directly. The
  server's `ActionSayDynamic`/`ActionAskDynamic` use `Script` table
  `Subject`/`Content` segments split by `**`; these records are modeled
  separately from client-local ID-based dialogue. Matching their text to the
  absent client NPC script pack remains unresolved.

Dialogue line layout is a client behavior, not part of the server packet
format. Dynamic `Ask` sends a length-prefixed subject string and the client
passes it to the same dialogue widget used by static `Ask`. The installed
Project Mang client ignored LF in this dynamic path. Its live test did show a
visible wrap after padding a 63-byte prefix with 74 ASCII spaces, reaching
byte offset 137. In the complete records readable from the supplied static
`NPCScript.inf`, 573 repeated-space runs in 119 long dialogue fields all end
at multiples of 137 bytes. This is evidence of a 137-byte row convention in
that resource. Spaces are still
ordinary bytes, not a hard-break token. Visible placement is produced by the
client text layout, so pixel font metrics, panel width, client build, and
encoded glyph widths may affect the result. The 137-byte compiler format is
deterministic, but only an in-client render confirms the visual output.

`content_tools.dialogue_text.compile_legacy_dialogue` accepts LF paragraphs,
wraps on CP949 byte boundaries at 137 bytes, and pads each intermediate row
to the next 137-byte boundary. It passes the compiled Latin-1 byte
representation to the SQL compiler because legacy `Script` columns store
CP949 bytes under the database's `latin1` charset. New dialogue can remain
readable multiline Unicode in JSON; SQL output carries the legacy padded
form. Existing single-line values retain their bytes unchanged. Validate the
resulting rendering against the exact target client.

Lua sources and compiled `.luc` counterparts continue to be cataloged. The
dependency scanner also recognizes literal Lua `require`, `dofile`, and
`loadfile` references, separating exact matches from inferred basename matches.
Quest XML keeps explicit `.lua` references when present; it does not evaluate
arbitrary script expressions. A `Script` element in GQuest XML is a registered
quest/UI execution element, not evidence that the quest invokes a Lua file.

## Verification boundary

This is development-time parsing and indexing; it changes no runtime or client
executable behavior. The current catalog validates resource relationships but
does not prove that a newly authored quest is playable. Before the first new
quest, remaining checks include matching the client RPK XML copy, confirming
NPC script assets, validating every action against server element behavior,
and testing the quest in-game.
