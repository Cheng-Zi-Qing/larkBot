#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

ASSERTION='expect\(|assert|t\.(Error|Fatal)|require\.|should\.|toBe|toEqual|toThrow|toMatch'
TEST_FILE='(\.test\.|\.spec\.|_test\.go$|_test\.py$|/test_[^/]*\.py$|/tests/)'
SNAPSHOT_FILE='(__snapshots__/|\.snap$|\.golden$|/testdata/|/golden/)'

ask() {
  jq -n --arg reason "$1" \
    '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "ask", permissionDecisionReason: $reason}}'
  exit 0
}

assertions_in() {
  { grep -E "$ASSERTION" || true; } | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//' | sort -u
}

input="$(cat)"
tool="$(jq -r '.tool_name // empty' <<<"$input")"
file="$(jq -r '.tool_input.file_path // empty' <<<"$input")"

[[ -n "$file" && -f "$file" ]] || exit 0

if [[ "$file" =~ $SNAPSHOT_FILE ]]; then
  ask "This changes an existing snapshot or golden file, which is recorded behavior. Approve only if the requirement changed, and commit it separately with a Spec-Change trailer."
fi

[[ "$file" =~ $TEST_FILE ]] || exit 0

case "$tool" in
  Edit)
    old="$(jq -r '.tool_input.old_string // ""' <<<"$input")"
    new="$(jq -r '.tool_input.new_string // ""' <<<"$input")"
    ;;
  MultiEdit)
    old="$(jq -r '[.tool_input.edits[].old_string] | join("\n")' <<<"$input")"
    new="$(jq -r '[.tool_input.edits[].new_string] | join("\n")' <<<"$input")"
    ;;
  Write)
    old="$(cat "$file")"
    new="$(jq -r '.tool_input.content // ""' <<<"$input")"
    ;;
  *)
    exit 0
    ;;
esac

removed="$(comm -23 <(assertions_in <<<"$old") <(assertions_in <<<"$new"))"
[[ -z "$removed" ]] && exit 0

ask "This edit removes or changes existing assertions in $file:
$removed

Tests are the spec. Changing them to make code pass hides a regression. Approve only if the requirement itself changed."
