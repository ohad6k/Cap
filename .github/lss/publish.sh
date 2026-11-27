#!/usr/bin/env bash
# Commits the job's results (reports, logs, screenshots as JPEG) to a
# throwaway branch, since artifact downloads do not reach the reader.
set -uo pipefail
os="$1"
src="$RUNNER_TEMP/realapp"
dest="$RUNNER_TEMP/publish/$os"
mkdir -p "$dest"
[[ -d "$src" ]] || { echo "no results"; exit 0; }
cd "$src"
find . -type f \( -name "*.json" -o -name "*.jsonl" -o -name "*.csv" -o -name "*.log" -o -name "*.txt" -o -name "*.png" \) -not -path "*/thumbnail-cache/*" | while read -r file; do
  case "$file" in
    */recordings/*|*.m4s|*.mp4) continue ;;
  esac
  mkdir -p "$dest/$(dirname "$file")"
  if [[ "$file" == *.png ]]; then
    ffmpeg -nostdin -loglevel error -y -i "$file" -q:v 5 "$dest/${file%.png}.jpg" || cp "$file" "$dest/$file"
  elif [[ $(wc -c < "$file") -gt 3000000 ]]; then
    gzip -c "$file" > "$dest/$file.gz"
  else
    cp "$file" "$dest/$file"
  fi
done
cd "$RUNNER_TEMP/publish"
git init -q
git checkout -q -b results
git add -A
git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
  commit -q -m "chore: low storage safest results ($os)"
branch="media/lsr2-$os-${GITHUB_SHA::10}-$GITHUB_RUN_ATTEMPT"
git push -q "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" "HEAD:refs/heads/$branch" && echo "published $branch"
