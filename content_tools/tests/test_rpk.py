from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from content_tools.rpk import RpkExtractionError, extract_rpk


class RpkExtractionTests(unittest.TestCase):
    def test_external_unrar_extracts_into_runtime_sibling_loose_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "Item.rpk"
            archive.write_bytes(b"rar sample")

            def fake_run(command, **kwargs):
                output_dir = Path(command[-1])
                member = output_dir / "Weapon.inf"
                if "-o+" in command or not member.exists():
                    member.write_bytes(b"loose member")
                return SimpleNamespace(returncode=0, stdout="ok", stderr="")

            with patch("content_tools.rpk.subprocess.run", side_effect=fake_run) as run:
                result = extract_rpk(archive, "UnRAR.exe", "darkeden")
            self.assertEqual(archive.with_suffix(""), result["output_dir"])
            self.assertEqual(1, result["files"])
            self.assertEqual(1, result["new_files"])
            self.assertEqual(len(b"loose member"), result["bytes"])
            self.assertIn("-pdarkeden", run.call_args.args[0])
            self.assertIn("-o-", run.call_args.args[0])
            self.assertTrue(run.call_args.kwargs["capture_output"])

            with patch("content_tools.rpk.subprocess.run", side_effect=fake_run) as overwrite_run:
                second = extract_rpk(archive, "UnRAR.exe", "darkeden", overwrite=True)
            self.assertIn("-o+", overwrite_run.call_args.args[0])
            self.assertEqual(0, second["new_files"])

    def test_extraction_rejects_non_rpk_and_reports_tool_failure_without_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "not-rpk.zip"
            path.write_bytes(b"archive")
            with self.assertRaises(RpkExtractionError):
                extract_rpk(path, "UnRAR.exe", "darkeden")
            archive = Path(temp) / "Help.rpk"
            archive.write_bytes(b"archive")
            with patch("content_tools.rpk.subprocess.run",
                       return_value=SimpleNamespace(returncode=1, stdout="bad password", stderr="")):
                with self.assertRaisesRegex(RpkExtractionError, "bad password"):
                    extract_rpk(archive, "UnRAR.exe", "darkeden")


if __name__ == "__main__":
    unittest.main()
