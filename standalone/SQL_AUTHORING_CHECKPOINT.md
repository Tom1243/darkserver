# SQL game-definition authoring checkpoint

## Verified on Tower

Tower completed the SQL authoring verification against commit
`2c3a9d852626252120e9ffe78b1f67322ea7188a` in the isolated selfbuilt stack.
The results below were reported by Tower; the exact restored-record comparison
noted under limitations was not independently relayed.

- All 49 automated tests passed in 98.547 seconds.
- Fresh initialization matched 374 `DARKEDEN` tables, 234 populated tables,
  and 65,397 seed rows. Temporary containers, volumes, and networks were
  removed after the check.
- Target database identity verification passed and a recovery checkpoint was
  generated. The checkpoint is private Tower data and is not stored here.
- Unique composite identity indexes were added for `NPC(ZoneID,NPCID)` and
  `SkillTreeInfo(SkillType,Parent)`. Migration succeeded again without creating
  duplicate indexes.
- Baseline compilation validated 83 definition tables and generated zero DML;
  baseline deployment passed.
- A generated upsert modified Monster 4 and inserted Monster 804. Repeating the
  upsert passed. An intentionally failing transaction returned status 1 and
  both monster definitions retained their pre-transaction values.
- Exact-key deletion of Monster 804 passed, as did repeating the deletion.
- Deployment fingerprints reported unrelated definitions and all `USERINFO`
  data byte-stable across the tested deployments.
- The selfbuilt game subsequently started, and Thomas logged in and walked
  around without an apparent issue.

Tower also found that `mysqldump` emitted a PROCESS-privilege warning. The two
verifier dump paths and the runbook's probe-row dump command now pass
`--no-tablespaces`. This avoids requesting tablespace metadata and does not
change the table data captured by those commands.

## Unconfirmed comparison

The exact before/after comparison of the restored original `MonsterInfo` record
was requested, but its output was not relayed. This checkpoint does not claim
that specific comparison passed. The separately reported transactional
rollback value check and the deletion/deployment fingerprint results remain
recorded as confirmed.

## Remaining limitations

- Database ownership classification remains incomplete: the inventory records
  82 static tables, one dormant definition, 24 runtime-state tables, 20
  persistent/telemetry tables, six legacy/dormant candidates, and 241
  `unclassified_preserved` tables. The 241 unclassified tables remain outside
  the authoring allowlist until server loader and write-path evidence supports
  classification.
- Static client dialogue is indexed through `NPCScript.inf`; exact installed
  file-definition binding and string-level alignment remain unresolved in the
  available workspace evidence.
- The runtime smoke test establishes startup, login, and basic movement after
  migration. It is not broad gameplay or practical custom-content validation.
- The disposable probe exercised one `MonsterInfo` update, insertion,
  repeat, failed-transaction rollback, and exact-key deletion. It does not
  establish coverage of every definition table or every runtime consumer.
- The recovery checkpoint contains private account and character data. Tower
  retains it outside Git; no dump, manifest, or checksum was provided for this
  repository checkpoint.

## Project state

The SQL authoring and safe deployment verification milestone is complete for
the paths listed above. This checkpoint records the review and the
`--no-tablespaces` follow-up; no subsequent development milestone is started
here. The original production stack remains separate and untouched.

For reproducible commands and recovery procedures, see
[`SQL_AUTHORING_VERIFICATION.md`](SQL_AUTHORING_VERIFICATION.md).
