#!/usr/bin/env bash
# Usage: language.sh install-english|restore-default /path/to/active/language
set -euo pipefail
[[ $# == 2 && ( $1 == install-english || $1 == restore-default ) ]] || {
    echo "Usage: $0 install-english|restore-default /path/to/data/language" >&2; exit 2;
}
package=$(cd -- "$(dirname -- "$0")" && pwd)
cd -- "$2"
active=gdr-lair.txt
backup=Default/$active
english=$package/English/$active
die() { echo "$*" >&2; exit 1; }
[[ -f $active && ! -L $active && ! -L Default && ! -L $backup ]] || die "Expected a regular active language file and backup path."
# Serialize switches without a stale lock file after an interrupted process.
exec 9<.
flock -x 9
if [[ $1 == install-english ]]; then
    [[ -f $english ]] || die "Missing English language package."
    if [[ ! -e $backup ]]; then
        cmp -s "$english" "$active" && die "Already English without a Default backup. Supply the original before installing."
        mkdir -p Default
        temp=$(mktemp Default/.original.XXXXXX)
        trap 'rm -f -- "$temp"' EXIT
        cp -p -- "$active" "$temp"
        mv -T -- "$temp" "$backup"
    fi
    source=$english
else
    [[ -f $backup ]] || die "No Default backup found."
    source=$backup
fi
if cmp -s "$active" "$source"; then echo "Already selected."; exit 0; fi
cmp -s "$active" "$english" || cmp -s "$active" "$backup" || die "Active text was edited independently; compare it with Default before switching."
temp=$(mktemp .language.XXXXXX)
trap 'rm -f -- "$temp"' EXIT
cp -- "$source" "$temp"
chmod --reference="$active" "$temp"
mv -T -- "$temp" "$active"
echo "Selected $1. Original retained at $PWD/$backup."
