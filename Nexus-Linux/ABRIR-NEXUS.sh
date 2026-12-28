#!/bin/sh
# Lançador direto do Nexus Pulse para Linux.
# Usa o interpretador da .venv do projeto quando existe; caso contrário python3.
# Aceita os mesmos argumentos da aplicação (ex.: --diagnostico --saida ficheiro).
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if [ -n "${NEXUS_PYTHON:-}" ]; then
    PYTHON=$NEXUS_PYTHON
elif [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/.venv/bin/python"
else
    PYTHON=python3
fi

exec "$PYTHON" "$SCRIPT_DIR/NexusPulse.pyw" "$@"
