#!/usr/bin/env bash
set -euo pipefail

# The desk commit this toolkit version is tested with.
pinned_desk_commit=7b3bafc9faf9ac193f06e9fb3fbd28049abc19dd

usage() {
  echo 'Usage: scripts/export-toolkit.sh [--desk-repo PATH [--desk-commit SHA]] DEST' >&2
  echo '  Without --desk-repo, the export uses the desk bundled in desk/.' >&2
  exit 1
}

destination=
desk_repo=
desk_revision=
while (( $# )); do
  case "$1" in
    --desk-repo)
      [[ $# -ge 2 && -n "$2" && -z "$desk_repo" ]] || usage
      desk_repo=$2
      shift 2
      ;;
    --desk-commit)
      [[ $# -ge 2 && -n "$2" && -z "$desk_revision" ]] || usage
      desk_revision=$2
      shift 2
      ;;
    -*) usage ;;
    *)
      [[ -n "$1" && -z "$destination" ]] || usage
      destination=$1
      shift
      ;;
  esac
done
[[ -n "$desk_repo" || -z "$desk_revision" ]] || usage
desk_revision=${desk_revision:-$pinned_desk_commit}
[[ -n "$destination" && "$desk_revision" =~ ^[[:xdigit:]]{4,64}$ ]] || usage

repository=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
toolkit="$repository/toolkit"
commit=$(git -C "$repository" rev-parse HEAD)
bundled="$repository/desk"
if [[ -n "$desk_repo" ]]; then
  desk_commit=$(git -C "$desk_repo" rev-parse --verify --quiet "${desk_revision}^{commit}") || {
    echo "Desk commit $desk_revision is not in $desk_repo." >&2
    exit 1
  }
else
  desk_commit=$(tr -d '[:space:]' < "$bundled/COMMIT" 2>/dev/null) && [[ -d "$bundled/actdesk" ]] || {
    echo 'No bundled desk in desk/. Use --desk-repo PATH.' >&2
    exit 1
  }
  [[ "$desk_commit" == "$pinned_desk_commit" ]] || {
    echo "desk/ holds desk commit $desk_commit, but this toolkit pins $pinned_desk_commit." >&2
    exit 1
  }
fi

mkdir -p -- "$destination"
destination=$(cd -- "$destination" && pwd -P)
case "$destination/" in
  "$toolkit/"*)
    echo 'The export destination must be outside toolkit/.' >&2
    exit 1
    ;;
esac

exported="$destination/agents-welcomed"
if ! mkdir -- "$exported"; then
  exit 1
fi
trap 'rm -rf -- "$exported"' EXIT

rsync -a --exclude node_modules --exclude __pycache__ -- "$toolkit/" "$exported/"
# START.md links the desk at ../desk/, where it is in this repository; in the export the desk is beside it.
node --input-type=module - "$exported/START.md" <<'NODE'
import { readFileSync, writeFileSync } from 'node:fs';

const [, , path] = process.argv;
writeFileSync(path, readFileSync(path, 'utf8').replaceAll('](../desk/', '](desk/'));
NODE
cp -- "$repository/LICENSE" "$exported/LICENSE"
node --input-type=module - "$repository/README.md" "$exported/README.md" <<'NODE'
import { readFileSync, writeFileSync } from 'node:fs';

// Links into toolkit/ move to the export root; any other relative link is not shipped, so only its text stays.
// An image paragraph from outside toolkit/ is not shipped either, so it goes.
const [, , source, target] = process.argv;
const text = readFileSync(source, 'utf8').replace(/^!\[[^\]]*\]\((?!toolkit\/)[^)\s]+\)\n\n/gm, '').replace(/\[([^\]]*)\]\(([^)\s]+)\)/g, (link, label, path) => {
  if (/^([a-z][a-z0-9+.-]*:|#)/i.test(path)) return link;
  return path.startsWith('toolkit/') ? `[${label}](${path.slice('toolkit/'.length)})` : label;
});
writeFileSync(target, text, { flag: 'wx' });
NODE
mkdir -- "$exported/desk"
if [[ -n "$desk_repo" ]]; then
  git -C "$desk_repo" archive --format=tar "$desk_commit" -- actdesk/ LICENSE \
    | tar -x -f - -C "$exported/desk" --exclude 'actdesk/tests/test_*_live.py'
else
  rsync -a --exclude __pycache__ --exclude 'test_*_live.py' -- "$bundled/actdesk/" "$exported/desk/actdesk/"
  cp -- "$bundled/LICENSE" "$exported/desk/LICENSE"
fi

guide="$exported/desk/actdesk/adapters/easy_appointments.md"
if [[ -f "$guide" ]]; then
  cp -- "$repository/scripts/export-easy-appointments-guide.md" "$guide"
fi

node --input-type=module - "$exported" "$commit" "$desk_commit" <<'NODE'
import { execFileSync } from 'node:child_process';
import { closeSync, openSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join, relative } from 'node:path';

const [, , directory, commit, deskCommit] = process.argv;
const version = readFileSync(join(directory, 'VERSION'), 'utf8').trim();
const paths = readdirSync(directory, { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile())
  .map((entry) => relative(directory, join(entry.parentPath, entry.name)))
  .filter((path) => path !== 'EXPORT.json')
  .sort();

const files = Object.fromEntries(paths.map((path) => {
  const fd = openSync(join(directory, path), 'r');
  try {
    const output = execFileSync('shasum', ['-a', '256'], { stdio: [fd, 'pipe', 'inherit'], encoding: 'utf8' });
    return [path, output.split(' ')[0]];
  } finally {
    closeSync(fd);
  }
}));
writeFileSync(join(directory, 'EXPORT.json'), `${JSON.stringify({ commit, desk_commit: deskCommit, version, files }, null, 2)}\n`, { flag: 'wx' });
NODE
trap - EXIT
