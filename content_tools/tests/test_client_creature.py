from pathlib import Path
import struct
import unittest

from content_tools.client_creature import (append_creature, append_quest_info,
                                           creature_entry, creature_record,
                                           replace_reserved_creature)
from content_tools.client_dependencies import (resolve_creature_visual_dependencies,
                                               validate_creature_facing_direction)
from content_tools.visual import encode_creature_frame_pack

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
        mang_keeper_row = creature_record(output, 8002)
        working_npc_row = creature_record(source, 108)
        self.assertEqual(mang_keeper_row[4 + len(npc['name']):],
                         working_npc_row[4 + len(creature_entry(source, 108)['name']):])

    def test_reserved_npc_slot_rejects_unexpected_source_content(self):
        source = bytearray((INFO / 'Creature.inf').read_bytes())
        # A modified baseline must not be silently overwritten as if still reserved.
        bad = replace_reserved_creature(bytes(source), 8002, 'MangKeeper', 108, 44)
        with self.assertRaisesRegex(ValueError, 'not the expected reserved placeholder'):
            replace_reserved_creature(bad, 8002, 'MangKeeper', 108, 44)

    def test_resolve_client_visual_dependency_chain(self):
        creatures = (INFO / 'Creature.inf').read_bytes()
        sprites = (INFO / 'CreatureSprite.inf').read_bytes()
        resolved = resolve_creature_visual_dependencies(creatures, sprites, 108)
        self.assertEqual(resolved['sprite_types'], [44])
        self.assertEqual(resolved['frames'][0]['frame_id'], 42)
        self.assertEqual(resolved['frames'][0]['first_sprite_id'], 6338)
        self.assertEqual(resolved['frames'][0]['last_sprite_id'], 6343)
        with self.assertRaisesRegex(ValueError, 'outside table size'):
            resolve_creature_visual_dependencies(creatures, sprites, 90000)

    def test_npc_facing_direction_requires_a_stand_frame_in_the_frame_pack(self):
        creatures = (INFO / 'Creature.inf').read_bytes()
        sprites = (INFO / 'CreatureSprite.inf').read_bytes()
        frame_rows = [{'id': i, 'actions': []} for i in range(43)]
        frame_rows[42] = {'id': 42, 'actions': [{
            'id': 0,
            'directions': [{'id': direction, 'frames': (
                [{'sprite_id': 6338, 'x_offset': 13, 'y_offset': -61}]
                if direction == 1 else [])} for direction in range(8)],
        }]}
        frame_pack = encode_creature_frame_pack({
            'format': 'darkeden-cfpk', 'version': 1,
            'creatures': frame_rows, 'trailing_bytes': b'',
        })

        visible = validate_creature_facing_direction(
            creatures, sprites, frame_pack, 108, direction=1)
        self.assertEqual(visible['direction_frames'], [
            {'sprite_type': 44, 'frame_id': 42, 'frame_count': 1}])
        with self.assertRaisesRegex(ValueError, 'action 0 direction 0 has no frames'):
            validate_creature_facing_direction(
                creatures, sprites, frame_pack, 108, direction=0)

    def test_append_three_quest_titles(self):
        source = (INFO / 'QuestInfo.inf').read_bytes()
        output = append_quest_info(source, [(109, 'Kill five Mangs', 5), (110, 'Kill five Mangs', 5), (111, 'Kill five Mangs', 5)])
        self.assertEqual(struct.unpack_from('<II', output), (0, 111))
        self.assertEqual(output.count(b'Kill five Mangs'), 3)
        with self.assertRaises(ValueError):
            append_quest_info(source, [(108, 'duplicate', 5)])

if __name__ == '__main__':
    unittest.main()
