#!/usr/bin/env bash
# Builds every site on GitHub Pages into one folder: bash .github/pages/build.sh _site
# Needs node, and python3 with pymupdf and pillow.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)

# site FOLDER NAME [vite options]: published at /geha/NAME/
site() {
  local folder=$1 name=$2
  shift 2
  (cd "$root/$folder" && npm ci && npx tsc -b && npx vite build --base="/geha/$name/" --outDir "$out/$name" --emptyOutDir "$@")
}

VITE_STATIC_DEMO=true site document_ingestion_workflow/ui document-ingestion
site table_reviewer/agent_ui enrollment-agent --mode fixed # plays the recorded chats, no server
site lean_simulator simulator
site crawl_dir/stats_app corpus --mode site # reads crawl_dir/stats_app/saved, no server
cp -R "$root/crawl_dir/stats_app/saved" "$out/corpus/saved"
python3 "$root/crawl_dir/src/site_files.py" "$out/corpus/saved"
cp "$root/.github/pages/index.html" "$out/index.html"
