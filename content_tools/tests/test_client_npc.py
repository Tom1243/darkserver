from pathlib import Path
import struct
import unittest

from content_tools.client_npc import (append_npc_info, creature_sprite_entry,
                                      npc_info_entry)

ROOT = Path(__file__).resolve().parents[2]
INFO = ROOT / 'content/projects/project-mang/client/reference/Data/Info'


class ClientNpcTests(unittest.TestCase):
    def test_mangkeeper_has_npc_metadata_and_same_sprite_portrait(self):
        source = (INFO / 'NPC.inf').read_bytes()
        working_npc = npc_info_entry(source, 108)
        self.assertEqual((working_npc['name'], working_npc['sprite_id']), (b'Smilovich', 12))
        self.assertEqual(working_npc['shops'], [])

        output = append_npc_info(source, 8002, 'MangKeeper', 108,
                                 'Keeper of Mang Hollow.')
        self.assertEqual(len(output), len(source) + 52)
        keeper = npc_info_entry(output, 8002)
        self.assertEqual(keeper, {
            'id': 8002,
            'name': b'MangKeeper',
            'shops': [],
            'description': b'Keeper of Mang Hollow.',
            'sprite_id': 12,
        })
        self.assertEqual(output[4:len(source)], source[4:])
        with self.assertRaisesRegex(ValueError, 'already exists'):
            append_npc_info(output, 8002, 'MangKeeper', 108, 'duplicate')

    def test_sprite_44_metadata_points_to_valid_npc_animation_and_asset_range(self):
        table = (INFO / 'CreatureSprite.inf').read_bytes()
        entry = creature_sprite_entry(table, 44)
        self.assertEqual(entry['frame_id'], 42)
        self.assertEqual((entry['first_sprite_id'], entry['last_sprite_id']), (6338, 6343))
        self.assertEqual((entry['first_shadow_sprite_id'], entry['last_shadow_sprite_id']),
                         (6338, 6343))
        self.assertEqual(entry['flags'] & 0x21, 0x21)  # NPC and Slayer sprite.


if __name__ == '__main__':
    unittest.main()
