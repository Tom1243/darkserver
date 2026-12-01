#!/usr/bin/env bash
# Rebuild and compare Project Mang runtime artifacts; optional image contents check.
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PROJECT=content/projects/project-mang
TMP=$(mktemp -d /tmp/project-mang-verify.XXXXXX)
trap 'rm -rf "$TMP"' EXIT

if [[ ${1:-} != "" && ${1:-} != --image ]]; then
  echo "Usage: standalone/verify-project-mang.sh [--image]" >&2
  exit 2
fi

python3 -m unittest content_tools.tests.test_client_creature \
  content_tools.tests.test_client_zone content_tools.tests.test_project_mang -v
python3 -m content_tools map-compile \
  --source "$PROJECT/maps/source" --output "$TMP/maps"
python3 -m content_tools client-zone-compile \
  "$PROJECT/client/source/Zone.inf.json" "$TMP/client/Data/Info/Zone.inf"
python3 -m content_tools compile \
  --source "$PROJECT/server/source/treasure" --output "$TMP/server/data"
cp "$TMP/maps/server/manghollow.smp" "$TMP/server/data/manghollow.smp"
cp "$TMP/maps/server/manghollow.ssi" "$TMP/server/data/manghollow.ssi"
python3 - "$PROJECT" "$TMP/client" <<'PY'
from pathlib import Path
import sys
from content_tools.client_creature import (append_creature, append_quest_info,
                                           replace_reserved_creature)
project, out = Path(sys.argv[1]), Path(sys.argv[2])
ref = project / 'client/reference/Data/Info'
info = out / 'Data/Info'
info.mkdir(parents=True, exist_ok=True)
creatures = (ref / 'Creature.inf').read_bytes()
# GCAddNPC resolves NPCID through Creature.inf and does not use the packet's
# SpriteType to select its animation. Bind MangKeeper's NPCID to its sprite.
creatures = replace_reserved_creature(creatures, 8002, 'MangKeeper', 108, 44)
(info / 'Creature.inf').write_bytes(append_creature(creatures))
(info / 'QuestInfo.inf').write_bytes(append_quest_info(
    (ref / 'QuestInfo.inf').read_bytes(),
    [(109, 'Kill five Mangs', 5), (110, 'Kill five Mangs', 5), (111, 'Kill five Mangs', 5)]))
PY
mkdir -p "$TMP/client/Data/Map"
cp "$TMP/maps/client/MangHollow.map" "$TMP/client/Data/Map/MangHollow.map"
cp "$PROJECT/maps/assets/MangHollow.mip" "$TMP/client/Data/Map/MangHollow.mip"
python3 -m content_tools sql-validate
python3 -m content_tools sql-compile --output "$TMP/server/sql/project-mang-upserts.sql"

python3 -m content_tools map-verify-pair \
  "$TMP/client/Data/Map/MangHollow.map" "$TMP/maps/server/manghollow.smp"
while IFS='|' read -r generated published; do
  [[ -n "$generated" ]] || continue
  cmp "$TMP/$generated" "$PROJECT/$published"
  printf 'MATCH %s\n' "$published"
done <<'EOF'
client/Data/Info/Creature.inf|client/output/Data/Info/Creature.inf
client/Data/Info/QuestInfo.inf|client/output/Data/Info/QuestInfo.inf
client/Data/Info/Zone.inf|client/output/Data/Info/Zone.inf
client/Data/Map/MangHollow.map|client/output/Data/Map/MangHollow.map
client/Data/Map/MangHollow.mip|client/output/Data/Map/MangHollow.mip
server/data/Mang.ousters.bin|server/output/data/Mang.ousters.bin
server/data/Mang.slayer.bin|server/output/data/Mang.slayer.bin
server/data/Mang.vampire.bin|server/output/data/Mang.vampire.bin
server/data/manghollow.smp|server/output/data/manghollow.smp
server/data/manghollow.ssi|server/output/data/manghollow.ssi
EOF
cmp "$TMP/server/sql/project-mang-upserts.sql" "$PROJECT/server/output/sql/project-mang-upserts.sql"
cmp "$PROJECT/server/source/sql/NPC.sql" "$PROJECT/server/output/sql/NPC.sql"
cmp "$PROJECT/server/source/sql/Triggers.sql" "$PROJECT/server/output/sql/Triggers.sql"
(cd "$ROOT" && sha256sum -c "$PROJECT/SHA256SUMS")
printf 'PROJECT MANG ARTIFACTS OK\n'

if [[ ${1:-} == --image ]]; then
  image=${DARKEDEN_IMAGE:-darkeden-selfbuilt:local}
  for file in Mang.ousters.bin Mang.slayer.bin Mang.vampire.bin manghollow.smp manghollow.ssi; do
    docker run --rm --entrypoint cat "$image" "/home/darkeden/vs/data/$file" > "$TMP/$file"
    cmp "$TMP/$file" "$PROJECT/server/output/data/$file"
    printf 'IMAGE MATCH %s\n' "$file"
  done
fi
