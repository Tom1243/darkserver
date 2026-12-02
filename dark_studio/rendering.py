"""Lazy sprite access delegated to the shared visual resource codecs."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from content_tools.visual import (decode_animation_object_frame_pack,
                                  decode_sprite_record, rasterize_rgb565_sprite,
                                  rasterize_shadow_sprite)


class IndexedSpriteSource:
    def __init__(self, pack_path: Path, index_path: Path):
        self.pack_path, self.index_path = Path(pack_path), Path(index_path)
        pack, index = self.pack_path.stat(), self.index_path.stat()
        self.pack_fingerprint = (str(self.pack_path.resolve()), pack.st_size, pack.st_mtime_ns)
        self.index_fingerprint = (str(self.index_path.resolve()), index.st_size, index.st_mtime_ns)

    def get(self, sprite_id: int) -> dict[str, Any]:
        # Cache by the resource fingerprint, not by this short-lived wrapper.
        # Map redraws create new providers; the old method cache therefore did
        # not help when navigating between maps.
        return _decode_cached(*self.pack_fingerprint, *self.index_fingerprint, int(sprite_id))


@lru_cache(maxsize=256)
def _decode_cached(pack_path: str, pack_size: int, pack_mtime_ns: int,
                   index_path: str, index_size: int, index_mtime_ns: int,
                   sprite_id: int) -> dict[str, Any]:
    return decode_sprite_record(Path(pack_path), Path(index_path), sprite_id)


class AnimationFrameSource:
    """Read animation sets through the shared legacy .afpk codec."""

    def __init__(self, pack_path: Path):
        path = Path(pack_path).resolve()
        stat = path.stat()
        self.document = _decode_animation_cached(str(path), stat.st_size, stat.st_mtime_ns)

    def first_frame(self, set_id: int) -> dict[str, Any] | None:
        sets = self.document["animation_sets"]
        if set_id < 0 or set_id >= len(sets) or not sets[set_id]["frames"]:
            return None
        return sets[set_id]["frames"][0]


@lru_cache(maxsize=2)
def _decode_animation_cached(path: str, size: int, mtime_ns: int) -> dict[str, Any]:
    return decode_animation_object_frame_pack(Path(path).read_bytes())


def sprite_rgba(sprite: dict[str, Any]) -> bytes:
    return rasterize_rgb565_sprite(sprite, transparent_color=0)


def provider_sprite_rgba(provider: IndexedSpriteSource, sprite: dict[str, Any]) -> bytes:
    """Rasterize according to the active pack's declared pixel format."""
    if provider.pack_path.suffix.casefold() == ".sspk":
        return rasterize_shadow_sprite(sprite)
    return sprite_rgba(sprite)
