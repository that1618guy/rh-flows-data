#!/usr/bin/env bash
# quiet.sh NAME COMMAND...  Runs COMMAND with all of its output going to $LOGS/NAME.txt, which the workflow publishes
# to the private store (logs/<run>/). This repo's workflow logs are public, so they get one line: ok, or failed.
set -uo pipefail
name=$1; shift
LOGS=${LOGS:-${RUNNER_TEMP:-/tmp}/logs}; mkdir -p "$LOGS"
"$@" >> "$LOGS/$name.txt" 2>&1
rc=$?
if [ $rc -eq 0 ]; then echo "$name: ok"; else echo "::warning title=$name::failed (exit $rc); the output is in the private store, logs/${RUN_TAG:-run}/$name.txt"; fi
exit $rc
