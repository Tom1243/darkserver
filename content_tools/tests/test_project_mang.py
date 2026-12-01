import json
from pathlib import Path
import unittest

from content_tools.sql_content import DEFAULT_SEED, parse_seed_rows
from content_tools.treasure import decode_binary
from content_tools.client_creature import creature_entry

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / 'content/projects/project-mang'
SQL = ROOT / 'content/src/sql'


def read_table(name):
    return json.loads((SQL / f'{name}.json').read_text(encoding='utf-8'))


class ProjectMangTests(unittest.TestCase):
    def test_existing_monster_kill_quests_are_unchanged(self):
        source = read_table('MonsterKillQuestInfo')
        seed_rows = parse_seed_rows(DEFAULT_SEED.read_text(encoding='utf-8'), 'MonsterKillQuestInfo')
        original = [{column: row[i] for i, column in enumerate(source['columns'])} for row in seed_rows]
        self.assertEqual(source['rows'][:len(original)], original)
        self.assertEqual(len(source['rows']) - len(original), 3)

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

    def test_client_output_contains_all_five_runtime_files(self):
        root = PROJECT / 'client/output/Data'
        for path in ('Info/Creature.inf', 'Info/QuestInfo.inf', 'Info/Zone.inf',
                     'Map/MangHollow.map', 'Map/MangHollow.mip'):
            self.assertTrue((root / path).is_file(), path)
        source = (PROJECT / 'server/source/sql/Triggers.sql').read_text(encoding='utf-8')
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


if __name__ == '__main__':
    unittest.main()
