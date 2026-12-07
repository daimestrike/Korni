#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "${ROOT_DIR}"

if [[ ! -x "${ROOT_DIR}/.venv/bin/python" ]]; then
  echo "Первый запуск: устанавливаю окружение Archivision..."
  chmod +x "${ROOT_DIR}/setup.sh" "${ROOT_DIR}/archivist"
  "${ROOT_DIR}/setup.sh"
fi

exec "${ROOT_DIR}/archivist" ui
