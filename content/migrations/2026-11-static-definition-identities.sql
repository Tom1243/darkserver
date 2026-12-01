-- Schema support for keyed NPC and SkillTreeInfo content deployment.
-- For existing installations, prefer standalone/sql-content-verify.sh migrate:
-- it validates the target, rejects duplicate pairs, handles either index
-- already being present, and is safe to rerun after a partial ALTER failure.
-- The direct ALTER statements below are manual reference SQL and are not
-- idempotent; do not run them if either matching unique index already exists.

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
