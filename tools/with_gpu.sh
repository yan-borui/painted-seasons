#!/usr/bin/env bash
# Shared RTX 4090 admission lock for agents using the same remote account.
set -euo pipefail
if (( $# == 0 )); then echo "usage: with_gpu.sh COMMAND [ARGS...]" >&2; exit 2; fi
smi=$(command -v nvidia-smi || echo /usr/lib/wsl/lib/nvidia-smi)
mkdir -p "$HOME/.local/state"
exec 9>>"$HOME/.local/state/rtx4090.lock"
echo "Waiting for the RTX 4090 lock" >&2
flock -x 9
# Existing coursework launchers hold this lock across their GPU subprocesses.
# Join that queue too, including the gaps between two stages of a running job.
course_lock="$HOME/projects/video-inference-course/.course/gpu.lock"
if [[ -e "$course_lock" && ! "$course_lock" -ef "$HOME/.local/state/rtx4090.lock" ]]; then
  exec 8>>"$course_lock"
  flock -x 8
fi
while true; do
  pids=$("$smi" -i 0 --query-compute-apps=pid --format=csv,noheader,nounits)
  if [[ -z "$pids" ]]; then break; fi
  echo "Waiting for existing GPU work: $pids" >&2
  sleep 30
done
export CUDA_VISIBLE_DEVICES=0
exec "$@"
