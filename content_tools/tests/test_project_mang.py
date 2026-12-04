import json
from pathlib import Path
import unittest

from content_tools.sql_content import DEFAULT_SEED, parse_seed_rows
from content_tools.treasure import decode_binary
from content_tools.client_creature import creature_entry
from content_tools.client_npc import creature_sprite_entry, npc_info_entry
from content_tools.client_dependencies import resolve_creature_visual_dependencies
from content_tools.npc_quest_dependencies import (
    ContentError as NpcQuestContentError,
    validate_npc_quest_race_compatibility,
)
from content_tools.dialogue_text import compile_legacy_dialogue

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / 'content/projects/project-mang'
SQL = PROJECT / 'server/source/tables'


def read_table(name):
    return json.loads((SQL / f'{name}.json').read_text(encoding='utf-8'))


class ProjectMangTests(unittest.TestCase):
    def test_existing_monster_kill_quests_are_unchanged(self):
        source = read_table('MonsterKillQuestInfo')
        seed_rows = parse_seed_rows(DEFAULT_SEED.read_text(encoding='utf-8'), 'MonsterKillQuestInfo')
        original = [{column: row[i] for i, column in enumerate(source['columns'])} for row in seed_rows]
        self.assertTrue({row['QuestID'] for row in original}.isdisjoint(row['QuestID'] for row in source['rows']))
        self.assertEqual(len(source['rows']), 3)

    def test_mang_uses_unique_server_identity_and_zone_spawns(self):
        monster = next(row for row in read_table('MonsterInfo')['rows'] if row['MType'] == 13361)
        self.assertEqual((monster['SType'], monster['EName'], monster['MonsterClass']), (249, 'Mang', 0))
        self.assertEqual((monster['SlayerTreasure'], monster['VampireTreasure']), ('Mang', 'Mang'))
        zone = next(row for row in read_table('ZoneInfo')['rows'] if row['ZoneID'] == 8002)
        self.assertEqual(zone['MonsterList'], '(13361,10)')
        self.assertEqual((zone['SResurrectZoneID'], zone['SResurrectX'], zone['SResurrectY']), (64, 27, 220))
        self.assertEqual((zone['VResurrectZoneID'], zone['VResurrectX'], zone['VResurrectY']), (61, 102, 220))
        self.assertEqual((zone['OResurrectZoneID'], zone['OResurrectX'], zone['OResurrectY']), (1311, 24, 73))

    def test_all_races_get_five_kill_quest_and_guaranteed_drop(self):
        quests = [row for row in read_table('MonsterKillQuestInfo')['rows'] if row['TargetSType'] == 249]
        self.assertEqual({row['Race'] for row in quests}, {0, 1, 2})
        npc_sql = (PROJECT / 'server/source/sql/NPC.sql').read_text(encoding='utf-8')
        self.assertIn("SELECT 'MangKeeper', 8002, 44, 4,", npc_sql)
        self.assertEqual(validate_npc_quest_race_compatibility(4, {row['Race'] for row in quests})['quest_races'],
                         [0, 1, 2])
        with self.assertRaises(NpcQuestContentError):
            validate_npc_quest_race_compatibility(0, {row['Race'] for row in quests})
        dialogue = next(row for row in read_table('Script')['rows']
                        if row['ScriptID'] == 16001 and row['OwnerID'] == 'MangKeeper')
        self.assertTrue(dialogue['Subject'].isascii())
        self.assertTrue(dialogue['Content'].isascii())
        self.assertEqual(dialogue['Subject'].count('\n'), 2)
        compiled_subject = compile_legacy_dialogue(dialogue['Subject'])
        compiled_bytes = compiled_subject.encode('latin-1')
        self.assertNotIn(b'\n', compiled_bytes)
        self.assertTrue(compiled_bytes.startswith(
            b'Welcome back to Mang Hollow. The old stone gates have opened once more.' + b' ' * 66))
        self.assertTrue(compiled_bytes[137:].startswith(
            b'Five Mangs now roam these halls. Defeat them and bring proof to me.'))
        self.assertTrue(compiled_bytes[274:].startswith(
            b'Only Mangs in this hollow count; return when your hunt is complete.'))
        self.assertEqual(dialogue['Content'],
                         'Show me the Mang quests.**Claim my completed quest reward.')
        quest_info = (PROJECT / 'client/output/Data/Info/QuestInfo.inf').read_bytes()
        self.assertIn(b'Kill five Mangs', quest_info)
        self.assertEqual({row['Goal'] for row in quests}, {5})
        rewards = [row for row in read_table('ItemRewardInfo')['rows'] if row['RewardClass'] in {109, 110, 111}]
        self.assertEqual(len(rewards), 3)
        self.assertEqual({(row['IClass'], row['IType']) for row in rewards}, {(46, 4)})
        for race in ('slayer', 'vampire', 'ousters'):
            path = PROJECT / 'server/output/data' / f'Mang.{race}.bin'
            table = decode_binary(path.read_bytes(), path.name)['treasures'][0]
            item_class = table['item_classes'][0]
            self.assertEqual(table['item_chance'], 100000)
            self.assertEqual((item_class['id'], item_class['weight']), (6, 100000))
            self.assertEqual((item_class['items'][0]['type_id'], item_class['items'][0]['weight']), (0, 100000))

    def test_client_output_contains_all_six_runtime_files(self):
        root = PROJECT / 'client/output/Data'
        for path in ('Info/Creature.inf', 'Info/NPC.inf', 'Info/QuestInfo.inf', 'Info/Zone.inf',
                     'Map/MangHollow.map', 'Map/MangHollow.mip'):
            self.assertTrue((root / path).is_file(), path)
        source = (PROJECT / 'server/source/sql/Triggers.sql').read_text(encoding='utf-8')
        self.assertIn("'Dir : 1'", source)
        self.assertIn("ActionType : AskDynamic", source)
        self.assertIn("ActionType : SelectQuest", source)
        self.assertIn("ActionType : QuestReward", source)

    def test_legacy_npc_and_mang_creature_ids_resolve_to_authored_animations(self):
        table = (PROJECT / 'client/output/Data/Info/Creature.inf').read_bytes()
        keeper = creature_entry(table, 8002)
        mang = creature_entry(table, 13361)
        self.assertFalse(any(row['MType'] == 8002 for row in read_table('MonsterInfo')['rows']))
        self.assertEqual((keeper['name'], keeper['sprite_types'], keeper['tribe']),
                         (b'MangKeeper', (44,), 2))
        self.assertEqual((mang['name'], mang['sprite_types']), (b'Mang', (40,)))

        npc_info = (PROJECT / 'client/output/Data/Info/NPC.inf').read_bytes()
        keeper_info = npc_info_entry(npc_info, 8002)
        template_info = npc_info_entry(
            (PROJECT / 'client/reference/Data/Info/NPC.inf').read_bytes(), 108)
        self.assertEqual(keeper_info['name'], b'MangKeeper')
        self.assertTrue(keeper_info['description'].isascii())
        self.assertEqual(keeper_info['sprite_id'], template_info['sprite_id'])
        self.assertEqual(keeper_info['sprite_id'], 12)

        sprite_table = (PROJECT / 'client/reference/Data/Info/CreatureSprite.inf').read_bytes()
        sprite_info = creature_sprite_entry(sprite_table, 44)
        self.assertEqual(sprite_info['frame_id'], 42)
        self.assertEqual((sprite_info['first_sprite_id'], sprite_info['last_sprite_id']),
                         (6338, 6343))
        self.assertEqual(sprite_info['flags'] & 0x21, 0x21)

        working = resolve_creature_visual_dependencies(
            (PROJECT / 'client/reference/Data/Info/Creature.inf').read_bytes(),
            sprite_table, 108)
        keeper_visual = resolve_creature_visual_dependencies(table, sprite_table, 8002)
        self.assertEqual(keeper_visual['sprite_types'], working['sprite_types'])
        self.assertEqual(keeper_visual['frames'], working['frames'])


if __name__ == '__main__':
    unittest.main()
