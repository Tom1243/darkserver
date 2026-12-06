"""Read the packaged overlay with the same C++ loader used by the two servers."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from content_tools.sql_content import DEFAULT_SEED, parse_seed_rows

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "localization/server"


@unittest.skipUnless(shutil.which("g++") and shutil.which("flock"), "requires Linux build tools")
class ServerEnglishTests(unittest.TestCase):
    def test_installed_and_restored_pool(self):
        rows = [line.split("\t") for line in (PACKAGE / "English/notices.tsv").read_text().splitlines()]
        records = {key: value for key, value, *_ in rows}
        aliases = {row[2]: row[0] for row in rows if len(row) == 3}
        self.assertEqual(len(aliases), 25)
        native = (ROOT / "src/Core/CGSayHandler.cpp").read_text()
        for literal in aliases:
            self.assertIn('setMessage("' + literal + '")', native)
        seed = DEFAULT_SEED.read_text()
        originals = {f"{pool}.{n}": text for pool in ("GS", "SS")
                     for n, text in parse_seed_rows(seed, pool + "StringPool")}
        ids = sorted(records.keys() & originals.keys())
        self.assertEqual(len(ids), 348)
        self.assertEqual(len(records) - len(ids), 75)
        ids.append("CGSayHandler.the_paid_zone_is_now_open")
        originals[ids[-1]] = "stock notice"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active = root / "data/language"
            shutil.copytree(ROOT / "data/language", active)
            cpp = root / "read.cpp"
            cpp.write_text('#include "ServerLanguage.h"\n#include <iostream>\n'
                           'int main(int argc,char** argv) { ServerLanguage::load(argv[1]);'
                           'std::string key,src; while(std::getline(std::cin,key) && std::getline(std::cin,src))'
                           'std::cout << (key == "literal" ? ServerLanguage::literal(src.c_str()) : ServerLanguage::text(key,src.c_str())) << "\\n"; }')
            exe = root / "read"
            subprocess.run(["g++", "-std=c++11", "-I", ROOT / "src/Core", cpp, "-o", exe], check=True)
            def verify(expected):
                data = "".join(k + "\n" + originals[k] + "\n" for k in ids)
                literals = [*aliases, "unmapped message"]
                data += "".join("literal\n" + source + "\n" for source in literals)
                displayed = [records[aliases[src]] if expected is records and src in aliases else src
                             for src in literals]
                result = subprocess.check_output([exe, root], input=data, text=True)
                self.assertEqual(result.splitlines(), [expected[k] for k in ids] + displayed)
            verify(originals)
            for _ in range(2):
                subprocess.run(["bash", PACKAGE / "language.sh", "install-english", active], check=True)
                verify(records)
            # Upgrade a prior installation made with the published Downloads patch.
            (active / "notices.tsv").write_text("".join(key + "\t" + value + "\n" for key, value, *_ in rows))
            subprocess.run(["bash", PACKAGE / "language.sh", "install-english", active], check=True)
            verify(records)
            subprocess.run(["bash", PACKAGE / "language.sh", "restore-default", active], check=True)
            self.assertFalse((active / "notices.tsv").exists())
            verify(originals)
