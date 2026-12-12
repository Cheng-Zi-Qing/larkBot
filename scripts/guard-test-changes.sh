#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

base="${1:?usage: guard-test-changes.sh <base-ref>}"

ASSERTION='expect\(|assert|t\.(Error|Fatal)|require\.|should\.|toBe|toEqual|toThrow|toMatch'
TEST_PATHS=(':(glob)**/*.test.*' ':(glob)**/*.spec.*' ':(glob)**/*_test.go' ':(glob)**/*_test.py' ':(glob)**/test_*.py' ':(glob)tests/**')
SNAPSHOT_PATHS=(':(glob)**/__snapshots__/**' ':(glob)**/*.snap' ':(glob)**/*.golden' ':(glob)**/testdata/**')

removed="$(git diff --unified=0 --diff-filter=MD "$base"...HEAD -- "${TEST_PATHS[@]}" \
  | { grep -E '^-[^-]' || true; } | { grep -E "$ASSERTION" || true; })"
snapshots="$(git diff --name-only --diff-filter=MD "$base"...HEAD -- "${SNAPSHOT_PATHS[@]}")"

[[ -z "$removed" && -z "$snapshots" ]] && exit 0

if git log --format=%B "$base"..HEAD | grep -E '^Spec-Change: .+' >/dev/null; then
  exit 0
fi

{
  echo "Existing assertions or snapshots changed, but no commit declares a requirement change."
  echo "If the requirement really changed, add a trailer to the commit: Spec-Change: <what changed and who agreed>"
  [[ -n "$removed" ]] && printf '\nRemoved or changed assertions:\n%s\n' "$removed"
  [[ -n "$snapshots" ]] && printf '\nChanged snapshots:\n%s\n' "$snapshots"
} >&2
exit 1
