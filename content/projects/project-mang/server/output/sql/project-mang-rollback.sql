-- Remove only the Project Mang rows. Stop the selfbuilt game server first.
START TRANSACTION;
DELETE FROM Triggers WHERE TriggerID IN (16001, 16002, 16003, 16004) AND NPC='MangKeeper';
DELETE FROM NPC WHERE ZoneID=8002 AND NPCID=8002 AND Name='MangKeeper';
DELETE FROM Script WHERE ScriptID=16001 AND OwnerID='MangKeeper';
DELETE FROM ItemRewardInfo WHERE RewardID IN (174, 175, 176) AND NPC='MangKeeper';
DELETE FROM MonsterKillQuestInfo WHERE QuestID IN (109, 110, 111) AND NPC='MangKeeper';
DELETE FROM MonsterInfo WHERE MType=13361 AND EName='Mang' AND SType=249;
DELETE FROM ZoneInfo WHERE ZoneID=8002 AND FullName='Mang Hollow';
COMMIT;
