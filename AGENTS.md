# Инструкция для ИИ-агента (AGENTS.md)

Если пользователь передал тебе этот репозиторий (`Korni` / `Archivision`) и попросил установить, настроить, разобрать архивные документы или запустить веб-интерфейс — действуй по шагам ниже.

## 1. Установка окружения (1 команда)

```bash
chmod +x setup.sh archivist "Start Archivision.command"
./setup.sh
```

- На macOS автоматически создаётся `.venv`, устанавливаются зависимости (`pydantic`, `rich`, `Pillow`, и `google-genai` на Python 3.11+) и компилируется быстрый PDFKit-рендерер (`~/.archivision/bin/render_pdf`).
- На Linux убедись, что установлен `poppler-utils` (`pdftoppm`, `pdfinfo`).

## 2. Самодиагностика

```bash
./archivist doctor --json
```

Проверь поля `ok`, `pdf_renderer`, `api_key_configured`, `folder_id_configured`.

## 3. Настройка провайдера ИИ

Если `api_key_configured: false` (и пользователь не выбрал локальный `ollama`), спроси у пользователя, каким провайдером он хочет пользоваться и его ключ, затем выполни одну из команд:

- **Google Gemini (по умолчанию):**
  `./archivist config --provider gemini --api-key "<KEY>" --model hydrogen`
- **OpenAI / OpenRouter / любой OpenAI-совместимый API:**
  `./archivist config --provider openai --base-url "<URL>" --api-key "<KEY>" --model "<MODEL>"`
- **Сбер GigaChat:**
  `./archivist config --provider gigachat --api-key "<AUTH_KEY>" --model GigaChat-2-Max`
- **Яндекс AI Studio / Алиса:**
  `./archivist config --provider yandex --api-key "<KEY>" --folder-id "<FOLDER_ID>" --model qwen3.6-35b-a3b`
- **Локальный Ollama (без ключа):**
  `./archivist config --provider ollama --model qwen2.5vl:7b`

## 4. Запуск для пользователя

### Вариант А — Локальный веб-интерфейс (без консоли, с картинкой и редактированием)
```bash
./archivist ui
```
Откроет `http://127.0.0.1:8765` (слева — скан страницы с зумом, справа — редактируемая таблица людей и мест, сверху — загрузка PDF, кнопка сканирования, поиск и экспорт).

### Вариант Б — Автономное сканирование из CLI
```bash
# Любые документы (следственные дела, метрики, справки, письма):
./archivist scan "<путь_к_pdf_или_папке>" --mode auto

# Советские книги ЗАГС (быстрая вырезка шапок 3x5):
./archivist scan "<путь_к_pdf_или_папке>" --mode zags
```
Прогресс сохраняется после каждой страницы в `~/.archivision/archive.db` — при обрыве повторный запуск продолжит с места остановки.

## 5. Поиск и выгрузка (используй `--json` для точного чтения)

```bash
./archivist search "<фамилия>" --json
./archivist search "<фамилия>" --fuzzy --json
./archivist search "<место_или_слово>" --fulltext --json
./archivist show <doc_id> <page> --json
./archivist stats --json
./archivist docs --json
./archivist export -f html -o report.html
./archivist export -f csv -o report.csv
```

## 6. Проверка работоспособности (автотесты)

```bash
.venv/bin/python -m unittest discover -s tests -v
```
