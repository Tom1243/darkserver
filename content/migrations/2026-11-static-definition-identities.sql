-- One-time schema support for keyed NPC and SkillTreeInfo content deployment.
-- Run only on a backed-up, isolated or maintenance-window database after
-- confirming both preflight queries return no rows. This migration is not
-- idempotent: do not rerun if either index already exists.

SELECT ZoneID, NPCID, COUNT(*) AS duplicate_count
FROM NPC
GROUP BY ZoneID, NPCID
HAVING COUNT(*) > 1;

SELECT SkillType, Parent, COUNT(*) AS duplicate_count
FROM SkillTreeInfo
GROUP BY SkillType, Parent
HAVING COUNT(*) > 1;

ALTER TABLE NPC
  ADD UNIQUE KEY NPC_content_u1 (ZoneID, NPCID);

ALTER TABLE SkillTreeInfo
  ADD UNIQUE KEY SkillTreeInfo_content_u1 (SkillType, Parent);
