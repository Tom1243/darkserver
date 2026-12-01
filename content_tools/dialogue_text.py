"""Encode dynamic NPC dialogue for the legacy 137-byte line grid."""
from __future__ import annotations

LEGACY_DIALOGUE_ROW_BYTES = 137
LEGACY_TEXT_ENCODING = "cp949"


def _legacy_bytes(text: str) -> bytes:
    """Return the bytes stored in the legacy latin1 Script columns.

    Existing Korean Script seed strings are represented in JSON as Latin-1
    code points whose values are the original CP949 bytes. New Unicode Korean
    text is encoded to CP949. ASCII is identical in both forms.
    """
    if all(ord(char) <= 0xFF for char in text):
        return text.encode("latin-1")
    return text.encode(LEGACY_TEXT_ENCODING)


def _wrap_paragraph(paragraph: str, width: int) -> list[str]:
    words = paragraph.split()
    if not words:
        return [""]

    rows: list[str] = []
    row_words: list[str] = []
    row_bytes = 0
    for word in words:
        word_bytes = len(_legacy_bytes(word))
        if word_bytes > width:
            raise ValueError(
                f"dialogue word is {word_bytes} legacy bytes, exceeding the {width}-byte row")
        if row_words and row_bytes + 1 + word_bytes > width:
            rows.append(" ".join(row_words))
            row_words = []
            row_bytes = 0
        if row_words:
            row_bytes += 1
        row_words.append(word)
        row_bytes += word_bytes
    rows.append(" ".join(row_words))
    return rows


def compile_legacy_dialogue(text: str, width: int = LEGACY_DIALOGUE_ROW_BYTES) -> str:
    """Convert authored LF paragraphs to the client's padded line format.

    The supplied legacy NPCScript resource uses space padding to place every
    subsequent line at a 137-byte boundary. SQL Script strings use the same
    137-byte layout: each dynamic subject/answer is a separate ``**`` segment.
    Return a Latin-1 string so MySQL's latin1 Script columns store the legacy
    bytes unchanged when the generated SQL is sent with ``SET NAMES utf8``.
    """
    if width < 1:
        raise ValueError("dialogue width must be positive")
    if "\n" not in text and "\r" not in text:
        return text

    output_segments: list[str] = []
    for segment in text.replace("\r\n", "\n").replace("\r", "\n").split("**"):
        paragraphs = [line.strip() for line in segment.split("\n")]
        rows = [row for paragraph in paragraphs for row in _wrap_paragraph(paragraph, width)]
        byte_rows = [_legacy_bytes(row) for row in rows]

        encoded = bytearray()
        for index, row in enumerate(byte_rows):
            encoded.extend(row)
            if index + 1 < len(byte_rows):
                padding = (-len(encoded)) % width
                if padding:
                    encoded.extend(b" " * padding)

        output_segments.append(encoded.decode("latin-1"))

    return "**".join(output_segments)
