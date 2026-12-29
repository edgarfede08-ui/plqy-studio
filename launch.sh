#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PLQY_PYTHON:-.venv/bin/python}"
if [ ! -x "$PYTHON" ] && [ -x "../Organizador/.venv/bin/python" ]; then
  PYTHON="../Organizador/.venv/bin/python"
fi
if [ ! -x "$PYTHON" ]; then
  echo 'Create .venv and install requirements.txt; see PUBLICATION.md.' >&2
  exit 1
fi
exec "$PYTHON" app.py "$@"
