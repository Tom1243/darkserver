"""Readers for the repository's structured English translation checkpoint."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any


def load_english_translation_records(root: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """Load supported identity-keyed records from a folder or translation ZIP.

    The checkpoint has explicit numeric NPCID and ScriptID keys. Item and skill
    text files are intentionally not joined here: filename/name similarity is
    not sufficient evidence of native resource identity.
    """
    root = Path(root)
    names = {"npc": "English/NPC.json",
             "dialogue": "English/NPC dialogue in progress.json",
             "choices": "English/NPC choices.json"}
    result: dict[str, list[dict[str, Any]]] = {}
    provenance: dict[str, str] = {}
    if root.is_file() and zipfile.is_zipfile(root):
        with zipfile.ZipFile(root) as archive:
            available = set(archive.namelist())
            for key, member in names.items():
                if member not in available:
                    continue
                parsed = json.loads(archive.read(member).decode("utf-8"))
                result[key] = parsed.get("records", []) if isinstance(parsed, dict) else parsed
                provenance[key] = member
    elif root.is_dir():
        for key, relative in names.items():
            candidate = root / relative
            if candidate.is_file():
                parsed = json.loads(candidate.read_text(encoding="utf-8"))
                result[key] = parsed.get("records", []) if isinstance(parsed, dict) else parsed
                provenance[key] = candidate.relative_to(root).as_posix()
    return result, provenance
