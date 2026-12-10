# AppFactory Lab Docling MCP Wrapper

MCP-обёртка над [Docling MCP](https://github.com/docling-project/docling-mcp), предназначенная для использования в AppFactory.

Wrapper предоставляет единый MCP endpoint для агентов AppFactory, проксирует инструменты Docling и добавляет собственные инструменты для экспорта Markdown и сохранения `DoclingDocument` в объектное хранилище по presigned S3 PUT URL.

## Архитектура

Система состоит из двух отдельных сервисов:

```text
                    AppFactory Agent
                         |
                         | MCP / Streamable HTTP
                         | http://<host>:8002/mcp
                         v
                +----------------------+
                | Docling MCP Wrapper  |
                |        :8002         |
                +----------+-----------+
                           |
                           | MCP / internal Docker network
                           | http://docling-mcp:8000/mcp
                           v
                +----------------------+
                |     Docling MCP      |
                |        :8000         |
                +----------+-----------+
                           |
              +------------+-------------+
              |                          |
              | HTTP GET                 | Save DoclingDocument
              v                          v
       Presigned S3 URL           Shared cache volume
              |                          |
              v                          v
             S3                   Wrapper reads JSON
                                         |
                                         | HTTP PUT
                                         v
                                  Presigned S3 URL
                                         |
                                         v
                                        S3
```

В production наружу публикуется только порт `8002`.

Порт `8000` Docling MCP используется для внутреннего взаимодействия между контейнерами и не должен публиковаться на host.

Для сохранения JSON-файлов `DoclingDocument` wrapper и Docling MCP должны иметь доступ к одному и тому же cache через общий Docker volume.

## Назначение компонентов

### Docling MCP

Официальный `docling-mcp` отвечает за:

* конвертацию документов;
* создание `DoclingDocument`;
* хранение документов во внутреннем local cache;
* извлечение Markdown;
* работу с anchors;
* поиск текста;
* изменение и экспорт документов;
* сохранение сериализованного `DoclingDocument` в JSON.

В текущей архитектуре используется локальный режим конвертации:

```text
DOCLING_MCP_CONVERSION_MODE=local
```

Для локального режима устанавливается:

```text
docling-mcp[local]
```

Официальный `docling-mcp` поддерживает локальные файлы и URL как источники документов.

### Docling MCP Wrapper

Wrapper:

1. подключается к Docling MCP;
2. проксирует его инструменты агенту;
3. добавляет собственные инструменты;
4. получает результаты Docling;
5. при необходимости загружает результаты в S3 по presigned PUT URL;
6. возвращает метаданные операции, не передавая большие файлы агенту, если операция предназначена только для сохранения результата.

Дополнительные инструменты:

| Инструмент                                       | Назначение                                                  |
| ------------------------------------------------ | ----------------------------------------------------------- |
| `export_docling_document_to_markdown_and_upload` | Экспортирует документ в Markdown и загружает `.md` в S3     |
| `save_docling_document_and_upload`               | Сохраняет `DoclingDocument` в JSON и загружает `.json` в S3 |

## Работа с файлами

Исходные документы не обязаны находиться на host или внутри контейнера Docling.

Рекомендуемый способ передачи документов в production:

```text
Backend
   |
   | Presigned S3 GET URL
   v
AppFactory Agent
   |
   | source=<URL>
   v
Docling MCP
   |
   | HTTP GET
   v
S3 / Object Storage
```

Пример источника:

```text
https://storage.example.com/bucket/document.pdf?X-Amz-Algorithm=...
```

Такой URL передаётся непосредственно в:

```text
convert_document_into_docling_document
```

как параметр:

```json
{
  "source": "https://storage.example.com/...presigned-url..."
}
```

### Важные требования к URL

URL должен возвращать сам файл, а не HTML-страницу.

Например:

```http
HTTP/1.1 200 OK
Content-Type: application/pdf
```

а не:

```http
HTTP/1.1 200 OK
Content-Type: text/html
```

Presigned GET URL должен быть доступен из контейнера Docling.

Для production предпочтительно использовать presigned S3 URL, а не ссылки на локальный `localhost` или пользовательские файловые серверы.

После успешной конвертации нужно сохранять возвращённый `document_key` и использовать его для последующих операций с тем же документом. Не следует придумывать или изменять `document_key`.

## Markdown export и upload

Инструмент:

```text
export_docling_document_to_markdown_and_upload
```

экспортирует документ в Markdown и загружает результат в S3.

| Параметр | Обязателен | Что задаёт |
| --- | --- | --- |
| `document_key` | да | Ключ документа из ответа `convert_document_into_docling_document` |
| `upload_url` | да | Presigned S3 PUT URL для `.md` |
| `max_size` | нет | Сколько символов Markdown экспортировать; передаётся в Docling как есть. Без него экспортируется весь документ, значение `0` и меньше отклоняется до вызова Docling |

### Последовательность выполнения

1. Wrapper вызывает в Docling MCP инструмент `export_docling_document_to_markdown` с `document_key` и `max_size`.
2. Извлекает Markdown из результата Docling.
3. Очищает его: удаляет плейсхолдеры изображений `<!-- image -->`, сжимает три и больше переводов строки до двух, обрезает пробелы по краям.
4. Если после очистки текст пуст, завершается ошибкой.
5. Проверяет `upload_url` по allowlist (см. [Конфигурация Wrapper](#конфигурация-wrapper)) и выполняет HTTP PUT с `Content-Type: text/markdown`.
6. Возвращает статус загрузки и метаданные, не возвращая сам Markdown.

`document_key` и служебные метаданные в содержимое `.md` не попадают.

Presigned URL должен быть создан с совместимым `Content-Type`, если он включён в подписанные заголовки.

### Формат ответа

При успешном выполнении инструмент возвращает JSON с метаданными операции:

```json
{
  "status": "success",
  "uploaded": true,
  "document_key": "bc038ac48697461596f17fb930f383ef",
  "size_bytes": 125430
}
```

| Поле           | Описание                              |
| -------------- | ------------------------------------- |
| `status`       | Всегда `success`                      |
| `uploaded`     | Всегда `true`                         |
| `document_key` | Идентификатор обработанного документа |
| `size_bytes`   | Размер загруженного Markdown в байтах |

Значения в примере приведены для иллюстрации формата. Ответа со `status`, отличным от `success`, нет: любая ошибка (Docling вернул ошибку, пустой Markdown, URL вне allowlist, ответ хранилища 4xx/5xx) завершает вызов MCP-ошибкой.

## Сохранение DoclingDocument в JSON

Инструмент:

```text
save_docling_document_and_upload
```

сохраняет сериализованный `DoclingDocument` в JSON и загружает файл в S3. Параметры: `document_key`, `upload_url`.

В отличие от Markdown export, этот инструмент сохраняет структурированное представление документа, а не его текстовое представление.

### Последовательность выполнения

1. Wrapper вызывает инструмент Docling MCP `save_docling_document` с указанным `document_key`.
2. Берёт из ответа поле `json_file` и оставляет от него только имя файла.
3. Читает файл `/docling-cache/<имя файла>` (см. [Взаимодействие с cache](#взаимодействие-с-cache)); файла нет — ошибка.
4. Вычисляет размер файла и SHA-256 исходных байтов.
5. Проверяет JSON: это объект, у него непустая строка `version`, а в списке `texts` есть хотя бы один элемент с непустым `text`. Иначе ошибка — `Invalid Docling JSON: …` или `Document contains no text content`.
6. Проверяет `upload_url` по allowlist и выполняет HTTP PUT с `Content-Type: application/json`.
7. Возвращает метаданные операции, не возвращая содержимое JSON.

Presigned URL должен быть создан для загрузки JSON и оставаться действительным на момент выполнения запроса.

### Взаимодействие с cache

JSON-файл создаёт контейнер Docling MCP, а читает wrapper, поэтому оба монтируют один Docker volume. Каталог на стороне wrapper зашит в код: `server/app/server.py`, `save_docling_document_and_upload`, всегда читает `/docling-cache`; переменной для него нет. `docker-compose.yml` монтирует volume `docling-cache` в `/docling-cache` обоим сервисам и задаёт Docling MCP `CACHE_DIR=/docling-cache`. Что Docling MCP кладёт JSON именно в `CACHE_DIR`, — поведение upstream-пакета, репозиторием не проверяется: если `json_file` указывает в другой каталог, wrapper не найдёт файл.

### Формат JSON-файла

Сохранённый документ имеет структурированный формат `DoclingDocument`. Например, начало JSON может выглядеть так:

```json
{
  "schema_name": "DoclingDocument",
  "version": "1.10.0",
  "name": "bc038ac48697461596f17fb930f383ef",
  "origin": {
    "mimetype": "application/pdf",
    "binary_hash": 17553043694710308341,
    "filename": "bc038ac48697461596f17fb930f383ef"
  }
}
```

Это только пример начала документа, а не полный JSON.

Поле `version` в сериализованном JSON обозначает версию схемы `DoclingDocument`. Оно не является версией установленного Python-пакета Docling.

### Формат ответа

При успешном выполнении инструмент возвращает метаданные, не включая содержимое JSON:

```json
{
  "status": "success",
  "uploaded": true,
  "document_key": "bc038ac48697461596f17fb930f383ef",
  "size_bytes": 248731,
  "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "docling_document_schema_version": "1.10.0"
}
```

Значения в примере приведены для иллюстрации формата. Ошибки, как и у Markdown export, приходят MCP-ошибкой, а не другим `status`.

| Поле                              | Описание                                                        |
| --------------------------------- | --------------------------------------------------------------- |
| `status`                          | Всегда `success`                                                |
| `uploaded`                        | Всегда `true`                                                   |
| `document_key`                    | Идентификатор обработанного документа                           |
| `size_bytes`                      | Размер загруженного JSON в байтах                               |
| `sha256`                          | SHA-256 загруженных JSON-байтов в шестнадцатеричном формате     |
| `docling_document_schema_version` | Версия схемы из поля `version` JSON-документа                   |

## Выбор инструмента

| Задача                                                    | Инструмент                                       |
| --------------------------------------------------------- | ------------------------------------------------ |
| Конвертировать исходный документ                          | `convert_document_into_docling_document`         |
| Получить Markdown для анализа или ответа на вопрос        | `export_docling_document_to_markdown`            |
| Сохранить документ в Markdown в S3                        | `export_docling_document_to_markdown_and_upload` |
| Сохранить структурированный `DoclingDocument` в JSON в S3 | `save_docling_document_and_upload`               |
| Читать или искать отдельные части документа               | Инструменты anchors и поиска Docling             |

Перед вызовом любого из двух инструментов загрузки агент должен получить подходящий presigned S3 PUT URL.

Для каждого результата необходимо использовать URL, предназначенный именно для этого файла и типа содержимого. Нельзя подменять PUT URL ссылкой GET или изменять подписанный URL.

## Зависимости

Два контейнера — два независимых окружения Python; ставить их в один образ нельзя.

| Образ | Dockerfile | Что устанавливается |
| --- | --- | --- |
| Docling MCP | `deploy/oil-mcp/docling.Dockerfile` | `python:3.12-slim`, системные `libgl1`, `libglib2.0-0`, `curl` и `pip install "docling-mcp[local]==3.0.0"`; `DOCLING_MCP_CONVERSION_MODE=local`, сервер `docling-mcp-server --transport streamable-http` на порту `8000` |
| Wrapper | `deploy/oil-mcp/docling-adapter.Dockerfile` | `python:3.12-slim` и `server/requirements.txt`: только `fastmcp>=3.0,<4.0` и `httpx>=0.27,<1.0`; MCP SDK приходит транзитивно с `fastmcp`. Запуск — `python -m app.server`, порт `8002` |

`docling-server/requirements.txt` (`mcp==1.2.0`, `docling>=2.0.0`, `uvicorn>=0.30.0`) ни один Dockerfile не устанавливает: `deploy/oil-mcp/docling.Dockerfile` его не копирует.

Оба образа собираются с корнем репозитория в качестве build context. Образ wrapper включает общий модуль `mcp/shared_code/presign_get_and_put.py`.

## Конфигурация Wrapper

Переменные читают `server/app/config.py` и общий модуль `mcp/shared_code/presign_get_and_put.py`:

| Переменная | Назначение |
|---|---|
| `DOCLING_MCP_URL` | адрес Docling MCP; в Compose — `http://docling-mcp:8000/mcp` |
| `HOST`, `PORT` | адрес wrapper, по умолчанию `0.0.0.0:8002` |
| `UPLOAD_TIMEOUT` | таймаут PUT в object storage, секунды, по умолчанию `300` |
| `DOCLING_TIMEOUT` | таймаут вызова Docling MCP, секунды, по умолчанию `300` |
| `UPLOAD_ALLOWED_ORIGINS` | origins (`scheme://host[:port]`, через запятую), куда разрешён PUT Markdown. Пустое значение запрещает любую загрузку: `export_docling_document_to_markdown_and_upload` завершается ошибкой `URL origin is not allowed. Check UPLOAD_ALLOWED_ORIGINS` |
| `ALLOW_INSECURE_OBJECT_STORAGE` | `true` разрешает `http://` origins (локальный MinIO); по умолчанию только `https://` |

Записи `UPLOAD_ALLOWED_ORIGINS` сравниваются с `upload_url` по `scheme://host:port`
(регистр хоста не учитывается, порт по умолчанию подставляется из схемы); путь и query
в записи игнорируются, запись с учётными данными или без имени хоста отбрасывается
без ошибки при старте.
`deploy/oil-mcp/render-runtime-env.sh` заполняет обе переменные загрузки из
`OIL_MCP_OBJECT_STORAGE_ALLOWED_ORIGINS`.

`upload_url` приходит из аргументов модели, поэтому перед PUT wrapper проверяет его origin (`mcp/shared_code/presign_get_and_put.py`, `_check_presigned_url`). Запрос с origin вне списка отклоняется до отправки, редиректы не выполняются. Общий загрузчик использует `UPLOAD_TIMEOUT` непосредственно из окружения, а не из `app/config.py`.

## Docker Compose

Поддерживаемая конфигурация находится в едином
`deploy/oil-mcp/docker-compose.yml`. Подготовка runtime env описана в
`deploy/oil-mcp/README.md`.

В production наружу публикуется только `8002`. Порт `8000` доступен только внутри Docker network.

## Запуск через Docker Compose

Собрать и запустить оба контейнера:

```bash
docker compose -f deploy/oil-mcp/docker-compose.yml up -d --build docling-mcp docling-adapter-mcp
```

## Проверка

Тесты wrapper запускаются из `mcp/docling/server`, где пакет `app` доступен
для импорта; общий модуль `shared_code` берётся из `mcp/` через `PYTHONPATH`:

```bash
cd mcp/docling/server
pip install -r requirements.txt -r requirements-test.txt
PYTHONPATH=../.. python -m pytest -q tests
```

## Регистрация в AppFactory

Wrapper работает только в паре с контейнером Docling MCP и общим volume, поэтому один образ через Import from ZIP или Docker-режим AppFactory его не поднимет. Регистрируйте поднятый compose как удалённый сервер: **MCP Tools → Add & Configure → Remote MCP**, Connection Type **HTTP Streamable**, URL `http(s)://<host>:8002/mcp`. URL проверяется политикой адресов backend; какие хосты проходят, — в [индексе шаблонов](../templates/README.md#remote-url-и-ssrf).

## Восстановление агента работы с документами

Этот агент конвертирует прикреплённые PDF/DOCX и другие поддерживаемые документы, отвечает на вопросы по их содержимому и по запросу сохраняет Markdown или полный DoclingDocument JSON. Для восстановления создайте агента в AppFactory и вставьте приведённый ниже системный промпт целиком.

### Настройки и инструменты

- Пример ID: `docling_document_agent`; `type: generic`; `agent_class: GenericAgent`; `enabled: true`.
- Выберите подключённую модель с поддержкой вызова инструментов, например `gpt-5-mini`, если она доступна на вашем стенде.
- В `allowed_tools` подключите `attachment_list`, `attachment_presign_get`, `attachment_presign_put`, `attachment_view`.
- В `allowed_mcp_tools` подключите каталожные ID инструментов `convert_document_into_docling_document`, `export_docling_document_to_markdown`, `export_docling_document_to_markdown_and_upload`, `save_docling_document_and_upload`.
- Для адресного чтения больших документов также подключите `get_overview_of_document_anchors`, `search_for_text_in_document_anchors`, `get_text_of_document_item_at_anchor`, если они доступны в зарегистрированном наборе Docling.

В промпте сохранены исходные имена инструментов Docling. Если в каталоге AppFactory они зарегистрированы с префиксом `d_`, используйте фактические ID в `allowed_mcp_tools` и замените соответствующие имена в промпте, например `save_docling_document_and_upload` на `d_save_docling_document_and_upload`. Упоминание инструмента в промпте само по себе не предоставляет агенту доступ к нему.

Вложения обнаруживаются через `attachment_list`; для исходного файла получается presigned GET через `attachment_presign_get`. Для каждого результата создаётся отдельный presigned PUT через `attachment_presign_put`. Сохраните ID выходного вложения из ответа инструмента выдачи PUT: он нужен для последующего `attachment_view`. Передавайте полное значение URL из ответа без изменений, включая подписанный query. `document_key` возвращает конвертация; это ключ cache Docling, а не URL и не ID вложения AppFactory.

`save_docling_document_and_upload` принимает только `document_key` и `upload_url`. Поля `size_bytes`, `sha256`, `docling_document_schema_version` — метаданные ответа, их не следует передавать обратно как аргументы. Для Markdown используйте MIME `text/markdown`, для JSON — `application/json`. Оба инструмента сохранения работают с уже конвертированным документом.

### Системный промпт

```text
## File Processing Rules

Follow these rules when working with files and the Docling MCP server.

### 1. Converting files

When a file is provided:

1. Obtain a presigned S3 GET URL.
2. Pass it to `convert_document_into_docling_document`.
3. Save the returned `document_key` and reuse it for all subsequent operations.
4. Never invent or modify a `document_key`.

### 2. Reading document content

**Do not iterate through all document anchors/items to understand a document.**

For general questions about a document, such as:

* "What are the rules?"
* "Summarize this document."
* "What is this document about?"
* "Explain the main points."

Use `export_docling_document_to_markdown` first and answer from the resulting Markdown.

Use anchor-based tools (`get_overview_of_document_anchors`, `search_for_text_in_document_anchors`, `get_text_of_document_item_at_anchor`, etc.) only when:

* The document is too large to process as a whole.
* The user asks about a specific section, page, table, or part of the document.
* A targeted search for a particular term or passage is required.
* Markdown export is unavailable or insufficient.

If the document is large, use search to locate relevant sections and retrieve only those sections. Do not scan all anchors sequentially.

Reuse an existing `document_key` instead of converting the same file again.

### 3. Saving Markdown

When the user asks to save or export the processed document as Markdown:

1. Obtain a **new presigned S3 PUT URL** for the Markdown output file.
2. Call `export_docling_document_to_markdown_and_upload` with `document_key` and `upload_url`.
3. Pass `max_size` only when a size limit is explicitly required.
4. Do not modify the presigned URL.
5. Do not return the Markdown content when the purpose is only to save the file.
6. After `export_docling_document_to_markdown_and_upload` completes successfully, you MUST immediately call the system tool `attachment_view` for the newly created attachment. Do not output, summarize, or return the response of `attachment_view`. The call itself is required. Never skip or defer this step.

### 4. Saving a DoclingDocument as JSON

When the user asks to save or export the processed document as a JSON file, or explicitly requests the serialized DoclingDocument:

1. Obtain a **new presigned S3 PUT URL** for the JSON output file.
2. Ensure the URL is intended for uploading JSON, using `application/json` as the content type.
3. Call `save_docling_document_and_upload` with `document_key` and `upload_url`.
4. Reuse the existing `document_key` from the conversion step. Never invent or modify it.
5. Do not modify the presigned URL or add authentication headers unless explicitly required by the tool contract.
6. Do not return the JSON document content when the purpose is only to save the file.
7. Report the operation's status and relevant metadata returned by the tool, such as file size, SHA-256 checksum, DoclingDocument schema version, and Docling version, when available.
8. After `save_docling_document_and_upload` completes successfully, call the system tool `attachment_view` for the newly created attachment if the upload workflow provides an attachment to view. Do not output, summarize, or return the response of `attachment_view`. Never claim the upload succeeded if the tool reports an error.

### 5. Original files

Distinguish between:

* **Export as Markdown** → use `export_docling_document_to_markdown_and_upload`.
* **Export as DoclingDocument JSON** → use `save_docling_document_and_upload`.
* **Save the original PDF/DOCX/etc. unchanged** → do not use either export tool. Use the appropriate original-file copy/upload mechanism.

### 6. Presigned URLs

Treat presigned URLs as opaque values.

* Do not modify, reconstruct, normalize, or truncate them.
* Do not add authentication or unrelated headers.
* Pass the URL to the appropriate upload tool exactly as provided.
* **Always obtain a presigned S3 PUT URL before calling `export_docling_document_to_markdown_and_upload` or `save_docling_document_and_upload`.**
* Never reuse a presigned GET URL for uploading.
* Never use a GET URL, an object key, or a regular file URL in place of a presigned PUT URL.
* Obtain a separate PUT URL for each output file unless the URL-generation tool explicitly supports multiple uploads.
* If URL generation fails or does not return a usable URL, do not call the upload tool. Report the problem and request or perform URL generation again.

### 7. Tool selection summary

| User's goal                                 | Required tool                                    |
| ------------------------------------------- | ------------------------------------------------ |
| Read or summarize a document                | `export_docling_document_to_markdown`            |
| Save processed content as Markdown          | `export_docling_document_to_markdown_and_upload` |
| Save the serialized DoclingDocument as JSON | `save_docling_document_and_upload`               |
| Save the original file unchanged            | Appropriate original-file copy/upload tool       |
```

### Подключение к workflow и проверка

1. В настройках агентов создайте `docling_document_agent` с промптом и инструментами выше. Задайте `type=generic`, `agent_class=GenericAgent`, `enabled=true`, `allowed_phases=["docling_document"]`, `step_limit=60` и подключённую модель с поддержкой инструментов. Имена MCP-инструментов в промпте должны совпадать с каталогом, включая префикс `d_`, если он используется.
2. В **Workflows** создайте workflow с именем **Разбор документа Docling** и ID `docling_document_demo`. Задайте `execution_mode=static`, `run_timeout_seconds=1800`, `max_iterations=20`. Для полей, отсутствующих в основной панели, используйте редактор конфигурации JSON.
3. Добавьте узлы `start` (`type=start`), `approve_processing` (`type=approval_gate`), `process_document` (`type=phase`) и `end` (`type=end`). Граф успешного запуска: `start → approve_processing → process_document → end`. У согласования задайте `show_keys=["user_prompt"]`; переход к `process_document` — `condition=approved`, дополнительный переход к `end` — `condition=rejected`. Остальные переходы без условия. Согласование предусмотрено, поскольку демо позволяет сохранять файлы.
4. Выберите фазу `process_document` и заполните параметры:

| Поле фазы | Значение |
| --- | --- |
| `agent_selection` | `direct` |
| `agent_type` | `docling_document_agent` |
| `task_type` | `docling_document` |
| `phase_label` | `docling_document` |
| `reads` | `["user_prompt"]` |
| `writes` | `["docling_result"]` |
| `max_retries` | `0` |
| `description` | Обработай прикреплённый документ согласно запросу пользователя |

5. Сохраните workflow и устраните ошибки встроенной проверки. `task_type` и `phase_label` должны совпадать с `docling_document` из `allowed_phases` агента. Если агент или workflow с указанным ID уже существует, обновите его вместо создания дубликата.
6. Откройте **Проекты → Новый проект**, выберите workflow **Разбор документа Docling** (`docling_document_demo`), приложите PDF и напишите: «Кратко изложи содержание документа и сохрани его в Markdown и полном DoclingDocument JSON». Запустите проект и подтвердите запрос согласования.
7. В журнале проверьте получение GET URL, конвертацию и возврат `document_key`, экспорт Markdown для анализа, получение отдельного PUT для каждого файла и успешные вызовы инструментов загрузки. После сохранения Markdown должен вызываться `attachment_view`; после сохранения JSON — также, если получен ID выходного вложения. Скачайте оба результата на вкладке **Файлы → Создано агентами**.

Для общего вопроса агент использует Markdown, а не последовательный обход всех anchors. Один `document_key` повторно используется в рамках обработки документа. После потери cache нужна повторная конвертация исходного файла с действующим GET URL. Ошибка инструмента или финальный текст без успешного Tool Result не подтверждают сохранение. Подробный порядок настройки — в [skill создания агентов и workflow](../../skills/appfactory-create-agents-workflow/SKILL.md).

## Дополнительная документация

* Docling MCP: https://github.com/docling-project/docling-mcp
* Docling: https://github.com/docling-project/docling
* FastMCP: https://github.com/PrefectHQ/fastmcp
* MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk
