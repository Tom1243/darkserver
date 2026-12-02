"""Command line entry point for the Dark Eden content compiler."""

from __future__ import annotations

import argparse
import json
import os
import time
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__
from .maps import (MapFormatError, compile_map_sources, export_map_source,
                   verify_client_map_roundtrips, verify_client_server_collision_pair)
from .visual import (VisualFormatError, decode_visual_bytes, encode_visual_document,
                     verify_visual_tree)
from .catalog import make_catalog
from .rpk import RpkExtractionError, extract_rpk
from .client_zone import (ClientZoneFormatError, compile_client_zone_source,
                          export_client_zone_source)
from .resources import load_resource_catalog, validate_resource_catalog, write_resource_catalog
from .catalog_compare import compare_catalogs, format_comparison, load_catalog as load_compare_catalog
from .treasure import ContentError, compile_directory, decode_binary, load_catalog, load_json, source_digest
from .client_dependencies import (ContentError as ClientDependencyError,
                                  validate_creature_facing_direction)
from .sql_content import (DEFAULT_SCHEMA as DEFAULT_SQL_SCHEMA, DEFAULT_SOURCE as DEFAULT_SQL_SOURCE,
                          DEFAULT_SEED as DEFAULT_SQL_SEED, SqlContentError, compile_sources,
                          export_seed, validate_sources, verify_database_seed,
                          verify_seed_roundtrip)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "content" / "src" / "treasure"
DEFAULT_REFERENCE = ROOT / "content" / "reference" / "treasure"
DEFAULT_CATALOG = ROOT / "content" / "catalogs" / "treasure-reference-ids.json"
DEFAULT_SCHEMA = ROOT / "content" / "schema" / "treasure.schema.json"
DEFAULT_RESOURCE_CATALOG = ROOT / "content" / "catalogs" / "resource-catalog.json.gz"


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ensure_safe_output(source_dir: Path, output_dir: Path) -> None:
    resolved_output = output_dir.resolve()
    protected_dirs = [ROOT / "data", ROOT / "content" / "src", ROOT / "content" / "reference"]
    for protected in protected_dirs:
        resolved_protected = protected.resolve()
        if resolved_output == resolved_protected or resolved_protected in resolved_output.parents:
            raise ContentError(f"output {output_dir} is inside protected source/reference resources; use a build staging directory")
    resolved_source = source_dir.resolve()
    if resolved_source == resolved_output or resolved_source in resolved_output.parents:
        raise ContentError(f"output {output_dir} cannot be inside the JSON source directory")


def export(args: argparse.Namespace) -> int:
    input_dir = Path(args.input)
    source_dir = Path(args.output)
    reference_dir = Path(args.reference_output)
    catalog_path = Path(args.catalog_output)
    binaries = sorted(input_dir.glob("*.bin"))
    if not binaries:
        raise ContentError(f"no .bin treasure files found in {input_dir}")
    try:
        catalog = make_catalog(Path(args.sql))
    except (OSError, ValueError) as exc:
        raise ContentError(f"cannot build item reference catalog from {args.sql}: {exc}") from exc
    # Keep copies as immutable regression fixtures; JSON remains the editable source.
    reference_dir.mkdir(parents=True, exist_ok=True)
    source_dir.mkdir(parents=True, exist_ok=True)
    for path in binaries:
        document = decode_binary(path.read_bytes(), path.name)
        for treasure in document["treasures"]:
            for group in treasure["item_classes"]:
                group["label"] = catalog["item_classes"][str(group["id"])]
                for item in group["items"]:
                    label = catalog["item_labels_by_class"].get(str(group["id"]), {}).get(str(item["type_id"]))
                    if label:
                        item["label"] = label
                    for option in item["options"]:
                        label = catalog["option_labels"].get(str(option["id"]))
                        if label:
                            option["label"] = label
        # Verify the original files against the SQL-derived identifiers before
        # treating either the text source or the catalog as authoritative.
        from .treasure import validate_document
        validate_document(document, path.name, catalog)
        write_json(source_dir / f"{path.stem}.json", document)
        shutil.copy2(path, reference_dir / path.name)
    write_json(catalog_path, catalog)
    print(f"Exported {len(binaries)} BIN files, JSON sources, and reference fixtures.")
    print(f"JSON: {source_dir}\nFixtures: {reference_dir}\nCatalog: {catalog_path}")
    return 0


def catalog_from_sql(args: argparse.Namespace) -> int:
    try:
        catalog = make_catalog(Path(args.sql))
    except (OSError, ValueError) as exc:
        raise ContentError(f"cannot build item reference catalog from {args.sql}: {exc}") from exc
    output = Path(args.output)
    write_json(output, catalog)
    print(f"Wrote item/option reference catalog from {args.sql} to {output}")
    return 0


def compile_cmd(args: argparse.Namespace) -> int:
    source_dir = Path(args.source)
    output_dir = Path(args.output)
    ensure_safe_output(source_dir, output_dir)
    catalog_path = Path(args.catalog)
    catalog = load_catalog(catalog_path)
    names = compile_directory(source_dir, output_dir, catalog)
    digest = source_digest(source_dir, Path(args.schema), catalog_path)
    provenance = (
        f"toolkit_version={__version__}\n"
        f"schema_version=1\n"
        f"source_count={len(names)}\n"
        f"source_sha256={digest}\n"
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "content-build-info.txt").write_text(provenance, encoding="utf-8")
    print(f"Compiled {len(names)} treasure JSON files to {output_dir}")
    print(f"Source SHA-256: {digest}")
    return 0


def verify(args: argparse.Namespace) -> int:
    source_dir = Path(args.source)
    reference_dir = Path(args.reference)
    catalog = load_catalog(Path(args.catalog))
    sources = sorted(source_dir.glob("*.json"))
    references = sorted(reference_dir.glob("*.bin"))
    if len(sources) != len(references):
        raise ContentError(f"source/reference file count differs: {len(sources)} JSON vs {len(references)} BIN")
    with tempfile.TemporaryDirectory(prefix="darkeden-treasure-verify-") as temp:
        out = Path(temp)
        compile_directory(source_dir, out, catalog)
        compiled = sorted(p.name for p in out.glob("*.bin"))
        fixture_names = sorted(p.name for p in references)
        if compiled != fixture_names:
            missing = sorted(set(fixture_names) - set(compiled))
            extra = sorted(set(compiled) - set(fixture_names))
            raise ContentError(f"compiled filenames differ; missing={missing}, extra={extra}")
        mismatches = []
        for name in compiled:
            actual, expected = (out / name).read_bytes(), (reference_dir / name).read_bytes()
            if actual != expected:
                mismatches.append(name)
        if mismatches:
            raise ContentError(f"byte mismatch in {len(mismatches)} file(s): {', '.join(mismatches[:20])}")
    print(f"PASS: all {len(sources)} JSON sources compile byte-for-byte to their original BIN fixtures.")
    return 0


def resource_catalog(args: argparse.Namespace) -> int:
    output = Path(args.output)
    client_roots = [Path(path) for path in args.client_root] if args.client_root else None
    catalog = write_resource_catalog(ROOT, output, client_roots,
                                     Path(args.sql_source) if args.sql_source else None,
                                     inspect_client_visuals=not args.defer_client_visual_decode,
                                     inventory_checkpoint=Path(args.inventory_checkpoint)
                                     if args.inventory_checkpoint else None,
                                     inventory_batch_size=args.inventory_batch_size,
                                     localization_root=Path(args.localization_root)
                                     if args.localization_root else None)
    validate_resource_catalog(catalog)
    summary = catalog["summary"]
    print(f"Wrote unified resource catalog to {output}")
    print(f"Entities: {summary['entities']}; verified dependencies: {summary['verified_dependencies']}; "
          f"unresolved references: {summary['unresolved_references']}")
    if client_roots:
        print(f"Client declarations: {summary['client']['declared_resources']}; "
              f"client assets present: {summary['client']['assets']} "
              f"({summary['client']['installed_assets']} installed)")
    if catalog["generated_from"].get("client_inventory"):
        inventory = catalog["generated_from"]["client_inventory"]
        print(f"Client inventory checkpoint: {inventory['entities']} files in {inventory['batches']} batches "
              f"(batch size {inventory['batch_size']}; sha256 {inventory['manifest_sha256']})")
    return 0


def verify_resource_catalog_cmd(args: argparse.Namespace) -> int:
    try:
        catalog = load_resource_catalog(Path(args.catalog))
        validate_resource_catalog(catalog)
    except (OSError, json.JSONDecodeError) as exc:
        raise ContentError(f"cannot read resource catalog {args.catalog}: {exc}") from exc
    summary = catalog["summary"]
    print(f"PASS: catalog structure and {summary['verified_dependencies']} verified dependencies are valid.")
    return 0


def compare_resource_catalogs_cmd(args: argparse.Namespace) -> int:
    try:
        before = load_compare_catalog(Path(args.before))
        after = load_compare_catalog(Path(args.after))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContentError(f"cannot read catalogs: {exc}") from exc
    print(format_comparison(compare_catalogs(before, after)))
    return 0


def extract_rpk_cmd(args: argparse.Namespace) -> int:
    password = os.environ.get(args.password_env, "") if args.password_env else ""
    try:
        result = extract_rpk(Path(args.archive), args.unrar, password,
                             Path(args.output_dir) if args.output_dir else None)
    except (OSError, RpkExtractionError) as exc:
        raise ContentError(f"RPK extraction failed: {exc}") from exc
    print(f"Loose files available: {result['files']:,} ({result['bytes']:,} bytes); "
          f"new this run: {result['new_files']:,} ({result['new_bytes']:,} bytes)")
    print(f"Source: {result['archive']}\nDirectory: {result['output_dir']}")
    print("The extracted same-stem directory can now be scanned by resource-catalog.")
    return 0


def verify_client_maps_cmd(args: argparse.Namespace) -> int:
    try:
        count, total_bytes = verify_client_map_roundtrips(Path(args.client_root))
    except (OSError, MapFormatError) as exc:
        raise ContentError(f"client MAP round-trip verification failed: {exc}") from exc
    print(f"PASS: {count} installed client MAP files round-trip byte-for-byte ({total_bytes:,} bytes).")
    return 0


def map_export_cmd(args: argparse.Namespace) -> int:
    source, output = Path(args.input), Path(args.output)
    try:
        export_map_source(source, output)
    except (OSError, MapFormatError) as exc:
        raise ContentError(f"cannot export map source {source}: {exc}") from exc
    print(f"Exported {source} to {output}")
    return 0


def map_compile_cmd(args: argparse.Namespace) -> int:
    source_dir, output_dir = Path(args.source), Path(args.output)
    try:
        ensure_safe_output(source_dir, output_dir)
        names = compile_map_sources(source_dir, output_dir)
    except (OSError, MapFormatError, ContentError) as exc:
        raise ContentError(f"cannot compile map sources in {source_dir}: {exc}") from exc
    print(f"Compiled {len(names)} map resources into {output_dir}")
    for name in names:
        print(f"  {name}")
    return 0


def client_zone_export_cmd(args: argparse.Namespace) -> int:
    source, output = Path(args.input), Path(args.output)
    try:
        export_client_zone_source(source, output)
    except (OSError, ClientZoneFormatError) as exc:
        raise ContentError(f"cannot export client Zone.inf {source}: {exc}") from exc
    print(f"Exported {source} to {output}")
    return 0


def client_zone_compile_cmd(args: argparse.Namespace) -> int:
    source, output = Path(args.input), Path(args.output)
    try:
        ensure_safe_output(source, output.parent)
        compile_client_zone_source(source, output)
    except (OSError, json.JSONDecodeError, ClientZoneFormatError, ContentError) as exc:
        raise ContentError(f"cannot compile client Zone.inf source {source}: {exc}") from exc
    print(f"Compiled {source} to {output}")
    return 0


def map_verify_pair_cmd(args: argparse.Namespace) -> int:
    client_map, server_smp = Path(args.client_map), Path(args.server_smp)
    try:
        result = verify_client_server_collision_pair(client_map.read_bytes(), server_smp.read_bytes())
    except (OSError, MapFormatError) as exc:
        raise ContentError(f"client/server map pair verification failed: {exc}") from exc
    print(f"PASS: zone {result['zone_id']} {result['width']}x{result['height']}; "
          f"all {result['matching_cells']:,} client/server collision cells match.")
    return 0


def sql_export_seed_cmd(args: argparse.Namespace) -> int:
    try:
        tables, rows = export_seed(Path(args.sql), Path(args.schema), Path(args.output),
                                   Path(args.userinfo_sql) if args.userinfo_sql else None, args.overwrite)
    except (OSError, SqlContentError) as exc:
        raise ContentError(f"SQL seed export failed: {exc}") from exc
    print(f"Exported {rows:,} rows across {tables} authored or preserved definition tables.")
    print(f"Schema inventory: {args.schema}\nEditable sources: {args.output}")
    return 0


def sql_validate_cmd(args: argparse.Namespace) -> int:
    try:
        tables, rows = validate_sources(Path(args.source), Path(args.schema), Path(args.seed),
                                        allow_deletions=args.allow_deletions)
    except (OSError, json.JSONDecodeError, SqlContentError) as exc:
        raise ContentError(f"SQL source validation failed: {exc}") from exc
    print(f"PASS: {tables} table sources validated; {rows:,} DML row operations qualify for deployment.")
    return 0


def sql_compile_cmd(args: argparse.Namespace) -> int:
    try:
        tables, rows = compile_sources(Path(args.source), Path(args.schema), Path(args.output),
                                       Path(args.seed), allow_deletions=args.allow_deletions)
    except (OSError, json.JSONDecodeError, SqlContentError) as exc:
        raise ContentError(f"SQL content compilation failed: {exc}") from exc
    print(f"Compiled changes from {tables} tables / {rows:,} DML row operations to reviewable SQL: {args.output}")
    print("Generated output contains allowlisted static-definition DML only; it does not connect to MySQL.")
    return 0


def sql_verify_cmd(args: argparse.Namespace) -> int:
    try:
        database_tables, inserted_tables, database_rows = verify_database_seed(Path(args.sql))
        tables, rows = verify_seed_roundtrip(Path(args.sql), Path(args.source), Path(args.schema))
    except (OSError, json.JSONDecodeError, SqlContentError) as exc:
        raise ContentError(f"SQL seed verification failed: {exc}") from exc
    print(f"PASS: full seed: {database_tables} tables, {database_rows:,} rows across {inserted_tables} populated tables.")
    print(f"PASS: authored sources: {tables} tables; {rows:,} seed and compiled SQL records match semantically.")
    return 0


def visual_export_cmd(args: argparse.Namespace) -> int:
    source = Path(args.input)
    output = Path(args.output)
    try:
        document = decode_visual_bytes(source.read_bytes(), source.suffix)
    except (OSError, VisualFormatError) as exc:
        raise ContentError(f"cannot decode visual resource {source}: {exc}") from exc
    if document.get("format") in {"darkeden-palspk", "darkeden-palasp"}:
        for sprite in document["sprites"]:
            sprite["pixels_hex"] = bytes(sprite.pop("pixels")).hex()
    tail = document.pop("trailing_bytes", b"")
    document["trailing_bytes_hex"] = bytes(tail).hex()
    write_json(output, document)
    print(f"Exported lossless visual model for {source} to {output}")
    print("Raw row words, slot IDs, frame offsets and flags are retained; PNG previews are not a rebuild source.")
    return 0


def visual_compile_cmd(args: argparse.Namespace) -> int:
    source, output = Path(args.input), Path(args.output)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
        trailing_hex = document.pop("trailing_bytes_hex", "")
        document["trailing_bytes"] = bytes.fromhex(trailing_hex)
        if document.get("format") in {"darkeden-palspk", "darkeden-palasp"}:
            for sprite in document["sprites"]:
                sprite["pixels"] = bytes.fromhex(sprite.pop("pixels_hex"))
        compiled = encode_visual_document(document)
    except (OSError, json.JSONDecodeError, ValueError, VisualFormatError) as exc:
        raise ContentError(f"cannot compile visual model {source}: {exc}") from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(compiled)
    print(f"Compiled {source} to {output} ({len(compiled):,} bytes)")
    return 0


def verify_visual_resources_cmd(args: argparse.Namespace) -> int:
    try:
        last_progress = 0.0
        def report_progress(done: int, total: int, elapsed: float) -> None:
            nonlocal last_progress
            now = time.monotonic()
            if done == total or now - last_progress >= args.progress_interval:
                print(f"Progress: {done:,}/{total:,} files ({done / total:.1%}), elapsed {elapsed:.1f}s",
                      file=sys.stderr, flush=True)
                last_progress = now
        result = verify_visual_tree(Path(args.client_root), workers=args.workers,
                                    memory_budget_gib=args.memory_budget_gib,
                                    memory_per_worker_gib=args.memory_per_worker_gib,
                                    progress=report_progress)
    except (OSError, VisualFormatError) as exc:
        raise ContentError(f"visual resource verification failed: {exc}") from exc
    print(f"Verified {result['verified']}/{result['files']} packed visual files byte-for-byte "
          f"({result['bytes']:,} bytes), {result['sprites']:,} sprites, {result['frames']:,} animation frames.")
    print(f"Formats: {result['by_format']}")
    print(f"Workers: {result['workers']} selected from {result['requested_workers']} requested "
          f"(limiting factor: {result['worker_caps']['limiting_factor']}; "
          f"CPU reported {result['cpu_count']}, affinity {result['cpu_affinity_count']}; "
          f"available memory {result['available_memory_gib']} GiB; "
          f"budget {result['memory_budget_gib']:g} GiB at {result['memory_per_worker_gib']:g} GiB/worker); "
          f"elapsed {result['elapsed_seconds']:.1f}s")
    if result["unresolved_rle_records"]:
        print(f"Unresolved RLE row semantics retained in {result['unresolved_rle_records']} pack(s).")
    if result["unparsed_packed_files"]:
        print(f"Cataloged but not decoded packed files ({len(result['unparsed_packed_files'])}): "
              f"{', '.join(result['unparsed_packed_files'][:12])}")
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps({**result, "data_root": str(result["data_root"])},
                                          ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Complete JSON report: {report_path}")
    if result["failures"]:
        for failure in result["failures"]:
            print(f"FAIL [{failure['classification']}]: {failure['path']}: {failure['message']}", file=sys.stderr)
        raise ContentError(f"{len(result['failures'])} packed visual file(s) or index pair(s) failed verification")
    return 0


def client_npc_facing_check_cmd(args: argparse.Namespace) -> int:
    try:
        result = validate_creature_facing_direction(
            Path(args.creature_info).read_bytes(),
            Path(args.creature_sprites).read_bytes(),
            Path(args.frame_pack).read_bytes(),
            args.creature_id, args.direction, args.action)
    except (OSError, ClientDependencyError) as exc:
        raise ContentError(f"NPC facing-direction validation failed: {exc}") from exc
    frame_summary = ", ".join(
        f"frame {item['frame_id']} ({item['frame_count']} frames)"
        for item in result["direction_frames"])
    print(f"NPC {args.creature_id} can render action {args.action}, direction "
          f"{args.direction}: {frame_summary}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python3 -m content_tools", description="Dark Eden build-time content tools")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("export", help="export original BIN fixtures to JSON and retain reference copies")
    p.add_argument("--input", default=str(ROOT / "data"))
    p.add_argument("--output", default=str(DEFAULT_SOURCE))
    p.add_argument("--reference-output", default=str(DEFAULT_REFERENCE))
    p.add_argument("--catalog-output", default=str(DEFAULT_CATALOG))
    p.add_argument("--sql", default=str(ROOT / "initdb" / "DARKEDEN.sql"), help="database seed used for item/option ID validation and labels")
    p.set_defaults(run=export)
    p = sub.add_parser("catalog-from-sql", help="build reference ID catalog and labels from a DARKEDEN SQL dump")
    p.add_argument("--sql", default=str(ROOT / "initdb" / "DARKEDEN.sql"))
    p.add_argument("--output", default=str(DEFAULT_CATALOG))
    p.set_defaults(run=catalog_from_sql)
    p = sub.add_parser("compile", help="compile JSON sources into legacy BIN resources")
    p.add_argument("--source", default=str(DEFAULT_SOURCE))
    p.add_argument("--output", default=str(ROOT / "build" / "content" / "data"))
    p.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    p.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    p.set_defaults(run=compile_cmd)
    p = sub.add_parser("verify", help="check all source files against immutable original BIN fixtures")
    p.add_argument("--source", default=str(DEFAULT_SOURCE))
    p.add_argument("--reference", default=str(DEFAULT_REFERENCE))
    p.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    p.set_defaults(run=verify)
    p = sub.add_parser("resource-catalog", help="generate the unified server/client development resource catalog")
    p.add_argument("--output", default=str(DEFAULT_RESOURCE_CATALOG))
    p.add_argument("--client-root", action="append", help="client source checkout or installed client root; repeat to scan both")
    p.add_argument("--sql-source", help="overlay validated SQL JSON definition sources onto seed rows for relationship review")
    p.add_argument("--defer-client-visual-decode", action="store_true",
                   help="index client visual assets and dependencies without fully decoding every sprite pack; interactive consumers validate referenced records on demand")
    p.add_argument("--inventory-checkpoint", help="write a root-relative JSONL client inventory in flushed batches before catalog relationship reconciliation")
    p.add_argument("--inventory-batch-size", type=int, default=128,
                   help="number of file records per durable inventory checkpoint batch (default: 128)")
    p.add_argument("--localization-root", help="root containing structured English translation resources; defaults to server-root/localization")
    p.set_defaults(run=resource_catalog)
    p = sub.add_parser("verify-resource-catalog", help="validate catalog entity and dependency references")
    p.add_argument("--catalog", default=str(DEFAULT_RESOURCE_CATALOG))
    p.set_defaults(run=verify_resource_catalog_cmd)
    p = sub.add_parser("compare-resource-catalogs", help="compare dependency edges, metadata, provenance, and unresolved references")
    p.add_argument("--before", required=True, help="baseline .json or .json.gz catalog")
    p.add_argument("--after", required=True, help="updated .json or .json.gz catalog")
    p.set_defaults(run=compare_resource_catalogs_cmd)
    p = sub.add_parser("extract-rpk", help="extract an RPK with an external compatible UnRAR into its loose-resource directory")
    p.add_argument("archive", help=".rpk archive to extract")
    p.add_argument("--unrar", required=True, help="path to a RAR-compatible UnRAR executable")
    p.add_argument("--password-env", default="DARKEDEN_RPK_PASSWORD",
                   help="environment variable containing the password (default: DARKEDEN_RPK_PASSWORD)")
    p.add_argument("--output-dir", help="output directory (default: archive path with .rpk suffix removed)")
    p.add_argument("--overwrite", action="store_true", help="replace same-named files already in the loose directory")
    p.set_defaults(run=extract_rpk_cmd)
    p = sub.add_parser("verify-client-maps", help="verify installed client MAP files round-trip byte-for-byte")
    p.add_argument("--client-root", required=True, help="installed client root or its Data directory")
    p.set_defaults(run=verify_client_maps_cmd)
    p = sub.add_parser("map-export", help="export one SMP/SSI/MAP resource to readable JSON source")
    p.add_argument("input", help="server .smp/.ssi or installed client .map file")
    p.add_argument("output", help="JSON source output path")
    p.set_defaults(run=map_export_cmd)
    p = sub.add_parser("map-compile", help="compile map JSON sources into an isolated staging directory")
    p.add_argument("--source", required=True, help="map JSON source directory")
    p.add_argument("--output", required=True, help="generated map staging directory")
    p.set_defaults(run=map_compile_cmd)
    p = sub.add_parser("client-zone-export", help="export installed client Data/Info/Zone.inf to readable JSON")
    p.add_argument("input", help="installed binary Zone.inf")
    p.add_argument("output", help="JSON source output path")
    p.set_defaults(run=client_zone_export_cmd)
    p = sub.add_parser("client-zone-compile", help="compile client Zone.inf JSON to a staging binary")
    p.add_argument("input", help="JSON exported by client-zone-export")
    p.add_argument("output", help="generated Zone.inf path")
    p.set_defaults(run=client_zone_compile_cmd)
    p = sub.add_parser("map-verify-pair", help="strictly verify a client MAP and server SMP collision pair")
    p.add_argument("client_map", help="installed or generated client .map file")
    p.add_argument("server_smp", help="server .smp file for the same zone")
    p.set_defaults(run=map_verify_pair_cmd)
    p = sub.add_parser("sql-export-seed", help="inventory the full seed schema and export supported static definitions to JSON")
    p.add_argument("--sql", default=str(DEFAULT_SQL_SEED))
    p.add_argument("--userinfo-sql", default=str(ROOT / "initdb" / "USERINFO.sql"),
                   help="USERINFO schema seed to inventory as protected persistent data")
    p.add_argument("--schema", default=str(DEFAULT_SQL_SCHEMA))
    p.add_argument("--output", default=str(DEFAULT_SQL_SOURCE))
    p.add_argument("--overwrite", action="store_true", help="replace existing table JSON sources with seed copies")
    p.set_defaults(run=sql_export_seed_cmd)
    p = sub.add_parser("sql-validate", help="validate SQL definition source and safe-upsert eligibility without connecting to MySQL")
    p.add_argument("--source", default=str(DEFAULT_SQL_SOURCE))
    p.add_argument("--schema", default=str(DEFAULT_SQL_SCHEMA))
    p.add_argument("--seed", default=str(DEFAULT_SQL_SEED), help="immutable baseline SQL seed for change detection")
    p.add_argument("--allow-deletions", action="store_true",
                   help="validate exact-key deletion directives after review")
    p.set_defaults(run=sql_validate_cmd)
    p = sub.add_parser("sql-compile", help="compile definition JSON to reviewable incremental-upsert SQL (no database connection)")
    p.add_argument("--source", default=str(DEFAULT_SQL_SOURCE))
    p.add_argument("--schema", default=str(DEFAULT_SQL_SCHEMA))
    p.add_argument("--seed", default=str(DEFAULT_SQL_SEED), help="immutable baseline SQL seed for incremental comparison")
    p.add_argument("--output", default=str(ROOT / "build" / "content" / "sql" / "definitions.sql"))
    p.add_argument("--allow-deletions", action="store_true",
                   help="include exact-identity deletes for source rows removed from the baseline (review carefully)")
    p.set_defaults(run=sql_compile_cmd)
    p = sub.add_parser("sql-verify-seed", help="verify editable rows against original SQL fixtures and compiled SQL semantics")
    p.add_argument("--sql", default=str(DEFAULT_SQL_SEED))
    p.add_argument("--source", default=str(DEFAULT_SQL_SOURCE))
    p.add_argument("--schema", default=str(DEFAULT_SQL_SCHEMA))
    p.set_defaults(run=sql_verify_cmd)
    p = sub.add_parser("visual-export", help="export a packed visual resource to a lossless editable JSON model")
    p.add_argument("input", help=".spk/.ispk/.aspk/.sspk/.cfpk/.efpk/.ppk resource or supported offset index")
    p.add_argument("output", help="JSON model output path")
    p.set_defaults(run=visual_export_cmd)
    p = sub.add_parser("visual-compile", help="compile a lossless visual JSON model back to its binary format")
    p.add_argument("input", help="JSON model produced by visual-export")
    p.add_argument("output", help="binary resource output path")
    p.set_defaults(run=visual_compile_cmd)
    p = sub.add_parser("verify-visual-resources", help="round-trip supported packed visual resources in an installed client")
    p.add_argument("--client-root", required=True, help="installed client root or its Data directory")
    p.add_argument("--workers", type=int, default=1, help="requested worker processes (default: 1; capped by memory budget and file count)")
    p.add_argument("--memory-budget-gib", type=float, default=16, help="memory budget used to cap workers (default: 16 GiB)")
    p.add_argument("--memory-per-worker-gib", type=float, default=6,
                   help="estimated peak memory per decoding worker (default: 6 GiB)")
    p.add_argument("--progress-interval", type=float, default=5, help="minimum seconds between progress updates")
    p.add_argument("--report", help="write the complete verification report as JSON")
    p.set_defaults(run=verify_visual_resources_cmd)
    p = sub.add_parser("client-npc-facing-check",
                       help="verify a creature/NPC has frame-pack data for its action and facing direction")
    p.add_argument("--creature-info", required=True, help="generated or installed Creature.inf")
    p.add_argument("--creature-sprites", required=True, help="installed CreatureSprite.inf")
    p.add_argument("--frame-pack", required=True, help="active Creature.cfpk")
    p.add_argument("--creature-id", type=int, required=True, help="NPCID/Creature.inf row")
    p.add_argument("--direction", type=int, required=True, help="wire direction, 0 through 7")
    p.add_argument("--action", type=int, default=0, help="frame-pack action (0 is ACTION_STAND)")
    p.set_defaults(run=client_npc_facing_check_cmd)
    args = parser.parse_args()
    try:
        return args.run(args)
    except ContentError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
