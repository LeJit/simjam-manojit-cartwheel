#!/bin/sh
# No unpinned pip upgrades, automatic privilege escalation or system installs.
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)" || exit 1
cd "$ROOT" || exit 1
command -v pixi >/dev/null 2>&1 || {
    printf '%s\n' 'Install Pixi first: https://pixi.sh (tested: 0.81.0)' >&2
    exit 1
}
exec pixi install --locked
