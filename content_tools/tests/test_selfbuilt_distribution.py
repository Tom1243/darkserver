"""Distribution contract and byte-exact GDR language selection."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from content_tools.sql_content import DEFAULT_SEED, parse_seed_rows

ROOT = Path(__file__).resolve().parents[2]
LANG = ROOT / "localization/server"


class SelfbuiltDistributionTests(unittest.TestCase):
    def test_default_data_and_seed(self):
        binaries = {p.name: p.read_bytes() for p in (ROOT / "data").glob("*.bin")}
        reference = {p.name: p.read_bytes() for p in (ROOT / "content/reference/treasure").glob("*.bin")}
        self.assertEqual(len(reference), 249)
        self.assertEqual(reference, binaries)
        self.assertFalse(any((ROOT / "data").glob("manghollow.*")))
        image = (ROOT / "Dockerfile.selfbuilt").read_text()
        self.assertIn("COPY data/ /home/darkeden/vs/data/", image)
        self.assertNotIn("content-builder", image)
        self.assertNotIn("project-mang", image)
        seed = DEFAULT_SEED.read_text()
        for table, field, claimed in (("NPC", 1, {8002}), ("MonsterInfo", 0, {13361}),
                                      ("ZoneInfo", 0, {8002}), ("Script", 0, {16001}),
                                      ("MonsterKillQuestInfo", 0, {109, 110, 111})):
            rows = parse_seed_rows(seed, table)
            self.assertTrue(rows)
            self.assertFalse({r[field] for r in rows} & claimed, table)

    @unittest.skipUnless(shutil.which("g++") and shutil.which("flock"), "requires Linux build tools")
    def test_engine_messages_switch_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            folder = home / "data/language"
            shutil.copytree(ROOT / "data/language", folder)
            active = folder / "gdr-lair.txt"
            original = active.read_bytes()
            self.assertEqual(hashlib.sha256(original).hexdigest(),
                             "2cd5086fbd7f6f4ace696c878bcf67ca36d108e2b2fc7b18845f2964c813b72d")
            probe = home / "read.cpp"
            probe.write_text('#include "GDRLairMessages.h"\n#include <iostream>\n'
                             'int main(int argc, char** argv) { auto m = GDRLairMessages::load(argv[1]);'
                             'std::cout << m.countdown(17) << "\\n" << m.console << "\\n" << m.closed << "\\n"; }')
            exe = home / "read"
            subprocess.run(["g++", "-std=c++11", "-I", ROOT / "src/server/gameserver", probe, "-o", exe], check=True)
            def verify(expected):
                self.assertEqual(subprocess.check_output([exe, home]), expected.replace(b"%d", b"17"))
            def switch(action, check=True):
                return subprocess.run(["bash", LANG / "language.sh", action, folder],
                                      check=check, capture_output=True)
            verify(original)
            for _ in range(2):
                switch("install-english")
                verify((LANG / "English/gdr-lair.txt").read_bytes())
                self.assertEqual((folder / "Default/gdr-lair.txt").read_bytes(), original)
            active.write_bytes(b"custom local editing")
            self.assertNotEqual(switch("restore-default", check=False).returncode, 0)
            verify(original)  # Malformed input uses original engine strings.
            shutil.copyfile(LANG / "English/gdr-lair.txt", active)
            switch("restore-default")
            switch("restore-default")
            self.assertEqual(active.read_bytes(), original)
            verify(original)
