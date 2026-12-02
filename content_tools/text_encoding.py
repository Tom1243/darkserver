"""Text decoding helpers for legacy Dark Eden resources.

SQL and client files may contain CP949 strings, UTF-8 representations of
Latin-1-decoded CP949 bytes, or already translated UTF-8.  Keep the original
value in the catalog; this helper is for display and never rewrites source.
"""
from __future__ import annotations


def decode_legacy_text(value: str | bytes | bytearray | None,
                       encoding: str = "cp949") -> str:
    """Decode a legacy string for display, recovering common CP949 mojibake.

    The server seed SQL is UTF-8 text whose Korean payloads were historically
    decoded as Latin-1 before being written.  Catalogs built by older versions
    can have one additional UTF-8-as-Latin-1 layer.  Prefer valid UTF-8 first,
    then try CP949 directly and through up to two reversible Latin-1/UTF-8
    repairs.  Fall back to the least lossy candidate instead of dropping text.
    """
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        for candidate in ("utf-8-sig", encoding, "latin1"):
            try:
                return raw.decode(candidate)
            except (LookupError, UnicodeDecodeError):
                pass
        return raw.decode("latin1")

    original = str(value)
    candidates = [original]
    repaired = original
    for _ in range(2):
        try:
            repaired = repaired.encode("latin1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            break
        candidates.append(repaired)

    decoded = []
    for candidate in candidates:
        try:
            decoded.append(candidate.encode("latin1").decode(encoding))
        except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
            continue

    # Choose the result with the most Hangul code points. This preserves
    # meaningful Korean source when present while leaving ordinary English
    # and undecodable source unchanged.
    def score(text: str) -> tuple[int, int]:
        hangul = sum("\uac00" <= char <= "\ud7a3" for char in text)
        controls = sum(ord(char) < 32 and char not in "\t\r\n" for char in text)
        return hangul, -controls

    options = decoded + candidates
    return max(options, key=score) if options else original
