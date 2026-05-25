#!/bin/bash
set -e

echo "Starting vite preview on port 3100..."
npx vite preview --port 3100 --host 0.0.0.0 &
VITE_PID=$!

# Wait for vite preview to be ready
for i in $(seq 1 15); do
  if curl -sf http://localhost:3100 > /dev/null 2>&1; then
    echo "Vite preview ready."
    break
  fi
  echo "Waiting for vite preview... ($i/15)"
  sleep 2
done

echo "Launching Puppeteer renderer..."
exec node src/renderer.js
