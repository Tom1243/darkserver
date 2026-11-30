"""Bridge password-protected RPK archives to the client's existing loose-file workflow.

RPK is treated as an external RAR archive here. We do not claim to rebuild it;
the client runtime reads same-stem loose directories through CRarFile.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any


class RpkExtractionError(ValueError):
    """An RPK archive could not be safely extracted with the configured tool."""


def extract_rpk(archive: Path, unrar: str, password: str, output_dir: Path | None = None,
                *, overwrite: bool = False) -> dict[str, Any]:
    archive = Path(archive)
    if archive.suffix.casefold() != ".rpk":
        raise RpkExtractionError(f"expected an .rpk archive, got {archive.name}")
    if not archive.is_file():
        raise RpkExtractionError(f"RPK archive does not exist: {archive}")
    if not unrar:
        raise RpkExtractionError("an UnRAR executable must be specified")

    # CRarFile::SetRAR removes the .rpk suffix and opens members from that
    # sibling directory. Use the same location by default.
    target = Path(output_dir) if output_dir is not None else archive.with_suffix("")
    target.mkdir(parents=True, exist_ok=True)
    before = {path.relative_to(target) for path in target.rglob("*") if path.is_file()}
    output_arg = str(target.resolve())
    if not output_arg.endswith(("/", "\\")):
        output_arg += os.sep
    command = [unrar, "x", "-y", "-o+" if overwrite else "-o-", f"-p{password}" if password else "-p-",
               str(archive.resolve()), output_arg]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise RpkExtractionError(f"cannot start UnRAR executable {unrar!r}: {exc}") from exc
    if result.returncode:
        # Do not include the command line: its password switch contains the key.
        detail = (result.stderr or result.stdout).strip()
        if not detail:
            detail = f"UnRAR exited with status {result.returncode}"
        raise RpkExtractionError(f"could not extract {archive.name}: {detail}")

    extracted = sorted(path for path in target.rglob("*") if path.is_file())
    added = [path for path in extracted if path.relative_to(target) not in before]
    return {"archive": archive, "output_dir": target, "files": len(extracted),
            "bytes": sum(path.stat().st_size for path in extracted),
            "new_files": len(added), "new_bytes": sum(path.stat().st_size for path in added)}
