#!/usr/bin/env bash
set -uo pipefail
vol=$1 roomy=$2 out=$3 head=$4 base=$5
py=${PY:-python3}
mkdir -p "$out"
d() { "$py" .github/cli-disk/drive.py "$@" 2>&1 | tee -a "$out/drive.log"; }
d --volume "$vol" --out "$out" --cap "$head" --ref head --mode studio --tag dbg-150-head --start-free-mib 700 --duration 150 --pre "--log-level debug" --post "--video-bitrate 200"
d --volume "$vol" --out "$out" --cap "$head" --ref head --mode studio --tag dbg-600-head --start-free-mib 700 --duration 600 --pre "--log-level debug" --post "--video-bitrate 200"
d --volume "$vol" --out "$out" --cap "$head" --ref head --mode instant --tag dbg-instant-600-head --start-free-mib 560 --duration 600 --pre "--log-level debug"
d --volume "$vol" --out "$out" --cap "$base" --ref base --mode studio --tag fill-studio-base --start-free-mib 700 --duration 300 --post "--video-bitrate 400"
d --volume "$vol" --out "$out" --cap "$head" --ref head --mode studio --tag fill-studio-head --start-free-mib 700 --duration 300 --post "--video-bitrate 400"
grep '^SUMMARY ' "$out/drive.log" > "$out/summary.txt" || true
