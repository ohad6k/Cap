#!/usr/bin/env bash
# Usage: run-bench.sh <1 GiB volume> <out dir> <head cap> <base cap>
set -uo pipefail
vol=$1 out=$2 head=$3 base=$4
py=${PY:-python3}
mkdir -p "$out"
d() { "$py" .github/cli-disk/drive.py --volume "$vol" --out "$out" "$@" 2>&1 | tee -a "$out/drive.log"; }
br="--video-bitrate 28"
"$head" --version
d --cap "$head" --ref head --mode studio --tag s250-head --start-free-mib 250 --duration 90 --post "$br"
d --cap "$base" --ref base --mode studio --tag s250-base-rechead --start-free-mib 250 --duration 90 --post "$br" --recover-cap "$head"
d --cap "$base" --ref base --mode studio --tag s250-base-recbase --start-free-mib 250 --duration 90 --post "$br" --recover-cap "$base"
d --cap "$head" --ref head --mode instant --tag i250-head --start-free-mib 250 --duration 90
d --cap "$base" --ref base --mode instant --tag i250-base-rechead --start-free-mib 250 --duration 300 --recover-cap "$head"
for order in "head base" "base head"; do
  for ref in $order; do
    bin=$head; [ "$ref" = base ] && bin=$base
    d --cap "$bin" --ref $ref --mode studio --tag ctl20-$ref-$RANDOM --duration 20 --post "$br"
  done
done
d --cap "$head" --ref head --mode studio --tag smax-head --duration 300 --post "$br"
d --cap "$base" --ref base --mode studio --tag smax-base-rechead --duration 300 --post "$br" --recover-cap "$head"
d --cap "$head" --ref head --mode instant --tag imax-head --duration 300
d --cap "$head" --ref head --mode studio --tag smax-head-detach --duration 300 --post "$br" --detach
grep '^SUMMARY ' "$out/drive.log" > "$out/summary.txt" || true
