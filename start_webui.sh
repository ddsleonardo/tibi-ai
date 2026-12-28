#!/usr/bin/env bash
# Start both halves of the web UI: the FastAPI backend and the Vite dev server.
# Ctrl-C stops both.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
cd "$REPO"

# bun is often installed outside the default PATH.
export PATH="$HOME/node/bin:$PATH"

command -v uv  >/dev/null || { echo "uv not found — https://docs.astral.sh/uv/"; exit 1; }
command -v bun >/dev/null || { echo "bun not found — https://bun.sh/"; exit 1; }

# First run on a fresh clone.
[ -d frontend/node_modules ] || (cd frontend && bun install --frozen-lockfile)

uv run --extra webui tibiai serve --reload &
BACKEND_PID=$!

(cd "$REPO/frontend" && bun run dev) &
FRONTEND_PID=$!

cleanup() {
    kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
    wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Backend:  http://localhost:8000"
echo "Frontend: http://localhost:5173"
echo "Press Ctrl-C to stop."
wait
