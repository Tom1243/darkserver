#!/usr/bin/env bash
# Switch the GDR announcements and the server notice/string-pool overlay.
set -euo pipefail
[[ $# == 2 && ( $1 == install-english || $1 == restore-default ) ]] || {
    echo "Usage: $0 install-english|restore-default /path/to/data/language" >&2; exit 2;
}
package=$(cd -- "$(dirname -- "$0")/English" && pwd)
cd -- "$2"
die() { echo "$*" >&2; exit 1; }
exec 9<.
flock -x 9
[[ ! -L Default && -f gdr-lair.txt ]] || die "Invalid Default folder or missing active GDR resource."
files=(gdr-lair.txt notices.tsv)
for file in "${files[@]}"; do
    backup=Default/$file
    [[ -f $package/$file && ! -L $file && ! -L $backup && ! -L $backup.absent ]] || die "Invalid language path: $file"
    for path in "$file" "$backup" "$backup.absent"; do
        [[ ! -e $path || -f $path ]] || die "Expected a regular file: $path"
    done
    if [[ -e $backup || -e $backup.absent ]]; then
        [[ ! -e $backup || ! -e $backup.absent ]] || die "Conflicting Default records for $file"
        # The published source patch installed the same notices without literal aliases.
        # Recognize that exact release only when its Default backup already exists.
        if [[ $file == notices.tsv && -f $file ]] &&
           [[ $(sha256sum "$file") == 'd239a86a25b6506f57c83489e98d03986542896b828d04012aad2dc12e66a4a3  notices.tsv' ]]; then
            continue
        fi
        if ! cmp -s "$file" "$package/$file" && ! cmp -s "$file" "$backup"; then
            [[ ! -e $file && -e $backup.absent ]] || die "Active $file was edited independently; compare it with Default."
        fi
    elif [[ $1 == restore-default ]]; then
        # An existing GDR-only installation has never touched notices.tsv.
        [[ $file == notices.tsv && -f Default/gdr-lair.txt ]] || die "No Default backup for $file"
    elif cmp -s "$file" "$package/$file"; then
        die "Already English without a Default backup for $file"
    fi
done

atomic_copy() {
    temp=$(mktemp "$(dirname "$2")/.language.XXXXXX")
    cp -p -- "$1" "$temp"
    mv -T -- "$temp" "$2"
}
temp=
trap '[[ -z $temp ]] || rm -f -- "$temp"' EXIT
if [[ $1 == install-english ]]; then
    mkdir -p Default
    for file in "${files[@]}"; do
        backup=Default/$file
        if [[ ! -e $backup && ! -e $backup.absent ]]; then
            if [[ -f $file ]]; then atomic_copy "$file" "$backup"; else touch "$backup.absent"; fi
        fi
        atomic_copy "$package/$file" "$file"
    done
else
    for file in "${files[@]}"; do
        if [[ -e Default/$file ]]; then atomic_copy "Default/$file" "$file"
        elif [[ -e Default/$file.absent ]]; then rm -f -- "$file"
        fi
    done
fi
echo "Selected $1. Restart gameserver and sharedserver to reload notices. Backups: $PWD/Default"
