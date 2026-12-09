#!/usr/bin/env bash
# A test assistant books at a made-up tire shop through the ACT desk, all on this computer.
# Needs Bash and Python 3.11 or later, plus Git with --desk-repo. No keys, no accounts, no network:
# nothing leaves 127.0.0.1. It uses the desk bundled in desk/ unless --desk-repo names a desk repository.
set -euo pipefail

usage() {
  echo 'Usage: scripts/demo.sh [--desk-repo PATH]' >&2
  echo '  --desk-repo PATH  use the pinned commit of a desk repository instead of the bundled desk/' >&2
  exit 2
}

desk_repo=
while (( $# )); do
  case "$1" in
    --desk-repo)
      [[ $# -ge 2 && -n "$2" && -z "$desk_repo" ]] || usage
      desk_repo=$2
      shift 2
      ;;
    *) usage ;;
  esac
done

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
pin=$(sed -n 's/^pinned_desk_commit=\([0-9a-f]\{40\}\)$/\1/p' "$here/export-toolkit.sh")
[[ -n "$pin" ]] || { echo 'scripts/export-toolkit.sh pins no desk commit.' >&2; exit 1; }

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || {
  echo 'The demo needs Python 3.11 or later as python3.' >&2
  exit 1
}

work=$(mktemp -d "${TMPDIR:-/tmp}/act-demo.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

# The same layout a business workspace gets: the desk under ./toolkit/desk.
mkdir -p "$work/toolkit/desk" "$work/shop"

if [[ -z "$desk_repo" ]]; then
  bundled="$here/../desk"
  if [[ ! -d "$bundled/actdesk" || ! -f "$bundled/COMMIT" ]]; then
    echo 'No bundled desk in desk/. Use a clone of the desk repository instead:' >&2
    echo '  scripts/demo.sh --desk-repo PATH' >&2
    exit 1
  fi
  bundled_commit=$(tr -d '[:space:]' < "$bundled/COMMIT")
  if [[ "$bundled_commit" != "$pin" ]]; then
    echo "desk/ holds desk commit $bundled_commit, but this toolkit pins $pin." >&2
    echo 'Restore desk/ from this repository (git checkout -- desk), or use scripts/demo.sh --desk-repo PATH.' >&2
    exit 1
  fi
  cp -R "$bundled/actdesk" "$work/toolkit/desk/actdesk"
else
  if ! git -C "$desk_repo" rev-parse --git-dir >/dev/null 2>&1; then
    echo "$desk_repo is not a git repository. Point --desk-repo at a clone of the desk repository." >&2
    exit 1
  fi
  if ! git -C "$desk_repo" cat-file -e "${pin}^{commit}" 2>/dev/null; then
    echo "$desk_repo does not have the pinned desk commit $pin. Run git fetch there, then try again." >&2
    exit 1
  fi
  git -C "$desk_repo" archive --format=tar "$pin" -- actdesk/ | tar -x -f - -C "$work/toolkit/desk"
fi

python3 -B "$here/demo.py" --toolkit "$work/toolkit" --workspace "$work/shop"
