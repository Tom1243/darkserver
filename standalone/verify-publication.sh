#!/usr/bin/env bash
# Independently compare a published selfbuilt commit with locally tested files.
set -Eeuo pipefail
export LC_ALL=C

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
usage() { echo "Usage: standalone/verify-publication.sh <full-commit-sha> [path ...]" >&2; exit 2; }
[[ $# -ge 1 ]] || usage
expected=$1
shift
[[ "$expected" =~ ^[0-9a-f]{40}$ ]] || { echo "Expected a full lowercase Git commit SHA." >&2; exit 2; }

git fetch --quiet origin selfbuilt
remote=$(git ls-remote origin refs/heads/selfbuilt | awk 'NR==1 {print $1}')
[[ "$remote" == "$expected" ]] || { echo "Remote selfbuilt is $remote, expected $expected." >&2; exit 1; }
[[ $(git rev-parse HEAD) == "$expected" ]] || { echo "Checked-out HEAD differs from expected commit." >&2; exit 1; }
git cat-file -e "$expected^{commit}"

if (($# == 0)); then
  set -- initdb/DARKEDEN.sql content/schema/sql-content-tables.json content/src/sql/*.json
fi
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
for path in "$@"; do
  [[ -f "$path" ]] || { echo "Missing local artifact: $path" >&2; exit 1; }
  git show "$expected:$path" > "$tmp" || { echo "Artifact is absent from published commit: $path" >&2; exit 1; }
  local_size=$(wc -c < "$path" | tr -d ' ')
  published_size=$(wc -c < "$tmp" | tr -d ' ')
  local_sha=$(sha256sum "$path" | awk '{print $1}')
  published_sha=$(sha256sum "$tmp" | awk '{print $1}')
  [[ "$local_size" == "$published_size" && "$local_sha" == "$published_sha" ]] || {
    echo "Published artifact mismatch: $path" >&2; exit 1;
  }
  printf 'MATCH %s bytes=%s sha256=%s\n' "$path" "$local_size" "$local_sha"
done
printf 'PUBLICATION OK: origin/selfbuilt, local HEAD and requested committed artifacts match %s.\n' "$expected"
