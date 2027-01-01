#!/usr/bin/env bash
# No broad package globs. Only these regular source files enter the staging tree.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
pkg=jetson_physiology
unit=maez-jetson-physiology.service

copy_source() {
    [[ -f "$1" && ! -L "$1" ]] || { echo "Expected regular source: $1" >&2; exit 2; }
    install -m 644 -- "$1" "$2"
}

stage_source() {
    mkdir -- "$1/$pkg"
    for name in __init__ daemon sensors learner store aurora_witness publisher innovation_filter experiment; do
        copy_source "$here/$pkg/$name.py" "$1/$pkg/$name.py"
    done
    copy_source "$here/../../core/plastic/placenta_lifelong_core.py" "$1/$pkg/placenta_lifelong_core.py"
    copy_source "$here/../../core/body/jetson_physiology.py" "$1/$pkg/wire.py"
    copy_source "$here/$unit" "$1/$unit"
}

if [[ $# == 2 && $1 == --stage-only ]]; then
    [[ -d "$2" && ! -e "$2/$unit" && ! -L "$2/$unit" ]]
    stage_source "$2"
    exit
fi
[[ $# == 0 ]] || { echo "usage: deploy.sh [--stage-only EMPTY_DIRECTORY]" >&2; exit 2; }
target="${MAEZ_JETSON_SSH:-rohit@192.168.1.113}"
[[ "$target" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]] || exit 2
stage=$(mktemp -d)
trap 'find "$stage" -depth -delete' EXIT
stage_source "$stage"
rsync -rv --checksum -- "$stage/" "$target:maez-jetson-physiology/"
