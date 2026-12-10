# AppFactory-245 — локальная установка FalkorDB demo bundle

Инструкция только для локального стенда. Локальные endpoints AppFactory, FalkorDB, MCP и Mongo
привязаны к loopback `127.0.0.1`; `BIFROST_URL` намеренно указывает на удалённый LLM-шлюз.
Compose-файл — входная документация для локального стека, а не Kubernetes-манифест.

Предусловия: запущен Docker Desktop, подготовлены `src/venv` и `src/.env` по
[локальной инструкции](../../../handbook/getting-started/local-development.md). Если
`src/venv/Scripts/python.exe` отсутствует, сначала завершите установку окружения; команды ниже
предполагают этот путь.

Frontend нужен только для дополнительной визуальной проверки. Для неё заранее установите
зависимости в `src/ui/node_modules`; автоматические bootstrap и runner работают без frontend.

## Порядок запуска

Выполняйте шаги по порядку из корня репозитория. Backend оставьте запущенным в отдельном
терминале; frontend запускайте только если нужна визуальная проверка.

### 1. Compose

```powershell
docker compose -f experiments/graph-database/compose/docker-compose.yml up -d
```

Compose поднимает FalkorDB, FalkorDB-MCPServer и FalkorDB Browser. Данные FalkorDB
хранятся в именованном volume; `down` без `-v` его не удаляет.

### 2. Переменные backend

Проверьте локальный `src/.env` по [локальной инструкции](../../../handbook/getting-started/local-development.md): в нём должны
быть настройки MongoDB и Bifrost. Секреты в этот файл документа не копируйте.

В терминале backend задайте локальные переменные до старта процесса:

```powershell
$env:EXTERNAL_MCP_ALLOW_LOCAL_ENDPOINTS="true"
$env:BIFROST_URL="https://llm2.AppFactory.example.com/v1"
$env:MONGODB_URI="mongodb://127.0.0.1:27017"
$env:MONGODB_DATABASE="synaps"
```

`EXTERNAL_MCP_ALLOW_LOCAL_ENDPOINTS` нужен только для loopback MCP endpoint.

### 3. Backend на 8010 и необязательный frontend на 5173

В том же терминале backend:

```powershell
Set-Location src
$env:API_HOST="127.0.0.1"
$env:API_PORT="8010"
$env:PYTHONUTF8="1"
.\venv\Scripts\python.exe main.py
```

Для дополнительной визуальной проверки запустите frontend в отдельном терминале из корня
репозитория:

```powershell
Set-Location src/ui
$env:VITE_API_TARGET="http://127.0.0.1:8010"
npm run dev
```

Backend API: <http://127.0.0.1:8010/docs>. Если frontend запущен, откройте AppFactory:
<http://127.0.0.1:5173>.

### 4. Учётные данные в текущем PowerShell

В третьем терминале из корня репозитория запросите локальные учётные записи:

```powershell
$env:MONGODB_URI="mongodb://127.0.0.1:27017"
$env:MONGODB_DATABASE="synaps"
$rootCredential = Get-Credential -Message "Local AppFactory root account"
$demoCredential = Get-Credential -Message "Local graph_demo tenant-admin account"
$env:AppFactory_ROOT_EMAIL = $rootCredential.UserName
$env:AppFactory_ROOT_PASSWORD = $rootCredential.GetNetworkCredential().Password
$env:GRAPH_DEMO_EMAIL = $demoCredential.UserName
$env:GRAPH_DEMO_PASSWORD = $demoCredential.GetNetworkCredential().Password
```

`Get-Credential` не помещает введённые значения в историю shell. Переменные существуют только
в текущем процессе PowerShell; после закрытия терминала их нужно запросить снова. Не записывайте
пароли, JWT и ключи в файлы или команды. Команды bootstrap и runner из шагов 5–6 запускайте
в этом же третьем терминале: именно здесь заданы loopback MongoDB-переменные, которые читает runner.

### 5. Bootstrap tenant и конфигурации

```powershell
src/venv/Scripts/python.exe experiments/graph-database/scripts/demo/bootstrap_graph_demo.py
```

Скрипт создаёт или переиспользует tenant `graph_demo`, импортирует Cursor JSON, проверяет ровно
семь включённых `gp_*` tools, затем делает dry-run и только после чистого preview применяет bundle.

Эквивалентный UI-порядок:

1. Откройте <http://127.0.0.1:5173/login> и войдите именно как tenant-admin tenant `graph_demo`
   (учётные данные `$demoCredential`). JWT задаёт tenant scope; глобального переключателя
   tenant в этом UI нет.
2. Откройте AppFactory → **MCP Tools** (`/configurations/mcp-tools`). На странице доступны вкладки
   **Installed tools**, **Add & Configure** и **Import from ZIP**. Выберите **Add & Configure**,
   вставьте содержимое `experiments/graph-database/config/falkordb-mcp.cursor.json` в редактор
   **Tenant mcp.json** и нажмите **Save tenant JSON**. Вкладка **Import from ZIP** для этого
   Cursor JSON не используется.
3. Откройте меню **Configuration** → **Config Bundle** (`/configurations/bundle`), выберите файл
   `experiments/graph-database/config/graph-demo-bundle.json`, нажмите **Preview (dry-run)** и только
   после чистого preview — **Apply**. Tenant-admin видит только свой `graph_demo` tenant;
   отдельного глобального selector нет.

Сначала импортируйте Cursor JSON, затем применяйте Configuration Bundle: bundle V1 не содержит
записи внешних MCP tools.

### 6. Запуск demo workflow

```powershell
src/venv/Scripts/python.exe experiments/graph-database/scripts/demo/run_graph_demo.py
```

Runner дважды запускает `graph_demo_pipeline`, проверяет `graph_write_result` и
`graph_analysis_report` в локальной MongoDB, независимо читает FalkorDB через MCP и проверяет
round-trip dry-run экспортированного bundle.

## Визуальная проверка

Это ручная проверка локального стенда; runner не подменяет UI и Browser evidence.

### AppFactory UI

В выбранном tenant `graph_demo` проверьте:

- включены ровно семь инструментов: `gp_query_graph`, `gp_query_graph_readonly`,
  `gp_list_graphs`, `gp_delete_graph`, `gp_get_graph_schema`, `gp_get_node_schema`,
  `gp_get_relationship_schema`;
- workflow `graph_demo_pipeline` показывает цепочку `graph_writer` → `graph_analyst`;
- проект завершён и в **Chat** виден output analyst;
- ключ `graph_analysis_report` проверяется runner/MongoDB, а не как raw `custom_context` в UI.

### FalkorDB Browser

Откройте <http://127.0.0.1:3000>, подключитесь к `localhost:6379`, выберите граф
`graph-demo-schools` и выполните:

```cypher
MATCH (s:School)-[r:LOCATED_IN]->(d:District) RETURN s, r, d
```

На графе должны быть видны три школы, два района и три связи `LOCATED_IN`.

## Остановка

Остановите backend и, если он был запущен, frontend через `Ctrl+C`. Для остановки только
PoC-стека:

```powershell
docker compose -f experiments/graph-database/compose/docker-compose.yml down
```

Не используйте `down -v`, если нужно сохранить локальные данные FalkorDB.
