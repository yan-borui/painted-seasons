#!/usr/bin/env bash
# Start from the prepared experiment checkout under the shared GPU lock.
set -euo pipefail
root=experiments/chordedit_runs
run() {
  .venv/bin/python tools/generate_seasons.py --upstream ChordEdit --model-root sd-turbo --output "$root/$1" "${@:2}"
}
run baseline
slow=$(.venv/bin/python - "$root" <<'PY'
import json, sys
from pathlib import Path
times=[m["seconds"] for f in Path(sys.argv[1]).glob("baseline/*/*/generation.json") for m in json.loads(f.read_text())["measurements"].values()]
print(int(max(times)>30))
PY
)
run early --scene bridge --t-start .85 --step-scale .8
run late --scene bridge --t-start .95 --step-scale 1.2
if [[ "$slow" == 0 ]]; then
  run scaled --scene bridge --step-scale 1.2
  run seed --scene bridge --seed 73
fi
