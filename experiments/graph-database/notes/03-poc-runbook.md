# AppFactory-245 — PoC-ранбук: FalkorDB + FalkorDB-MCPServer

Выбор стека и сравнение альтернатив — в [02-comparison-and-choice.md](02-comparison-and-choice.md).
Compose-файл — [compose/docker-compose.yml](../compose/docker-compose.yml), смоук-тест —
[smoke/smoke_mcp.py](../scripts/smoke/smoke_mcp.py).

Ключевые факты ниже сверены напрямую по первоисточнику (репозиторий
`github.com/FalkorDB/FalkorDB-MCPServer`: README, `.env.example`, `docker-compose.yml`, `Dockerfile`,
`src/index.ts`, `src/mcp/tools.ts`, `src/services/falkordb.service.ts`) и по Docker Hub API — не догадка:

- **Тег образа MCP-сервера — без буквы "v".** Git-тег репозитория `v1.3.0`, но на Docker Hub тег
  называется `falkordb/mcpserver:1.3.0` (`falkordb/mcpserver:v1.3.0` не существует — 404 при прямой
  проверке через Docker Hub API). БД пинуется штатно: `falkordb/falkordb:v4.20.1` (тег с "v" существует).
- **HTTP-эндпоинт MCP-сервера — корень, без `/mcp`.** В `src/index.ts` обработчик HTTP-запроса смотрит
  только на метод (POST/GET/DELETE) и заголовок `mcp-session-id`, путь запроса (`req.url`) не проверяется
  вообще. Рабочий URL — `http://127.0.0.1:8080/`.
- **Порт MCP-сервера внутри контейнера зашит в образе.** В `Dockerfile` вендора: `ENV MCP_PORT=8080`,
  `EXPOSE 8080`. Значение `MCP_PORT` в `environment:` compose обязано остаться `8080` — это не порт хоста,
  это переменная, которую читает сам процесс внутри контейнера.
- **Переменные подключения к БД:** `FALKORDB_HOST`, `FALKORDB_PORT`, (опционально) `FALKORDB_USERNAME` /
  `FALKORDB_PASSWORD`, `FALKORDB_DEFAULT_READONLY`, `FALKORDB_STRICT_READONLY` — все подтверждены по
  `.env.example` и вендорскому `docker-compose.yml`.
- **У образа `mcpserver` нет собственного Docker healthcheck** (ни в `Dockerfile`, ни в вендорском
  compose) — только `falkordb` умеет сообщать `healthy`. Готовность MCP-сервера подтверждается через
  `depends_on: service_healthy` (он не запустится раньше здоровой БД) и, окончательно, через сам
  смоук-тест — раздел (б) ниже.
- **Данные живут в `/var/lib/falkordb/data`, а НЕ в `/data` — монтировать volume нужно именно туда**
  (найдено живым прогоном, это отличие от вендорского compose). Фактическая рабочая директория Redis в
  образе: `redis-cli CONFIG GET dir → /var/lib/falkordb/data`; в `/data` лежит лишь симлинк
  `data → /var/lib/falkordb/data`. Вендорский compose монтирует volume в `/data`, из-за чего RDB-дамп
  остаётся в слое контейнера: после `docker compose restart` данные «выживают» (слой жив), а после
  `down` + `up` — теряются («ERR Invalid graph operation on empty key»). С монтированием в
  `/var/lib/falkordb/data` оба сценария проходят (проверено, см. «Результаты живого прогона»).
  Кандидат на issue в апстрим FalkorDB-MCPServer.
- **Диалект openCypher FalkorDB: `shortestPath` разрешён только в `WITH`/`RETURN`**, а не в `MATCH p = ...`
  (текст ошибки сервера: «FalkorDB currently only supports shortestPaths in WITH or RETURN clauses») —
  смоук использует форму `RETURN length(shortestPath((a)-[...*]->(b)))`.

## (а) Предпосылки

- Установлен и запущен Docker Desktop (Windows), поддержка Compose V2 (`docker compose`, без дефиса).
- Python-окружение репозитория в `src/` с пакетом `mcp` (пин `mcp[cli]==1.16.0` в `src/requirements.txt`) —
  проверено, что оно установлено и содержит `mcp.client.streamable_http.streamablehttp_client`. В командах
  ниже используется `src/venv/Scripts/python.exe` — если у вас используется другое окружение
  (`src/.venv`, корневой `venv`, conda), подставьте свой путь к `python.exe`.
- Порты `127.0.0.1:6379` (БД), `127.0.0.1:8080` (MCP-сервер) и `127.0.0.1:3000` (Web-UI FalkorDB
  Browser) на хосте свободны.

## (б) Запуск стека

Из корня репозитория:

```bash
docker compose -f experiments/graph-database/compose/docker-compose.yml up -d
```

Проверить состояние обоих контейнеров:

```bash
docker compose -f experiments/graph-database/compose/docker-compose.yml ps
```

- `falkordb` — в колонке STATUS должно появиться `(healthy)` (healthcheck `redis-cli ping`, до 30 с
  `start_period` + до 5 попыток по 10 с — на холодный старт может уйти около минуты).
- `mcpserver` — стартует только после того, как `falkordb` стал healthy (`depends_on: service_healthy`);
  своего health-статуса у него нет (см. факты выше), поэтому STATUS будет просто `Up`. Дополнительно можно
  свериться по логам:

```bash
docker compose -f experiments/graph-database/compose/docker-compose.yml logs mcpserver
```

Внимание: в проверенной среде (Docker 29.3.1, Windows) вывод `logs mcpserver` **пуст даже при полностью
рабочем сервере** (подтверждено независимым reproducibility-прогоном: логов нет, а смоук 28/28 зелёный) —
на отсутствие строк в логе опираться нельзя. Диагностический признак реальной проблемы — контейнер в
рестарт-цикле (`RestartCount` в `docker inspect`): тогда почти наверняка не удалось подключиться к
`falkordb` (проверьте `FALKORDB_HOST`/`FALKORDB_PORT` в compose и логи `falkordb`).

Настоящее, окончательное подтверждение готовности — успешный `initialize()` в смоук-тесте ниже.

## (в) Смоук-тест: полный прогон

```bash
src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/smoke_mcp.py --phase full
```

Скрипт подключается к `http://127.0.0.1:8080/` (значение по умолчанию `--url`), печатает список
обнаруженных инструментов, сеет данные в 4 изолированных графа, гоняет CRUD/поиск/обход/изоляцию/негативный
тест и в конце пишет маркер `PersistMarker` в каждый граф. Каждая проверка — одна строка `[PASS]`/`[FAIL]`,
в конце сводка вида:

```
=== ИТОГО: N passed / 0 failed (всего проверок: N) ===
```

Код возврата — `0`, если `failed == 0`, иначе `1`.

Повторный `--phase full` поверх уже посеянных данных безопасен: сев идемпотентен (MERGE), данные
не удваиваются, строгие проверки остаются зелёными. `--phase cleanup` перед повтором — по желанию,
для гарантированно чистого старта.

## (г) Проверка persistence

Данные должны пережить перезапуск контейнера БД. Любой из двух вариантов:

```bash
# Вариант 1 — просто рестарт (без удаления контейнеров)
docker compose -f experiments/graph-database/compose/docker-compose.yml restart

# Вариант 2 — полный down (БЕЗ -v, volume остаётся) + up заново
docker compose -f experiments/graph-database/compose/docker-compose.yml down
docker compose -f experiments/graph-database/compose/docker-compose.yml up -d
```

После этого дождаться `healthy` у `falkordb` (см. раздел (б)) и прогнать:

```bash
src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/smoke_mcp.py --phase verify-persistence
```

Важно: `--stamp` должен совпадать со значением, использованным в `--phase full` (по умолчанию у обеих фаз
одно и то же фиксированное значение `AppFactory-245-poc-marker` — если явно не переопределяли `--stamp` при
`full`, ничего указывать не нужно и здесь).

## (д) Очистка

Удалить только 4 графа PoC, оставив стек поднятым:

```bash
src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/smoke_mcp.py --phase cleanup
```

Полный teardown стека (контейнеры + volume, т.е. и сами данные тоже):

```bash
docker compose -f experiments/graph-database/compose/docker-compose.yml down -v
```

## (е) Что проверяет смоук — карта на критерии приёмки

| Критерий приёмки | Фаза / функция в `smoke_mcp.py` |
|---|---|
| Создание изолированных графов ×4 (проектные `proj-alpha`/`proj-beta` + общие `shared-kb`/`shared-ontology`) | `phase_full` → `seed_project_graph` / `seed_shared_graph`, затем `check_list_graphs(expect_present=True)` |
| CRUD узлов и связей (создать / прочитать / обновить / удалить) | `crud_cycle` — для узлов полный цикл CREATE → MATCH → SET → MATCH → DELETE → MATCH; для рёбер CREATE ребра со свойством → чтение → SET свойства → чтение → точечный DELETE ребра (узлы не задеты) — всё на графе `proj-alpha` |
| Поиск по свойству | `property_search` — `MATCH ... WHERE n.status = 'published'` на `shared-kb` |
| Обход графа | `traversal` — variable-length path `[:REFERENCES*1..3]` и `shortestPath(...)` на `shared-kb` |
| Изоляция графов друг от друга | `isolation_checks` — узел-маркер `AlphaOnly` виден только в `proj-alpha` (0 в остальных трёх) + отдельная проверка, что обычный узел `Alice` из `proj-alpha` не виден в `proj-beta`; дополняется негативным тестом `readonly_enforcement` (read-only enforcement `query_graph_readonly`) |
| Persistence через volume | `write_persist_markers` (конец `phase full`) + `verify_persist_markers` (`phase verify-persistence`, гоняется после рестарта контейнеров) — сверяет и маркер, и счётчики узлов/рёбер в каждом графе |

Дополнительно, вне прямой карты критериев: `check_list_tools` подтверждает, что сервер поднял все 7
заявленных MCP-инструментов (это предпосылка для всего остального, а не отдельный критерий приёмки).

## Результаты живого прогона (2026-07-27, Windows 11, Docker 29.3.1 / Compose v5.1.1)

| Прогон | Результат |
|---|---|
| `--phase full` (28 проверок: 7 инструментов, сев ×4 графа, CRUD-цикл узлов, CRUD рёбер — CREATE/SET/точечный DELETE ребра, поиск, variable-length + shortestPath, изоляция ×5, list_graphs, read-only negative с пост-условием, маркеры ×4) | **28 passed / 0 failed** |
| `docker compose restart` → `--phase verify-persistence` | **9 passed / 0 failed** |
| `docker compose down` (без `-v`) + `up -d` → `--phase verify-persistence` | **9 passed / 0 failed** |
| `--phase cleanup` (delete_graph ×4 + контроль list_graphs) | **5 passed / 0 failed** |

Независимый reproducibility-прогон (чистый агент, только по тексту этого ранбука, с `down -v`):
все фазы воспроизведены с теми же счётчиками (на версии смоука до добавления CRUD рёбер — 25/9/9/5).

Найденные при прогонах и исправленные проблемы: (1) volume-путь `/data` → `/var/lib/falkordb/data`
(см. факты выше — с вендорским путём жёсткий сценарий persistence падал 0/9); (2) форма `shortestPath`
под диалект FalkorDB; (3) сев в `proj-alpha` и `proj-beta` сделан разными именами, иначе проверка
изоляции ловила одноимённый узел собственного графа и давала ложный FAIL; (4) по замечаниям
независимого ревью добавлены CRUD рёбер (U/D связи не были покрыты) и пост-условие негативного
read-only теста (узел действительно не создан).

## Известные ограничения (не баг, зафиксировано осознанно)

- Изоляция графов — на уровне соглашения об именовании (`proj-*` / `shared-*`) и границы движка (граф =
  отдельный объект в keyspace), а не на уровне отдельных учётных данных: аутентификации per-graph в
  MCP-сервере нет, `MCP_API_KEY` (опционален) — это Bearer-токен на весь сервер целиком, не на конкретный
  граф. Подробнее — раздел «Схема изоляции графов в PoC» в
  [02-comparison-and-choice.md](02-comparison-and-choice.md).
- PoC публикует три порта и все — только на `127.0.0.1`: 6379 (Redis-протокол БД), 8080 (MCP-эндпоинт),
  3000 (Web-UI FalkorDB Browser — визуальный просмотр графов; подключение в нём: localhost:6379 без пароля).
