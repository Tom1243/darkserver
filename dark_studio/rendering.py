"""Lazy sprite access delegated to the shared visual resource codecs."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from content_tools.visual import (decode_animation_object_frame_pack,
                                  decode_sprite_record, rasterize_rgb565_sprite)


class IndexedSpriteSource:
    def __init__(self, pack_path: Path, index_path: Path):
        self.pack_path, self.index_path = Path(pack_path), Path(index_path)

    @lru_cache(maxsize=256)
    def get(self, sprite_id: int) -> dict[str, Any]:
        return decode_sprite_record(self.pack_path, self.index_path, int(sprite_id))


class AnimationFrameSource:
    """Read animation sets through the shared legacy .afpk codec."""

    def __init__(self, pack_path: Path):
        self.document = decode_animation_object_frame_pack(Path(pack_path).read_bytes())

    def first_frame(self, set_id: int) -> dict[str, Any] | None:
        sets = self.document["animation_sets"]
        if set_id < 0 or set_id >= len(sets) or not sets[set_id]["frames"]:
            return None
        return sets[set_id]["frames"][0]


def sprite_rgba(sprite: dict[str, Any]) -> bytes:
    return rasterize_rgb565_sprite(sprite, transparent_color=0)
