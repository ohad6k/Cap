#!/usr/bin/env bash
# Usage: run-cpu.sh <roomy dir> <out dir> <head cap> <base cap>
set -uo pipefail
roomy=$1 out=$2 head=$3 base=$4
py=${PY:-python3}
mkdir -p "$out" "$roomy"
ext=""; case "$head" in *.exe) ext=".exe" ;; esac
ctl="${base%$ext}-ctl$ext"
cp "$base" "$ctl"
bin_for() { case $1 in head) echo "$head" ;; base) echo "$base" ;; ctl) echo "$ctl" ;; esac; }
d() { "$py" .github/cli-disk/drive.py --volume "$roomy" --out "$out" "$@" 2>&1 | tee -a "$out/drive.log"; }
orders=("head base ctl" "base ctl head" "ctl head base" "head ctl base" "base head ctl" "ctl base head")
for m in studio instant; do
  for round in 0 1 2 3 4 5; do
    for ref in ${orders[$round]}; do
      sleep 3
      d --cap "$(bin_for $ref)" --ref $ref --mode $m --tag cpu-$m-$ref-$round --duration 30
    done
  done
done
grep '^SUMMARY ' "$out/drive.log" > "$out/summary.txt" || true
