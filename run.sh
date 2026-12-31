#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset PYTHONPATH PYTHONHOME

if [[ ! -f .venv/pyvenv.cfg || ! -x .venv/bin/python ]]; then
    echo "Virtual environment not found. Run ./setup.sh first." >&2
    exit 1
fi

echo "Starting the dashboard at http://127.0.0.1:8000 (press Ctrl+C to stop)."
exec .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
