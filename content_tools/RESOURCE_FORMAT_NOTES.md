# Client resource format findings

These notes describe what the checked-in client loaders and writers establish. A successful byte-exact round trip establishes serialization, not that a particular runtime path uses the resource.

## Animation packs and indexes

`Client/framelib/CFramePack.h` writes a little-endian `uint16` record count to both the pack and index, then serializes each record to the pack and writes one absolute 32-bit pack offset per record to the index. The `CFPK` record is nested action, direction, and frame counts; a creature frame is a `uint16` sprite id and signed 16-bit x/y offsets. The `EFPK` record is direction and frame counts; effect frames add one byte whose top bit is background and whose low seven bits are light. The codecs preserve that byte exactly.

`CFrameSet::LoadFromFile` also has an internal index format, but it is not the sidecar format produced by `CFramePack::SaveToFile`. The verifier compares a sidecar to record boundaries and reports malformed indexes or incorrect relationships separately from a decodable pack.

## PPK palettes and sprite rows

`MPalettePack::LoadFromFile` reads a 16-bit palette count. Each palette loader reads a byte color count followed by that many 16-bit words. The file stores RGB565 words. Depending on the client display mode, `MPalette555::LoadFromFile` projects those words to RGB555 in memory; the codec keeps the source words unchanged. Indexed sprite rendering uses color key `0xFF` in `CSpritePal`; that is an index transparency convention, not a transparent RGB565 palette color.

Sprite row payloads remain lossless raw words. The verifier reports row run semantics separately: a byte-exact serialization is not promoted to semantically verified RLE when the row does not match the known run grammar.

`CSpritePalBase::LoadFromFile` is a different sprite record layout from ordinary `CSprite`: a 32-bit byte size, 16-bit width and height, that many opaque row-data bytes, then one 16-bit row length per row. `CSpritePal` rows begin with a byte segment count followed by `(transparent_count, palette_index_count, palette indexes...)` byte runs. `CAlphaSpritePal` uses the same header with `(alpha, palette_index)` pairs for visible pixels, and treats either palette index `0xFF` or alpha zero as transparent when building rows. The active `EffectScreen.spk` and `Effect.aspk` loaders use these classes. The codecs preserve the row byte blocks and row-length table. `Effect.aspk` from the diagnostic sample has complete recognized RLE rows and round-trips exactly. `EffectScreen.spk` round-trips exactly, but sprites 2655–2659 contain some row tails after the runtime-declared segment stream; the client loader leaves those bytes unused, so the verifier preserves them and marks RLE semantics unresolved rather than discarding them or calling them valid pixels.

## Empty resources

The writers store a 16-bit record count even for an empty pack. Therefore a two-byte zero count is a structurally valid empty pack. A zero-byte file lacks that header and is not accepted as a valid pack. Since a loader cannot establish why a particular zero-byte file was installed, the verifier marks it `empty_resource_candidate`; it does not claim it is an intentional placeholder or silently count it as verified.

## RPK and loose files

The current cross-platform `VS_UI/RarFile.cpp` does not extract or reconstruct an RPK. `CRarFile::SetRAR` maps a path such as `Data/Ui/txt/Item.rpk` to the sibling directory `Data/Ui/txt/Item/`, and `Open(member)` reads a loose file from that directory. Tower confirmed with UnRAR 5.91 and password `darkeden` that both `Info/infodata.rpk` and `Ui/txt/item.rpk` test successfully; libarchive's encrypted-member Huffman errors were a backend compatibility issue. The `extract-rpk` command delegates extraction to an external UnRAR executable and writes to that same-stem sibling directory by default; existing files are preserved unless `--overwrite` is specified. `resource-catalog --client-root <installed-client>` then scans those loose members and records the existing same-stem runtime availability links. These are runtime mapping relationships, not a claim that loose files can be rebuilt into original RPK archive bytes. No custom RAR codec or RPK reconstruction path is warranted for the current workflow.

On Tower, set `DARKEDEN_RPK_PASSWORD=darkeden` in the process environment and run `python -m content_tools extract-rpk <path-to-rpk> --unrar <path-to-UnRAR.exe>` once for each archive. Then run `python -m content_tools resource-catalog --client-root <client-Data-directory>` to index the extracted loose files with the rest of the installed client resources.
