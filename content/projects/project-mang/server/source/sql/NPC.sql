-- NPC has no primary/unique key in the current schema, so use a guarded insert.
INSERT INTO NPC (Name, NPCID, SpriteType, Race, MainColor, SubColor, ZoneID, ClanType, ShowInMinimap, Description, TaxingCastleZoneID)
SELECT 'MangKeeper', 8002, 44, 0, 1, 1, 8002, 0, 1, 'Mang Hollow quest giver', 0
WHERE NOT EXISTS (SELECT 1 FROM NPC WHERE ZoneID=8002 AND NPCID=8002);
