#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/lib.sh"

project="${CLAUDE_PROJECT_DIR:-$PWD}"
fast_check="$project/.claude/hooks/fast-check"
file="$(jq -r '.tool_input.file_path // empty')"

[[ -n "$file" ]] || exit 0

if [[ ! -x "$fast_check" ]]; then
  echo "No executable .claude/hooks/fast-check in $project; edits are not being checked." >&2
  exit 1
fi

if output="$(cd "$project" && "$fast_check" "$file" 2>&1)"; then
  exit 0
fi

printf 'Fast check failed after editing %s.\nFix the cause in the code. Do not suppress the rule or change an existing test.\n\n%s\n' \
  "$file" "$(condense "$output")" >&2
exit 2
