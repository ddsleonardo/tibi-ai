#!/usr/bin/env bash
set -e

REPO="$(cd "$(dirname "$0")" && pwd)"
export PATH="$HOME/node/bin:$PATH"

source "$REPO/.venv/bin/activate"

# Start backend
uvicorn webui.backend.main:app --port 8000 --reload &
BACKEND_PID=$!

# Start frontend
cd "$REPO/webui/frontend"
bun run dev &
FRONTEND_PID=$!

cleanup() {
    kill $BACKEND_PID $FRONTEND_PID 2>/dev/null
    wait 2>/dev/null
}
trap cleanup EXIT INT TERM

echo "Backend:  http://localhost:8000"
echo "Frontend: http://localhost:5173"
echo "Press Ctrl-C to stop."
wait
