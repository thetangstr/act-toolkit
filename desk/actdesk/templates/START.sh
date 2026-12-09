#!/bin/sh
set -eu

: "${TOOLKIT:?Set TOOLKIT to the path of the exported toolkit}"
TOOLKIT=$(CDPATH= cd -- "$TOOLKIT" && pwd -P)
export PYTHONPATH="$TOOLKIT/desk"
exec python3 -B -m actdesk --settings "$(dirname "$0")/desk.json"
