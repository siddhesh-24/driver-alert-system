#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset PYTHONPATH PYTHONHOME

if [[ ! -e .venv ]]; then
    if ! command -v python3.12 >/dev/null 2>&1; then
        echo "Python 3.12 is required. Install it and run this script again." >&2
        exit 1
    fi
    python3.12 -m venv .venv
elif [[ ! -f .venv/pyvenv.cfg || ! -x .venv/bin/python ]]; then
    echo ".venv exists but is not a usable virtual environment. Check it before continuing." >&2
    exit 1
fi

if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
    echo ".venv must use Python 3.12. Create a Python 3.12 environment and try again." >&2
    exit 1
fi

.venv/bin/python -m pip install -r requirements.txt
echo "Setup complete. Run ./run.sh to start the dashboard."
