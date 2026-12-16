#!/usr/bin/env bash
# Ishga tushirish: ./run.sh [parametrlar]   masalan: ./run.sh --connect --max-size 1280 --bit-rate 8M
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python"
[ -x "$PY" ] || PY=python3
exec "$PY" "$DIR/main.py" "$@"
