#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/lib.sh"

project="${CLAUDE_PROJECT_DIR:-$PWD}"
input="$(cat)"

if git -C "$project" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
  && [[ -z "$(git -C "$project" status --porcelain)" ]]; then
  exit 0
fi

if output="$(cd "$project" && ./.claude/hooks/full-check 2>&1)"; then
  exit 0
fi

if [[ "$(jq -r '.stop_hook_active // false' <<<"$input")" == "true" ]]; then
  exit 0
fi

printf 'The full check fails, so the work is not done.\nFix it. If you cannot, stop and tell the user which check fails, where, and why.\n\n%s\n' \
  "$(condense "$output")" >&2
exit 2
