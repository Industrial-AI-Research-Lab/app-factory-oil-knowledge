# Сервер чтения промышленных форматов

Тонкий сервер только для чтения по эталону `mcp/templates/zip/streamable-http`.
Внутри: `segyio==1.9.14`, ElementTree, `httpx==0.28.1`, `mcp[cli]==1.16.0`.

Учебные файлы и телеметрия — отдельный сервис [`mcp/synthetic-data/ipr4-formats`](../synthetic-data/ipr4-formats). В этот образ они не входят. Записи в источники нет.

Код сервера: `server/`. Локально оба контейнера поднимает `docker-compose.yml` в этой папке.

## Инструменты

| Инструмент | Что читает | По умолчанию |
|---|---|---|
| `read_segy_headers` | заголовки сейсмического файла, без трасс | `segy/ok_rev1.sgy` |
| `read_witsml_well` | все скважины файла; первая ещё и на верхнем уровне | `witsml/ok_well_1411.xml` |
| `read_scada_snapshot` | снимок телеметрии с `SCADA_BASE_URL` | `{SCADA_BASE_URL}/v1/telemetry` |

Ответ всегда один конверт: `status`, `reason`, `format`, `format_version`, `source`, `data`, `missing_fields`.

`value: null` в телеметрии — отсутствие измерения, не ноль. `value: 0` — измеренный ноль.

`status` описывает верхнюю запись. Пропуски в остальных скважинах и точках лежат в `missing_fields` как `wells[i].field` и `points[i].field` и сами по себе `status` не меняют.

Путь файла — относительный ключ внутри источника: абсолютный путь, URL или `..` дают `status=error`, `reason=path_outside_source`. Файл скачивается целиком, редиректы не выполняются; файл больше лимита даёт `reason=source_too_large`.

## Переменные окружения

| Переменная | По умолчанию в образе | Что задаёт |
|---|---|---|
| `SEGY_BASE_URL` | `http://10.0.15.21:18090` | База, к которой добавляется путь SEG-Y. Пустая — `reason=source_not_configured`. |
| `WITSML_BASE_URL` | `http://10.0.15.21:18090` | То же для WITSML. |
| `SCADA_BASE_URL` | `http://10.0.15.21:18090` | База телеметрии; без пути к ней добавляется `/v1/telemetry`. Аргумент `url` инструмента должен иметь ту же схему, хост и порт, иначе `reason=url_not_allowed`. |
| `SEGY_MAX_BYTES` | `67108864` (64 МиБ) | Лимит размера SEG-Y. Пустое, нечисловое или неположительное значение — лимит по умолчанию. |
| `WITSML_MAX_BYTES` | `8388608` (8 МиБ) | То же для WITSML. |
| `PORT`, `FASTMCP_PORT` | `8080` | Порт сервера; `FASTMCP_PORT` важнее `PORT`. |

Код: `server/src/format_adapters_mcp/sources.py` (`load_remote`, лимиты), `scada_reader.py` (`default_snapshot_url`), `server.py`. Compose в этой папке перекрывает три базы на `http://synthetic-data:8090`.

## Запуск

Локально, сервер и учебные данные вместе:

```powershell
cd AppFactory/mcp/format-adapters
docker compose up --build -d
```

Сервер: `http://127.0.0.1:18080/mcp`. Данные: `http://127.0.0.1:18090`.

`GET /ping` отвечает `ok`: его первым опрашивает backend AppFactory, когда сам запускает контейнер сервера (`ExternalMCPServerManager` в `src/sandbox/external_mcp_manager.py`).

Как образ развёрнут на стендах, конфигурация репозитория не описывает: ни workflow, ни compose для стенда в `main` нет.

## Smoke

Когда compose из раздела «Запуск» поднят, из `server/` (на хосте нужен пакет `mcp`):

```powershell
cd AppFactory/mcp/format-adapters/server
pip install -r requirements.txt
python scripts/smoke.py
```

Скрипт ходит на `http://127.0.0.1:18080/mcp`, проверяет, что есть три инструмента и нет инструментов записи, и вызывает каждый со значениями по умолчанию: SEG-Y `status=ok`, скважина `SYN-WELL-001`, давление `12.5`. Успех — строка `smoke_ok ...`, ошибка — код выхода `1`.

## Регистрация в AppFactory

Пути те же, что у шаблона [`mcp/templates/zip/streamable-http`](../templates/zip/streamable-http/README.md): образ слушает `8080`, путь `/mcp`, транспорт Streamable HTTP. Варианты (Import from ZIP, Docker-образ, удалённый URL) и ограничения адресов — в [индексе шаблонов](../templates/README.md).

## Тесты

```powershell
cd AppFactory/mcp/format-adapters/server
pip install -r requirements.txt
$env:PYTHONPATH = "$pwd/src"
python tests/test_adapters.py
```

Тесты сами создают учебные файлы во временной папке. Генератор подключается из `mcp/synthetic-data/ipr4-formats`.
