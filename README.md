# Archivision (Korni)

![Archivision — из рукописного скана в структурированный поиск](docs/screenshots/00_hero_banner.png)

Автономная консольная программа для разбора старых архивных документов (книги ЗАГС, метрические книги, следственные дела НКВД, списки, справки, письма).

По каждой странице определяет **кто** (ФИО, девичья фамилия, роль, возраст/г.р., национальность), **что** (тип документа, дата, номер акта/дела, суть) и **откуда** (город, село, район, адрес, место работы, архивный шифр) — и складывает всё в локальную базу SQLite с мгновенным поиском и экспортом.

## Примеры работы (на реальных делах ДАОО и ДАХО)

### Поиск по фамилиям (`Бас` автоматически находит `Басс`, `--fuzzy` ловит разницу в 1 букву)
![Поиск по фамилиям Бас/Басс и нечёткий поиск](docs/screenshots/01_search_bas.png)

### Подробная карточка страницы (Кто / Что / Откуда)
![Карточка страницы ЗАГС 1937 года](docs/screenshots/02_page_card.png)

### Документы в базе, статистика и мультипровайдерные настройки
![Документы, статистика и провайдеры ИИ](docs/screenshots/03_docs_stats_config.png)

Поддерживает **любые мультимодальные ИИ по API**:
- **Google Gemini** (`gemini`)
- **OpenAI и любые OpenAI-совместимые API** (`openai`, `openrouter`, ProxyAPI, vLLM, LM Studio, DeepSeek и др. через `--base-url`)
- **Локальные модели Ollama** (`ollama`, без ключа и интернета)
- **Сбер GigaChat** (`gigachat` / `sber` — OAuth2 + загрузка изображений `/files` + `attachments`)
- **Яндекс AI Studio / Алиса** (`yandex` / `alice` — `ai.api.cloud.yandex.net/v1`)

## Установка (1 минута)

```bash
chmod +x setup.sh archivist
./setup.sh
```

## Подключение ИИ (выберите любой провайдер)

### Google Gemini (по умолчанию)
```bash
./archivist config --provider gemini --api-key "ВАШ_GEMINI_API_KEY" --model hydrogen
# или: export GEMINI_API_KEY="ВАШ_КЛЮЧ"
```

### OpenAI / OpenRouter / любой OpenAI-совместимый API (ProxyAPI, vLLM, LM Studio и др.)
```bash
# Официальный OpenAI:
./archivist config --provider openai --api-key "sk-..." --model gpt-4o-mini

# OpenRouter:
./archivist config --provider openrouter --api-key "sk-or-..." --model qwen/qwen2.5-vl-72b-instruct

# Любой свой OpenAI-совместимый сервер / прокси:
./archivist config --provider openai \
  --base-url "https://api.proxyapi.ru/openai/v1" \
  --api-key "ВАШ_КЛЮЧ" \
  --model gpt-4o-mini
```

### Сбер GigaChat
```bash
# Авторизационный ключ (Base64 Authorization Key из личного кабинета GigaChat Studio):
./archivist config --provider gigachat --api-key "ВАШ_GIGACHAT_AUTH_KEY" --model GigaChat-2-Max
# При необходимости укажите тарифный scope (по умолчанию GIGACHAT_API_PERS):
./archivist config --gigachat-scope GIGACHAT_API_CORP
# или через переменные окружения: export GIGACHAT_AUTH_KEY="..."
```

### Яндекс AI Studio / Алиса
```bash
# Нужны API-ключ сервисного аккаунта (с ролью ai.languageModels.user) и ID каталога (Folder ID):
./archivist config --provider yandex \
  --api-key "ВАШ_YANDEX_API_KEY" \
  --folder-id "b1gXXXXXXXXXXXX" \
  --model qwen3.6-35b-a3b
# Можно также указывать любую мультимодальную модель каталога или алиас --model alice
```

### Локальный Ollama (бесплатно, без ключа)
```bash
./archivist config --provider ollama --model qwen2.5vl:7b
```

## Основные команды

### 1. Сканирование (PDF, папки с PDF, папки с JPG/PNG)

```bash
# Универсальный режим (следственные дела, справки, метрики, письма — 4 полные стр. на запрос):
./archivist scan ~/Desktop/док/f_P-4033_5_969.pdf

# Быстрый режим для советских книг ЗАГС (вырезает шапки с фамилиями, 15 стр. на запрос):
./archivist scan ~/Desktop/zags_1937/ --mode zags

# Разово переопределить провайдера/модель прямо в команде:
./archivist scan ~/Desktop/doc.pdf --provider gigachat --model GigaChat-2-Max --mode single
./archivist scan ~/Desktop/doc.pdf --provider yandex --folder-id b1g... --model qwen3.6-35b-a3b
```

> **Пауза и возобновление:** можно прервать `Ctrl+C` в любой момент — разобранные страницы сохранены в SQLite. Повторный запуск пропустит готовые страницы и продолжит с места остановки.

### 2. Поиск

```bash
# Поиск по фамилии (автоматически находит варианты вроде «Бас» и «Басс», а также девичьи фамилии):
./archivist search Бас

# Нечёткий поиск (ловит разницу в 1 букву, например «Богатюк» / «Багатюк»):
./archivist search Богатюк --fuzzy

# Полнотекстовый поиск по местам, профессиям и описанию:
./archivist search Одесса --fulltext
./archivist search "завод Баранова" --fulltext

# С фильтрами:
./archivist search Бас --year-from 1935 --year-to 1939 --place Одесса
```

### 3. Просмотр и экспорт

```bash
./archivist docs                          # список всех документов в базе
./archivist stats                         # статистика по типам и годам
./archivist show 1 215                    # подробная карточка: документ #1, стр. 215
./archivist export -f html -o index.html  # самодостаточный HTML-отчёт с живым фильтром
./archivist export -f csv -o index.csv    # таблица для Excel (UTF-8 BOM)
./archivist export -f json -o index.json  # JSON
```

### 4. Интерактивный режим

```bash
./archivist
```
