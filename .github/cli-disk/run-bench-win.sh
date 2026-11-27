#!/usr/bin/env bash
# Usage: run-bench-win.sh <1 GiB volume> <roomy dir> <out dir> <head cap> <base cap>
set -uo pipefail
vol=$1 roomy=$2 out=$3 head=$4 base=$5
py=${PY:-python3}
mkdir -p "$out" "$roomy"
d() { "$py" .github/cli-disk/drive.py --out "$out" --export-args="$EXPORT_ARGS" "$@" 2>&1 | tee -a "$out/drive.log"; }
br="--video-bitrate 28"
"$head" --version
d --volume "$vol" --cap "$head" --ref head --mode studio --tag s250-head --start-free-mib 250 --duration 90 --post "$br"
d --volume "$vol" --cap "$head" --ref head --mode instant --tag i250-head --start-free-mib 250 --duration 90
d --volume "$vol" --cap "$base" --ref base --mode studio --tag s250-base --start-free-mib 250 --duration 90 --post "$br"
d --volume "$vol" --cap "$head" --ref head --mode studio --tag smax-head --duration 300 --post "$br"
d --volume "$vol" --cap "$base" --ref base --mode studio --tag smax-base --duration 300 --post "$br"
d --volume "$vol" --cap "$head" --ref head --mode instant --tag imax-head --duration 300
d --volume "$vol" --cap "$head" --ref head --mode studio --tag smax-head-detach --duration 300 --post "$br" --detach
for order in "head base" "base head"; do
  for ref in $order; do
    bin=$head; [ "$ref" = base ] && bin=$base
    d --volume "$roomy" --cap "$bin" --ref $ref --mode studio --tag ctl-$ref-$RANDOM --duration 20 --post "$br"
  done
done
grep '^SUMMARY ' "$out/drive.log" > "$out/summary.txt" || true
