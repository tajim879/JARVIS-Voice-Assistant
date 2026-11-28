#!/usr/bin/env sh
python3 -m pip install --quiet cryptography
exec python3 "$(dirname "$0")/main.py" "$@"
