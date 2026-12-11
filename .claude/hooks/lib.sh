#!/usr/bin/env bash

FAILURE_PATTERN='(fail|error|✗|×|expected|received|panic|assert|violat)'
CONDENSED_LINES=80

condense() {
  local output="$1"
  local failures
  failures="$( { grep -i -E -A 4 "$FAILURE_PATTERN" <<<"$output" || true; } | head -n "$CONDENSED_LINES")"
  if [[ -n "$failures" ]]; then
    printf '%s\n' "$failures"
  else
    tail -n "$CONDENSED_LINES" <<<"$output"
  fi
}
