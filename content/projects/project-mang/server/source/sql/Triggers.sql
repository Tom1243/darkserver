-- Project Mang NPC dialogue/quest flow. These IDs are new in the exported baseline; confirm they are unused on the target database.
-- Conditions/Actions strings require actual line feeds; CHAR(10) avoids SQL-mode-dependent backslash handling.
INSERT INTO Triggers (TriggerID, TriggerType, NPC, QuestID, Conditions, Actions)
VALUES (16001, 'NPC', 'MangKeeper', 0,
CONCAT('ConditionType : AtFirst', CHAR(10)),
CONCAT('ActionType : SetPosition', CHAR(10), 'ZoneID : 8002', CHAR(10), 'X : 34', CHAR(10), 'Y : 30', CHAR(10), 'Dir : 1', CHAR(10), 'ActionType : InitSimpleQuest', CHAR(10)))
ON DUPLICATE KEY UPDATE TriggerType=VALUES(TriggerType), NPC=VALUES(NPC), QuestID=VALUES(QuestID), Conditions=VALUES(Conditions), Actions=VALUES(Actions);
INSERT INTO Triggers (TriggerID, TriggerType, NPC, QuestID, Conditions, Actions)
VALUES (16002, 'NPC', 'MangKeeper', 0,
CONCAT('ConditionType : TalkedBy', CHAR(10)),
CONCAT('ActionType : AskDynamic', CHAR(10), 'ScriptID : 16001', CHAR(10)))
ON DUPLICATE KEY UPDATE TriggerType=VALUES(TriggerType), NPC=VALUES(NPC), QuestID=VALUES(QuestID), Conditions=VALUES(Conditions), Actions=VALUES(Actions);
INSERT INTO Triggers (TriggerID, TriggerType, NPC, QuestID, Conditions, Actions)
VALUES (16003, 'NPC', 'MangKeeper', 0,
CONCAT('ConditionType : AnsweredBy', CHAR(10), 'ScriptID : 16001', CHAR(10), 'AnswerID : 1', CHAR(10)),
'ActionType : SelectQuest')
ON DUPLICATE KEY UPDATE TriggerType=VALUES(TriggerType), NPC=VALUES(NPC), QuestID=VALUES(QuestID), Conditions=VALUES(Conditions), Actions=VALUES(Actions);
INSERT INTO Triggers (TriggerID, TriggerType, NPC, QuestID, Conditions, Actions)
VALUES (16004, 'NPC', 'MangKeeper', 0,
CONCAT('ConditionType : AnsweredBy', CHAR(10), 'ScriptID : 16001', CHAR(10), 'AnswerID : 2', CHAR(10)),
'ActionType : QuestReward')
ON DUPLICATE KEY UPDATE TriggerType=VALUES(TriggerType), NPC=VALUES(NPC), QuestID=VALUES(QuestID), Conditions=VALUES(Conditions), Actions=VALUES(Actions);
