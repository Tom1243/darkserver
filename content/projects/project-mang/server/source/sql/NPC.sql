-- NPC has no primary/unique key in the current schema, so use a guarded insert.
INSERT INTO NPC (Name, NPCID, SpriteType, Race, MainColor, SubColor, ZoneID, ClanType, ShowInMinimap, Description, TaxingCastleZoneID)
SELECT 'MangKeeper', 8002, 44, 4, 1, 1, 8002, 0, 1, 'Mang Hollow quest giver', 0
WHERE NOT EXISTS (SELECT 1 FROM NPC WHERE ZoneID=8002 AND NPCID=8002);
-- NPC_RACE_UNKNOWN (4) is neutral: all three player races can reach TalkedBy triggers.
-- Repair the existing Slayer-only row from the initial Project Mang deployment.
UPDATE NPC SET Race=4
WHERE ZoneID=8002 AND NPCID=8002 AND Name='MangKeeper' AND Race IN (0,4);
