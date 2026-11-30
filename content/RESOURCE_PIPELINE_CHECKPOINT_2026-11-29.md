# Resource Pipeline Development Checkpoint

**Checkpoint date:** 2026-11-29 (Tower verification received today)  
**Branch:** `selfbuilt`  
**Implementation baseline:** `8c5d9e6` — RPK extraction, palette sprite codecs, and safe loose-file handling are published.

## Tower verification

The final Tower run, as reported by Thomas:

- All eight RPK archives extracted successfully with UnRAR; 1,733 new loose resources were created.
- 632 of 653 packed visual resources reconstructed byte-for-byte.
- 575,570 sprites and 3,576,772 animation frames were processed.
- 31 visual file or relationship failures remain classified.
- `Effect.aspk` and `EffectScreen.spk` now pass byte-for-byte verification. One pack still has unresolved RLE row semantics.
- Four requested workers were selected. Available memory was detected as 98.499 GiB.
- Runtime was 256.2 seconds, compared with 821.2 seconds on the previous run that selected one worker.
- The combined client-source and installed-resource catalog validated with 71,476 entities, 46,450 verified dependencies, 1,174 unresolved references, 246 client declarations, and 3,777 installed client assets.

These measurements are transcribed from the Tower result supplied with this checkpoint request. The two new raw JSON reports were not present in the local checkout at checkpoint time. The older local visual report and catalog are earlier snapshots and must not be substituted for those final reports.

## Published implementation

- Linux worker detection prefers `/proc/meminfo` `MemAvailable`, limits it by applicable cgroup headroom, then retains portable fallbacks. The configured memory budget and estimate per worker remain active.
- The active palette sprite layouts are supported using the client loader structure: byte-sized pixel payloads with row-length tables; alpha palette rows retain `(alpha, palette index)` pairs. Both formats round-trip without relaxing bounds checks.
- The `EffectScreen.spk` sample contains row tails after the runtime-declared segment stream in sprites 2655–2659. Those bytes are retained exactly and the pack's RLE semantics remain unresolved rather than being discarded or treated as valid pixels.
- `extract-rpk` invokes an external UnRAR executable, defaults to the same-stem loose directory used by `CRarFile`, and preserves existing extracted files unless `--overwrite` is supplied. The existing resource catalog scans those loose files. RPK reconstruction is not implemented because the runtime loads loose resources.
- `content_tools/RESOURCE_FORMAT_NOTES.md` records the verified sprite, palette, animation, and RPK loader behavior. The verifier retains progress, full failure reporting, elapsed time, worker caps, and memory-aware multiprocessing.

## Remaining limitations and questions

1. Preserve the final Tower visual JSON report and catalog JSON report with the run artifacts. The 31 failure paths and messages were not available in this checkout, so this checkpoint does not invent a per-file breakdown.
2. Identify which exact pack the final report marks as RLE-unresolved and confirm it is the same `EffectScreen.spk` row-tail case seen in the supplied sample. Keep byte-exact reconstruction separate from semantic RLE validation.
3. Review all 1,174 unresolved catalog references against source evidence. Distinguish missing installed assets, dynamic references, stale declarations, and genuine broken relationships.
4. RPK-to-loose-directory relationships are runtime-backed mappings, while archive member membership is not reconstructed or attested by the catalog. No archive writer is currently needed.
5. The committed `content/catalogs/resource-catalog.json.gz` is an earlier catalog snapshot, not the final Tower-generated combined catalog. Replace it only after the current Tower report/catalog bytes are available and reviewed.

## Next milestone — not started

Begin SQL game-definition authoring, then validate one custom definition end-to-end through source editing, schema/reference checks, build or packaging, deployment to the selfbuilt test environment, and in-game behavior. Do not start broader client modernization or editor/runtime work as part of this checkpoint.

## Checkpoint verification

The implementation was published in the commits leading to `8c5d9e6`. The final pre-checkpoint source suite passed 36 tests; actual `Effect.aspk` and `EffectScreen.spk` samples both passed byte-exact decode/reconstruction and export/compile round trips. The Tower run confirms the memory-aware worker selection and the final installed-resource verification results.
