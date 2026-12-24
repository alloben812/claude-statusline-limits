#!/bin/bash
# Loaded from the root checkout even when the event cwd is a linked worktree.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
case "$1" in
  start) exec bash "$here/session-start-harness.sh" ;;
  guard)
    work="$(git rev-parse --show-toplevel)" || exit 2
    for file in .codex/hooks.json .claude/harness-kit/{VERSION,manifest,flags}; do
      cmp -s "$here/../../../$file" "$work/$file" || {
        echo "harness: incompatible checkouts, protection unverified" >&2
        exit 2
      }
    done
    python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv.pop(1)); from guard import main; sys.exit(0 if main() is True else 2)' \
      "$here/../../harness-kit/runtime" codex || { echo "harness: guard unavailable" >&2; exit 2; } ;;
  *) exit 2 ;;
esac
