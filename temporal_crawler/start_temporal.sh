#!/usr/bin/env bash
# GEHA's own Temporal server: 127.0.0.1:7253, web page http://127.0.0.1:8253, history in output/temporal.db.
# The united project has a separate server on 7243 and 8243, so both can run at the same time.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$DIR/src/bin/temporal"
[ -x "$BIN" ] || BIN="$(command -v temporal)" || { echo "Install the Temporal CLI first: https://docs.temporal.io/cli" >&2; exit 1; }
mkdir -p "$DIR/output"
exec "$BIN" server start-dev --ip 127.0.0.1 --port 7253 --ui-port 8253 --db-filename "$DIR/output/temporal.db" "$@"
