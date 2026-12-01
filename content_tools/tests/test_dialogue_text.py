import unittest

from content_tools.dialogue_text import (
    LEGACY_DIALOGUE_ROW_BYTES,
    compile_legacy_dialogue,
)


class LegacyDialogueTests(unittest.TestCase):
    def test_multiline_ascii_uses_observed_137_byte_rows(self):
        authored = (
            "Mang has returned to this hollow.\n"
            "Defeat five Mangs to earn a Gemstone.\n"
            "Only Mang Hollow Mangs count toward this quest."
        )
        compiled = compile_legacy_dialogue(authored)
        raw = compiled.encode("latin-1")
        self.assertNotIn(b"\n", raw)
        self.assertEqual(raw[:33], b"Mang has returned to this hollow.")
        self.assertEqual(raw[33:137], b" " * 104)
        self.assertTrue(raw.startswith(b"Mang has returned to this hollow." + b" " * 104))
        self.assertEqual(raw[137:174], b"Defeat five Mangs to earn a Gemstone.")
        self.assertEqual(raw[137 + 37:2 * LEGACY_DIALOGUE_ROW_BYTES], b" " * 100)
        self.assertEqual(raw[2 * LEGACY_DIALOGUE_ROW_BYTES:],
                         b"Only Mang Hollow Mangs count toward this quest.")

    def test_cp949_bytes_are_preserved_and_padding_is_byte_based(self):
        compiled = compile_legacy_dialogue("안녕하세요.\n다시 오세요.")
        raw = compiled.encode("latin-1")
        first = "안녕하세요.".encode("cp949")
        second = "다시 오세요.".encode("cp949")
        self.assertEqual(raw[:len(first)], first)
        self.assertEqual(raw[len(first):137], b" " * (137 - len(first)))
        self.assertEqual(raw[137:], second)

    def test_existing_single_line_padding_is_not_normalized(self):
        authored = "already  padded"
        self.assertEqual(compile_legacy_dialogue(authored), authored)

    def test_segments_separated_by_dialogue_delimiter_have_independent_rows(self):
        compiled = compile_legacy_dialogue("First line\nSecond line**Answer one\nAnswer two")
        left, right = compiled.split("**")
        self.assertEqual(left.encode("latin-1")[10:137], b" " * 127)
        self.assertEqual(right.encode("latin-1")[11:137], b" " * 126)


if __name__ == "__main__":
    unittest.main()
