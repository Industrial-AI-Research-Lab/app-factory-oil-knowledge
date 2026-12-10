# Docling JSONL Chunker MCP

MCP-сервер на Python и FastMCP, преобразующий **готовый DoclingDocument JSON** в чанки JSONL. Входной файл скачивается по presigned GET URL; сформированный результат загружается по presigned PUT URL. Конвертация исходных PDF/DOCX в DoclingDocument выполняется другим сервисом.

## Как работает

```text
Агент → convert_docling_json_to_jsonl(download_url, upload_url, content_type, ...)
      → проверка origin и GET DoclingDocument JSON
      → конвертация документа в JSONL (отдельный поток)
      → PUT JSONL с переданным Content-Type
      → ответ: uploaded, chunks_count, size_bytes
```

Ссылки на объекты должны быть сгенерированы заранее; инструмент не формирует подписи и не изменяет URL. Временные файлы удаляются после обработки. Содержимое JSONL в ответ MCP не возвращается.

## Структура

```text
mcp/
├── .dockerignore
├── shared_code/
│   ├── __init__.py
│   └── presign_get_and_put.py
└── docling_to_jsonl/
    ├── server.py            # MCP-инструмент и запуск FastMCP
    ├── converter.py         # сборка JSONL-чанков
    ├── docling_utils.py     # ссылки, группы Docling, таблицы
    ├── chunk_splitting.py   # разделение текста и таблиц
    ├── requirements.txt
    ├── Dockerfile
    ├── docker-compose.yml
    ├── README.md
    └── tests/
        ├── conftest.py
        └── test_docling_groups.py
```

Транспортные функции находятся в `shared_code.presign_get_and_put`: `download_file`, `upload_document`. Сам сервер использует `asyncio.to_thread(convert, ...)`, поэтому синхронное чтение JSON и чанкинг не выполняются непосредственно в event loop.

## MCP-инструмент

**Имя:** `convert_docling_json_to_jsonl`.

| Параметр | Тип | Обязателен | Значение по умолчанию | Назначение |
|---|---|---|---|---|
| `download_url` | `str` | Да | — | Presigned GET URL для DoclingDocument JSON |
| `upload_url` | `str` | Да | — | Presigned PUT URL для результата JSONL |
| `content_type` | `str` | Да | — | Точное значение Content-Type, полученное при генерации PUT-ссылки (`attachment_presign_put`) |
| `max_chars` | `int` | Нет | `6000` | Целевой максимальный размер чанка в символах |
| `min_chars` | `int` | Нет | `300` | Порог объединения соседних небольших чанков |
| `split_heading_level` | `int` | Нет | `1` | Уровень заголовка для выделения главы |

Пример вызова (ссылки — условные обозначения):

```json
{
  "download_url": "https://storage.example.com/bucket/source.json?SIGNED_GET_QUERY",
  "upload_url": "https://storage.example.com/bucket/chunks.jsonl?SIGNED_PUT_QUERY",
  "content_type": "application/x-ndjson",
  "max_chars": 6000,
  "min_chars": 300,
  "split_heading_level": 1
}
```

Для `.jsonl` бэкенд поддерживает следующие типы: `application/jsonl`, `application/x-ndjson`, `application/ndjson`, `text/plain`, `application/octet-stream`. Инструмент **не выбирает MIME-тип самостоятельно**. Он отправляет переданное значение `content_type` без подмены. Если заголовок участвует в подписи presigned PUT URL, несовпадение приведёт к ошибке загрузки (например, `403 SignatureDoesNotMatch`).

Успешный ответ (пример):

```json
{
  "status": "success",
  "uploaded": true,
  "chunks_count": 42,
  "size_bytes": 185430
}
```

В ответе нет поля `upload_status_code`: общий загрузчик завершается без возвращаемого значения и выбрасывает исключение при HTTP-ошибке.

### Формат JSONL

Каждая строка содержит один JSON-объект, например:

```json
{"es_id":"<uuid>","document_id":"<uuid>","document_name":"document","chunk_index":1,"chapter":"Введение","headings":["Введение"],"text":"Текст фрагмента"}
```

При разделении длинного абзаца добавляется поле `part`. Таблицы преобразуются в Markdown и разделяются между строками, когда это возможно. Чанки не объединяются через границы разделов. `max_chars` — целевой предел, но длинные слова или строки таблиц могут превышать его; `min_chars` не гарантирует минимальный размер. Идентификаторы `document_id` и `es_id` генерируются заново при каждом запуске.

## Конфигурация

| Переменная | Пример | Назначение |
|---|---|---|
| `HOST` | `0.0.0.0` | Адрес MCP |
| `PORT` | `8022` | Порт MCP внутри контейнера |
| `DOWNLOAD_ALLOWED_ORIGINS` | `https://nbg1.your-objectstorage.com` | Разрешённые origins для GET |
| `UPLOAD_ALLOWED_ORIGINS` | `https://nbg1.your-objectstorage.com` | Разрешённые origins для PUT |
| `DOWNLOAD_TIMEOUT` | `300` | Таймаут GET, секунды |
| `UPLOAD_TIMEOUT` | `300` | Таймаут PUT, секунды |
| `MAX_INPUT_BYTES` | `104857600` | Лимит скачанных байтов (100 MiB) |
| `ALLOW_INSECURE_OBJECT_STORAGE` | `false` | Разрешение `http://` только для контролируемого тестового окружения |

Origins перечисляются через запятую в форме `схема://хост[:порт]`, без пути и параметров подписи. Пустой allowlist запрещает все соответствующие запросы. HTTP-клиент по умолчанию учитывает прокси из окружения (`httpx`, `trust_env=True`). Не сохраняйте полные presigned URL в логах: они предоставляют временный доступ к файлам.

Переменная `UPLOAD_CONTENT_TYPE` **не используется**: тип передаётся обязательным аргументом инструмента.

## Локальный запуск

Из `mcp/docling_to_jsonl` с установленными зависимостями из `requirements.txt` и доступным каталогом `mcp` в `PYTHONPATH`:

```bash
python -m pip install -r requirements.txt
python server.py
```

Для Linux/macOS можно добавить путь `mcp` следующим образом, находясь в `mcp/docling_to_jsonl`:

```bash
PYTHONPATH=.. python server.py
```

Windows PowerShell:

```powershell
$env:PYTHONPATH=".."
python server.py
```

При `PORT=8022` endpoint доступен по адресу `http://127.0.0.1:8022/mcp` на машине, где запущен сервер.

## Docker

Файл `docker-compose.yml` находится в `mcp/docling_to_jsonl`, поэтому контекст сборки должен указывать на родительскую папку `mcp`:

```yaml
services:
  jsonl-mcp:
    build:
      context: ..
      dockerfile: docling_to_jsonl/Dockerfile
    ports:
      - "8022:8022"
    environment:
      HOST: "0.0.0.0"
      PORT: "8022"
      DOWNLOAD_ALLOWED_ORIGINS: "${DOWNLOAD_ALLOWED_ORIGINS:?required}"
      UPLOAD_ALLOWED_ORIGINS: "${UPLOAD_ALLOWED_ORIGINS:?required}"
      DOWNLOAD_TIMEOUT: "300"
      UPLOAD_TIMEOUT: "300"
      MAX_INPUT_BYTES: "104857600"
    restart: unless-stopped
```

В `Dockerfile` важно включить как `shared_code`, так и все модули конвертера:

```dockerfile
WORKDIR /app
ENV PYTHONPATH=/app
COPY docling_to_jsonl/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY shared_code/ /app/shared_code/
COPY docling_to_jsonl/*.py /app/
CMD ["python", "server.py"]
```

Маски `.dockerignore` действуют относительно **контекста сборки `mcp/`**; используйте `mcp/.dockerignore`, чтобы исключить `.env`, тесты и локальные окружения. После изменения `shared_code` нужно пересобрать все использующие его образы.

Запуск из `mcp/docling_to_jsonl`:

```bash
docker compose up -d --build
docker compose logs -f jsonl-mcp
```

## Тесты

Из корня репозитория:

```bash
python -m pytest -q mcp/docling_to_jsonl/tests
```

Из каталога `mcp/docling_to_jsonl`:

```bash
python -m pytest -q tests
```

Или из каталога `tests`:

```bash
python -m pytest -q
```

`tests/conftest.py` обеспечивает доступность модулей сервиса и пакета `shared_code` при всех трёх вариантах запуска.

## Типовые ошибки

| Симптом | Что проверить |
|---|---|
| `No module named 'shared_code'` | В `PYTHONPATH` должен быть `mcp`; Dockerfile должен копировать `shared_code/` |
| `403 SignatureDoesNotMatch` | Переданный `content_type` должен совпадать со значением при подписании PUT URL; также проверить подпись и путь |
| `404 NoSuchBucket` | Бакет и ключ объекта в исходной ссылке; не исправлять подписанный URL вручную |
| `URL origin is not allowed` | Проверить `*_ALLOWED_ORIGINS`, схему HTTPS и порт |
| Пустой JSONL | В документе нет извлекаемых текстовых фрагментов; PUT не выполняется |
| MCP недоступен | Проверить порт 8022, логи контейнера и сетевой доступ к endpoint |

## Ограничения и проверка перед эксплуатацией

Конвертер принимает DoclingDocument JSON, а не произвольный файл. Результат целиком считывается в память перед PUT, отдельного ограничения его размера нет. Защита исходящих сетевых запросов зависит не только от списка origins, но и от DNS, прокси и сетевых политик окружения.

Перед эксплуатацией проверьте импорт `shared_code`, список инструментов через MCP `tools/list`, передачу `content_type` во всех поддерживаемых вариантах и полный цикл GET → конвертация → PUT → повторный GET с новыми presigned URL. Локальные модульные тесты не проверяют настоящие S3-подписи.
