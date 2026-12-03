#!/usr/bin/env bash
# Usage: ./run.sh [port] [admin-token]
exec /usr/bin/python3 "$(dirname "$0")/app.py" "${1:-8099}" "${2:?admin token required}"
