#!/usr/bin/env bash
# Run pytest and surface the tail of a failure as check-run annotations.
# GitHub's bash shell runs with -e, so disable it around the pipeline and use
# PIPESTATUS to capture pytest's real exit code instead of tee's.
set +e
pytest "$@" 2>&1 | tee pytest.log
status=${PIPESTATUS[0]}
if [ "$status" -ne 0 ]; then
  # GitHub keeps the first ten annotations, so emit the end of the log.
  tail -n 12 pytest.log | while IFS= read -r line; do
    echo "::error title=pytest::$line"
  done
fi
exit "$status"
