#!/usr/bin/env bash
# Usage: run.sh <small volume> <roomy dir> <out dir> <head cap> <base cap>
set -uo pipefail
vol=$1 roomy=$2 out=$3 head=$4 base=$5
py=${PY:-python3}
mkdir -p "$out" "$roomy"
bin_for() { if [ "$1" = head ]; then echo "$head"; else echo "$base"; fi; }
d() { "$py" .github/cli-disk/drive.py "$@" 2>&1 | tee -a "$out/drive.log"; }
"$head" --version; "$base" --version
"$head" targets screens --json
for m in studio instant; do
  for ref in head base; do
    echo "::group::nearly $m $ref"
    d --volume "$vol" --out "$out" --cap "$(bin_for $ref)" --ref $ref --mode $m --tag nearly-$m-$ref --start-free-mib 400 --duration 30
    echo "::endgroup::"
  done
  for ref in head base; do
    echo "::group::full $m $ref"
    d --volume "$vol" --out "$out" --cap "$(bin_for $ref)" --ref $ref --mode $m --tag full-$m-$ref --start-free-mib 1000 --duration ${FULL_SECS:-240}
    echo "::endgroup::"
  done
  for order in "head base" "base head" "head base"; do
    for ref in $order; do
      echo "::group::roomy $m $ref"
      d --volume "$roomy" --out "$out" --cap "$(bin_for $ref)" --ref $ref --mode $m --tag roomy-$m-$ref-$RANDOM --duration 30
      echo "::endgroup::"
    done
  done
done
echo "::group::detached studio head"
d --volume "$vol" --out "$out" --cap "$head" --ref head --mode studio --tag detach-studio-head --start-free-mib 1000 --duration 240 --detach
echo "::endgroup::"
grep '^SUMMARY ' "$out/drive.log" > "$out/summary.txt" || true
cat "$out/summary.txt"
