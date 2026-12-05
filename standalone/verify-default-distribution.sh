#!/usr/bin/env bash
# Build a private image and boot a new disposable database/game with no host ports.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
name="de-check-${tmp##*.}"
image="$name:check"
cleanup() {
    docker rm -fv "$name-game" "$name-db" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    docker image rm "$image" >/dev/null 2>&1 || true
    rm -rf -- "$tmp"
}
trap cleanup EXIT
docker build -f Dockerfile.selfbuilt --build-arg BUILD_JOBS="${BUILD_JOBS:-2}" -t "$image" .
docker network create "$name" >/dev/null
docker run -d --name "$name-db" --network "$name" --network-alias odk-mysql \
    --tmpfs /var/lib/mysql -e MYSQL_RANDOM_ROOT_PASSWORD=yes \
    -v "$PWD/initdb/a-setup.sql:/docker-entrypoint-initdb.d/0-schema.sql:ro" \
    -v "$PWD/initdb/DARKEDEN.sql:/docker-entrypoint-initdb.d/1-schema.sql:ro" \
    -v "$PWD/initdb/USERINFO.sql:/docker-entrypoint-initdb.d/2-schema.sql:ro" \
    -v "$PWD/standalone/fresh-world.sql:/docker-entrypoint-initdb.d/zz-fresh.sql:ro" \
    -v "$PWD/standalone/admin.sh:/opt/darkeden-admin:ro" mysql:5.7.44 \
    --sql-mode=ONLY_FULL_GROUP_BY,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION >/dev/null
for ((i=0;i<180;i++)); do
    if docker exec "$name-db" bash /opt/darkeden-admin health >/dev/null 2>&1; then break; fi
    sleep 2
done
db=(docker exec "$name-db" bash /opt/darkeden-admin sql mysql --protocol=tcp -h127.0.0.1 -uelcastle -N -B DARKEDEN)
[[ $("${db[@]}" -e "SELECT (SELECT COUNT(*) FROM ZoneInfo WHERE ZoneID=8002)+(SELECT COUNT(*) FROM NPC WHERE NPCID=8002)+(SELECT COUNT(*) FROM MonsterInfo WHERE MType=13361)+(SELECT COUNT(*) FROM Script WHERE ScriptID=16001)+(SELECT COUNT(*) FROM MonsterKillQuestInfo WHERE QuestID IN (109,110,111))") == 0 ]]
docker exec -e ADVERTISE_IP=127.0.0.1 "$name-db" bash /opt/darkeden-admin address
docker create --name "$name-game" --network "$name" "$image" >/dev/null
docker cp "$name-game:/home/darkeden/vs/data" "$tmp/data"
diff -qr data "$tmp/data"
docker start "$name-game" >/dev/null
for ((i=0;i<180;i++)); do
    if [[ $(docker inspect -f '{{.State.Health.Status}}' "$name-game") == healthy ]]; then break; fi
    sleep 2
done
[[ $(docker inspect -f '{{.State.Health.Status}}' "$name-game") == healthy ]]
bash localization/server/language.sh install-english "$tmp/data/language"
cmp localization/server/English/gdr-lair.txt "$tmp/data/language/gdr-lair.txt"
bash localization/server/language.sh restore-default "$tmp/data/language"
cmp data/language/gdr-lair.txt "$tmp/data/language/gdr-lair.txt"
echo "Fresh selfbuilt image, database, server startup and language resource checks passed."
