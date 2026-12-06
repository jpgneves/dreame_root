#!/bin/bash
# Copies mova_local/ into addon/mova_local/ so the Supervisor, which builds only the add-on folder, gets the code.
# Run from the repository root. The copy is wiped and rebuilt each time; caches, tests and macOS metadata are left out.
set -euo pipefail

if [ ! -f repository.yaml ] || [ ! -f mova_local/__init__.py ] || [ ! -f addon/config.yaml ]; then
    echo "release.sh: run this from the repository root" >&2
    exit 1
fi

root=$(pwd -P)
dest="$root/addon/mova_local"
case "$dest" in
    "$root"/addon/mova_local) ;;
    *) echo "release.sh: refusing to touch $dest" >&2; exit 1 ;;
esac

export COPYFILE_DISABLE=1  # macOS: no ._* AppleDouble files in the copy
rm -rf "$dest"
mkdir -p "$dest"
rsync -r --exclude '__pycache__/' --exclude '*.pyc' --exclude '._*' --exclude '.DS_Store' --exclude 'tests/' \
    mova_local/ "$dest/"
echo "release.sh: copied mova_local/ to addon/mova_local/"
