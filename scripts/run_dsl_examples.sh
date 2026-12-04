#!/usr/bin/env bash
set -euo pipefail

URL="${DECISION_API_URL:-http://127.0.0.1:8000}"

for de_file in examples/dsl/*.de; do
  base="${de_file%.de}"
  input_file="${base}.input.json"
  echo ""
  echo ">>> Running ${de_file} (input: ${input_file})"
  uv run --extra dev de --url "${URL}" run "${de_file}" --input "${input_file}"
done
