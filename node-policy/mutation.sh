#!/usr/bin/env bash
set -euo pipefail

actions=$1
work=$2
config=$3
# Read only the caller's checked-in scope and command; reporting policy belongs here.
git --literal-pathspecs ls-files --error-unmatch -- "$config" >/dev/null
[[ -f "$config" && ! -L "$config" ]] || { echo 'Expected a tracked Stryker JSON file.' >&2; exit 1; }
node --input-type=commonjs - "$config" "$work/stryker.json" <<'JS'
const fs = require('node:fs');
const [input, output] = process.argv.slice(2);
const { mutate, commandRunner } = JSON.parse(fs.readFileSync(input, 'utf8'));
const command = commandRunner?.command;
if (!Array.isArray(mutate) || !mutate.length || !mutate.every(path => typeof path === 'string' && path.trim()) ||
    typeof command !== 'string' || !command.trim()) {
  throw new Error('Set mutate to a nonempty list and commandRunner.command to the test command.');
}
fs.writeFileSync(output, JSON.stringify({
  mutate, commandRunner: { command }, testRunner: 'command', inPlace: true,
  reporters: ['clear-text'], allowConsoleColors: false,
}));
JS
npm ci --prefix "$actions/node-policy/stryker" --ignore-scripts --include=dev --no-audit --no-fund
rc=0
"$actions/node-policy/stryker/node_modules/.bin/stryker" run "$work/stryker.json" | tee "$work/stryker.log" || rc=$?
{
  echo '### Stryker mutation score (report only)'
  if (( rc )); then
    printf 'No score: mutation testing exited with status %s. See the job log.\n' "$rc"
  else
    echo '```text'
    awk '/^-+\|/{table=1} table && /\|/' "$work/stryker.log"
    echo '```'
  fi
} >> "$GITHUB_STEP_SUMMARY"
exit "$rc"
