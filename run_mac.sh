#!/usr/bin/env bash
# Arranca o servidor em modo SIMULADOR (Mac/Linux). Uso:
#   ./run_mac.sh          -> servidor
#   ./run_mac.sh test     -> testes automáticos
set -euo pipefail
cd "$(dirname "$0")"

[ -d .venv ] || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt

if [ "${1:-}" = "test" ]; then
  exec python test_server.py
fi

export BROKER="${BROKER:-mock}"
export DRY_RUN="${DRY_RUN:-true}"
export ALLOWED_SYMBOLS="${ALLOWED_SYMBOLS:-USTEC}"

if [ -z "${API_TOKEN:-}" ]; then
  [ -f .api_token ] || python -c 'import secrets; print(secrets.token_urlsafe(32))' > .api_token
  API_TOKEN="$(cat .api_token)"
fi
export API_TOKEN
exec python execution_server.py
