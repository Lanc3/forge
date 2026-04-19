#!/usr/bin/env bash
# Expansion Agentic Harness — start backend and Electron UI on macOS/Linux
set -e

echo "Starting Expansion Agentic Harness backend on http://127.0.0.1:8790 ..."
uvicorn api.main:app --host 127.0.0.1 --port 8790 --reload &
BACKEND_PID=$!

trap "kill $BACKEND_PID 2>/dev/null" EXIT

sleep 3

echo "Starting Expansion Agentic Harness UI ..."
cd electron
npm run dev
