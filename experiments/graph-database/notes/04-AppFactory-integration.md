# AppFactory-245 — Подключение PoC к AppFactory (локальный стенд)

Дата прогона: 2026-07-27, Windows 11, локальный backend (порт 8010) + Mongo (docker `AppFactory-mongo`).
Стек PoC должен быть поднят заранее — см. [03-poc-runbook.md](03-poc-runbook.md).
Локальный demo bundle запускается по [install-local.md](install-local.md); UI и Browser
проверяются вручную по [локальному чек-листу](05-acceptance-checklist.md).

## Шаги подключения

### 1. Разрешить localhost-эндпоинты для внешних MCP (только локальная разработка)

SSRF-защита AppFactory (`src/tools/mcp_endpoint_policy.py`) по умолчанию блокирует loopback/приватные
адреса для discovery внешних MCP («endpoint host is not allowed»). Для локального стенда добавить в
`src/.env`:

```
EXTERNAL_MCP_ALLOW_LOCAL_ENDPOINTS=true
```

и перезапустить backend. На кластерном стенде это не нужно: адреса из `10.0.0.0/16` уже в
захардкоженном allowlist политики.

### 2. Запустить backend

```powershell
Set-Location src
$env:API_HOST="127.0.0.1"
$env:API_PORT="8010"
$env:PYTHONUTF8="1"
.\venv\Scripts\python.exe main.py
```

`PYTHONUTF8=1` обязателен на Windows: стартовый баннер main.py содержит Unicode и падает в
cp1251-консоли (`UnicodeEncodeError` в `main.py:37`). `API_PORT` — если 8000 занят.

### 3. Зарегистрировать MCP-сервер (cursor-json импорт)

`PUT /api/configurations/mcp-tools/mcp-servers/cursor-json` (auth: Bearer JWT от `/api/auth/login`):

```json
{
  "cursor_json": "{\"mcpServers\": {\"graph-poc\": {\"url\": \"http://127.0.0.1:8080/\", \"transport\": \"streamable-http\"}}}"
}
```

**Критично: `\"transport\": \"streamable-http\"` обязателен.** Без этого поля entry с голым `url`
мапится в `mode=\"http\"` (legacy SSE-клиент; [tool_configurations.py:1676](../../../src/api/routes/tool_configurations.py))
и discovery падает с «endpoint is unreachable or denied» — FalkorDB-MCPServer legacy SSE не
поддерживает (в его коде только `StdioServerTransport` и `StreamableHTTPServerTransport`).

Эквивалент в UI: войти как tenant-admin `graph_demo` на странице MCP Tools
(`/configurations/mcp-tools`) → **Add & Configure** → редактор **Tenant mcp.json** →
**Save tenant JSON**. JWT задаёт tenant scope; глобального tenant selector нет.

### 4. Проверить результат

- Discovery напрямую: `POST /api/configurations/mcp-tools/mcp-servers/discover` с
  `{"server_id":"graph-poc","mode":"streamable-http","endpoint":"http://127.0.0.1:8080/"}` →
  возвращает 7 инструментов.
- Импортированные инструменты: `GET /api/configurations/mcp-tools/` → 7 записей с id
  `gp_query_graph`, `gp_query_graph_readonly`, `gp_list_graphs`, `gp_delete_graph`,
  `gp_get_graph_schema`, `gp_get_node_schema`, `gp_get_relationship_schema`, все `enabled`.
  (Префикс `gp_` образуется из server_id `graph-poc`.)

### 5. Интеграционный чек (два проекта — один общий граф)

```bash
src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/AppFactory_integration_check.py
```

Оба AppFactory-скрипта (интеграционный чек и LLM e2e) запускать **только против локальной Mongo**
из `src/.env`: `storage.initialize()` выполняет ту же DDL, что и старт backend (индексы), плюс
скрипты создают/удаляют тестовые проекты.

Скрипт вызывает **все 7 инструментов** `gp_*` **продакшен-путём AppFactory** — `MCPToolExecutor.execute_tool`
(тот же код, которым исполняются tool-call'ы агентов: конфиг из `tool_configurations` →
`ExternalMCPClient` по streamable-http → FalkorDB) — от имени двух разных проектов
(`poc-project-a`, `poc-project-b`, создаются и удаляются скриптом).

Каждая проверка выносит вердикт по содержимому ответа (ожидаемая подстрока или пост-условие
отдельным чтением) и по нормализованному статусу: MCP `isError=true` сохраняется
как `status=error` ([external_mcp.py:783](../../../src/tools/external_mcp.py)). Нельзя считать
неудачный MCP-вызов успешным только по transport status.

Результат прогона 2026-07-27 (после доработки по ревью): **13 passed / 0 failed** —
- `gp_query_graph`: проект A пишет в общий `shared-kb` (подтверждено чтением), проект B видит
  запись A, и наоборот — двунаправленный общий доступ;
- `gp_query_graph_readonly`: чтение проектных графов, изоляция (маркер `proj-alpha` не виден в
  `proj-beta`) и негативный тест — CREATE отклонён И узел не создан (пост-условие);
- `gp_get_graph_schema` / `gp_get_node_schema` / `gp_get_relationship_schema`: схема `shared-kb`
  содержит ожидаемые label/тип связи/свойства;
- `gp_delete_graph`: временный граф `poc-tmp-delete` создан, удалён, из `gp_list_graphs` исчез;
- `gp_list_graphs`: все 4 графа PoC на месте.

Примечание: при негативном read-only тесте в stderr может мелькнуть трейс `anyio.BrokenResourceError`
от закрытия streamable-http-сессии — это шум клиентской библиотеки, на вердикты не влияет.

## Найденные грабли (для будущих подключений)

| Симптом | Причина | Решение |
|---|---|---|
| `endpoint host is not allowed` | SSRF-политика блокирует loopback/private | `EXTERNAL_MCP_ALLOW_LOCAL_ENDPOINTS=true` в `src/.env` (локально) |
| `endpoint is unreachable or denied` при живом сервере | Entry без `transport` → legacy SSE-клиент | `"transport": "streamable-http"` в cursor-json |
| `UnicodeEncodeError` при старте backend | Баннер main.py vs cp1251-консоль | `PYTHONUTF8=1` |
| Инструменты не появились после смены transport | Смена transport не триггерит ре-импорт (server unchanged) | Удалить сервер (пустой `mcpServers`) и добавить заново |
| Порт 8010 «держится» после kill | venv-лаунчер Windows спавнит дочерний python; сокет наследуется multiprocessing-воркером | Убивать дерево (`taskkill /T`) или искать воркеры `Get-CimInstance Win32_Process` |

## E2E с настоящим LLM (оговорка снята)

```bash
src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/llm_agent_e2e.py
```

Скрипт крутит стандартный агентный цикл из продакшен-компонентов (`LLMClient` через Bifrost +
`MCPToolExecutor`): LLM получает задание и OpenAI-схемы инструментов `gp_*` (отрендеренные из
их документов в `tool_mcp_configurations`) и **сам решает, что и когда вызвать**.

Модель задаётся переменной `E2E_MODEL` (полезно при смене конфигурации провайдеров на шлюзе:
30.07 прогон повторён с `E2E_MODEL=openrouter/openai/gpt-4.1-mini` — 3/3).

Результат прогона 2026-07-27 (модель `openai/gpt-5-mini` через Bifrost): **3/3** —
- ход 1: LLM сам сгенерировал `gp_query_graph` с MERGE-запросом (2 школы, 2 района, связи);
- ход 2: LLM сам прочитал данные через `gp_query_graph_readonly`;
- ход 3: финальный ответ с верной суммарной вместимостью (1350);
- контрольное чтение мимо LLM подтвердило данные в БД. Граф `llm-e2e` оставлен для осмотра
  в FalkorDB Browser.

Не гонялся только полный workflow-цикл AppFactory (аукцион → фазы → гейты) — он проверяет
оркестрацию, а не графовую интеграцию; сама механика «агент вызывает графовые инструменты»
доказана целиком.
