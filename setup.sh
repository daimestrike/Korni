#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ROOT_DIR}"

echo "==> Создаю виртуальное окружение .venv..."
python3 -m venv .venv

echo "==> Устанавливаю зависимости (google-genai, pydantic, rich, Pillow)..."
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt

echo "==> Компилирую быстрый macOS PDF-рендерер (Swift PDFKit)..."
PYTHONPATH=src .venv/bin/python -c "from archivision.pdf_renderer import ensure_swift_renderer; print('OK:', ensure_swift_renderer())"

chmod +x "${ROOT_DIR}/archivist"
echo ""
echo "Готово! Задайте API-ключ и запускайте:"
echo "  ./archivist config --api-key ВАШ_GEMINI_API_KEY"
echo "  ./archivist scan /путь/к/файлу.pdf"
echo "  ./archivist          # интерактивный режим"
