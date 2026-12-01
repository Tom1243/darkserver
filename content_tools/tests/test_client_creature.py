from pathlib import Path
import struct
import unittest

from content_tools.client_creature import (append_creature, append_quest_info,
                                           creature_entry, replace_reserved_creature)

ROOT = Path(__file__).resolve().parents[2]
INFO = ROOT / 'content/projects/project-mang/client/reference/Data/Info'

class ClientCreatureTests(unittest.TestCase):
    def test_append_mang_animation_row(self):
        source = (INFO / 'Creature.inf').read_bytes()
        output = append_creature(source)
        self.assertEqual(len(output), len(source))
        self.assertEqual(struct.unpack_from('<I', output)[0], 13362)
        self.assertEqual(output[:4], struct.pack('<I', 13362))
        self.assertEqual(output[-100:], source[-100:])
        self.assertEqual(output.count(b'Mang'), source.count(b'Mang') + 1)

    def test_mang_keeper_wire_identity_resolves_to_its_npc_sprite(self):
        source = (INFO / 'Creature.inf').read_bytes()
        output = replace_reserved_creature(source, 8002, 'MangKeeper', 108, 44)
        self.assertGreater(len(output), len(source))
        npc = creature_entry(output, 8002)
        self.assertEqual(npc, {'id': 8002, 'name': b'MangKeeper', 'sprite_types': (44,), 'tribe': 2})
        self.assertEqual(creature_entry(source, 8002)['sprite_types'], (555,))

    def test_reserved_npc_slot_rejects_unexpected_source_content(self):
        source = bytearray((INFO / 'Creature.inf').read_bytes())
        # A modified baseline must not be silently overwritten as if still reserved.
        bad = replace_reserved_creature(bytes(source), 8002, 'MangKeeper', 108, 44)
        with self.assertRaisesRegex(ValueError, 'not the expected reserved placeholder'):
            replace_reserved_creature(bad, 8002, 'MangKeeper', 108, 44)

    def test_append_three_quest_titles(self):
        source = (INFO / 'QuestInfo.inf').read_bytes()
        output = append_quest_info(source, [(109, 'Kill five Mangs', 5), (110, 'Kill five Mangs', 5), (111, 'Kill five Mangs', 5)])
        self.assertEqual(struct.unpack_from('<II', output), (0, 111))
        self.assertEqual(output.count(b'Kill five Mangs'), 3)
        with self.assertRaises(ValueError):
            append_quest_info(source, [(108, 'duplicate', 5)])

if __name__ == '__main__':
    unittest.main()
