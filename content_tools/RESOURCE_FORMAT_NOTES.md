# Client resource format findings

These notes describe what the checked-in client loaders and writers establish. A successful byte-exact round trip establishes serialization, not that a particular runtime path uses the resource.

## Animation packs and indexes

`Client/framelib/CFramePack.h` writes a little-endian `uint16` record count to both the pack and index, then serializes each record to the pack and writes one absolute 32-bit pack offset per record to the index. The `CFPK` record is nested action, direction, and frame counts; a creature frame is a `uint16` sprite id and signed 16-bit x/y offsets. The `EFPK` record is direction and frame counts; effect frames add one byte whose top bit is background and whose low seven bits are light. The codecs preserve that byte exactly.

`CFrameSet::LoadFromFile` also has an internal index format, but it is not the sidecar format produced by `CFramePack::SaveToFile`. The verifier compares a sidecar to record boundaries and reports malformed indexes or incorrect relationships separately from a decodable pack.

## PPK palettes and sprite rows

`MPalettePack::LoadFromFile` reads a 16-bit palette count. Each palette loader reads a byte color count followed by that many 16-bit words. The file stores RGB565 words. Depending on the client display mode, `MPalette555::LoadFromFile` projects those words to RGB555 in memory; the codec keeps the source words unchanged. Indexed sprite rendering uses color key `0xFF` in `CSpritePal`; that is an index transparency convention, not a transparent RGB565 palette color.

Sprite row payloads remain lossless raw words. The verifier reports row run semantics separately: a byte-exact serialization is not promoted to semantically verified RLE when the row does not match the known run grammar.

## Empty resources

The writers store a 16-bit record count even for an empty pack. Therefore a two-byte zero count is a structurally valid empty pack. A zero-byte file lacks that header and is not accepted as a valid pack. Since a loader cannot establish why a particular zero-byte file was installed, the verifier marks it `empty_resource_candidate`; it does not claim it is an intentional placeholder or silently count it as verified.

## RPK and loose files

The current cross-platform `VS_UI/RarFile.cpp` does not extract or reconstruct an RPK. `CRarFile::SetRAR` maps a path such as `Data/Ui/txt/Item.rpk` to the sibling directory `Data/Ui/txt/Item/`, and `Open(member)` reads a loose file from that directory. The catalog records existing same-stem loose members as inferred availability relationships. It does not claim that those files can be rebuilt into the original RPK. Archive bytes and a matching extracted directory are needed before an RPK codec or reconstruction path can be verified.
