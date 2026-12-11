#!/bin/sh
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)" || exit 1
cd "$ROOT" || exit 1
exec pixi run --locked build
