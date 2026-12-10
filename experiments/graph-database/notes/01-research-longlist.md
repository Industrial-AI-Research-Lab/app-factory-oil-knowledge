# AppFactory-245 — Лонг-лист кандидатов: property-graph БД с MCP-доступом

Дата ресёрча: 2026-07-27. Методика: четыре независимых веб-ресёрч-потока (по типам решений и семействам БД) + независимый фактчек ключевых утверждений по первоисточникам (исходники, файлы лицензий, GitHub API, Docker Hub API). Все факты снабжены ссылками; неподтверждённое помечено.

## Критерии отбора (из тикета + ограничения AppFactory)

1. Property-graph, изменяемая: CRUD узлов и рёбер через MCP-инструменты.
2. Self-hosted, готовые Docker-образы; собственный MCP-адаптер не разрабатываем.
3. Несколько изолированных графов в одном развёртывании (проектные + общие) — **бесплатно**, без Enterprise-лицензии.
4. Явный выбор целевого графа через MCP (идеал — параметр каждого вызова).
5. Поиск по свойствам + запросы с обходом графа.
6. Persistence через volume.
7. Транспорт MCP: **stdio или streamable-http** — ровно то, что поддерживает подключение внешних MCP в AppFactory (`src/tools/external_mcp.py`; legacy GET-only SSE не поддерживается).
8. Допустимая лицензия (внутреннее self-hosted использование).
9. Живой проект (не архив, свежие релизы).

---

## Кандидат 1: FalkorDB + FalkorDB-MCPServer ✅ (победитель)

Связка «БД-контейнер + MCP-контейнер» от одного вендора; оба репозитория в org `FalkorDB`, MCP-сервер официальный.

- **Лицензии:** БД — SSPL-1.0 (внутреннее использование свободно; ограничение касается только предоставления самой БД как сервиса третьим лицам); MCP-сервер — MIT. GitHub помечает лицензию БД «Other/NOASSERTION» лишь потому, что SSPL не одобрена OSI и не распознаётся детектором.
- **Образы и persistence:** Docker image БД — `falkordb/falkordb:v4.20.1`; Docker image MCP-сервера —
  `falkordb/mcpserver:1.3.0` (без `v`);
  Git release tag этого образа — `v1.3.0`. Проверенный локальный Compose монтирует
  `falkordb-data:/var/lib/falkordb/data`. Исторический vendor compose использовал `/data`, но этот
  путь не скопирован: PoC доказал потерю persistence после пересоздания контейнера. Причина и
  проверенный вариант зафиксированы в [03-poc-runbook.md](03-poc-runbook.md) и локальном Compose.
- **Транспорт:** stdio (default) и streamable-http (`MCP_TRANSPORT=http`); в исходнике `src/index.ts` импортируются только `StdioServerTransport` и `StreamableHTTPServerTransport` — legacy SSE отсутствует. Опциональный Bearer `MCP_API_KEY`.
- **Мульти-граф:** нативный и бесплатный, без Enterprise-гейта — прямая цитата вендора: «The multigraph feature is fully available in the open-source version without distinction from the managed service»; заявлено 10 000+ изолированных графов на деплой. Каждый граф — отдельный объект в keyspace (Redis-модуль).
- **Выбор графа через MCP:** `graphName` — **обязательный** параметр в схеме инструментов (`required: ["graphName", "query"]` и т.п. в `src/mcp/tools.ts`); пропустить его невозможно на уровне протокола.
- **Инструменты (7):** `query_graph`, `query_graph_readonly` (форсит `GRAPH.RO_QUERY`), `list_graphs`, `delete_graph` (требует литеральный `confirmDelete: true`), `get_graph_schema`, `get_node_schema`, `get_relationship_schema`.
- **CRUD/поиск/обход:** openCypher целиком через `query_graph` (create/merge/set/delete/match, variable-length paths, shortest path).
- **Живость:** БД 4831★, релиз и коммиты июль-2026; MCP-сервер 38★, коммит 2026-07-27 (в день ресёрча).
- **Минусы:** MCP-сервер молодой (v1.x, 21 открытый issue) — фиксировать версию тегом, не `latest`; встроенной аутентификации нет (`MCP_API_KEY` опционален) — держать в приватной сети; расхождение в доке (README говорит про порт 3000, compose использует 8080 — 3000 занят web-UI БД).
- Ссылки: <https://github.com/FalkorDB/FalkorDB> · <https://github.com/FalkorDB/FalkorDB-MCPServer> · <https://docs.falkordb.com/References/license.html> · <https://www.falkordb.com/news-updates/multigraph-topology-isolation-linear-scale> · <https://hub.docker.com/r/falkordb/falkordb>

## Кандидат 2: ArangoDB + community MCP (запасной)

- **Лицензии:** исходники с 3.12 — BUSL-1.1 (Additional Use Grant прямо разрешает «internally in production»); **официальные Docker-образы** — ArangoDB Community Edition License: внутреннее использование бесплатно, но лимит **менее 100 GB** данных на кластер (принудительный: предупреждения → read-only → выключение), лицензия отзывная, с правом аудита. MCP-серверы: `PCfVW/mcp-arangodb-async` — Apache-2.0; `ravenwits/mcp-server-arangodb` — MIT.
- **Мульти-база:** нативная и бесплатная (несколько БД на инстанс + именованные графы внутри БД).
- **Выбор через MCP:** у `PCfVW/mcp-arangodb-async` — лучший в классе: параметр `database` в каждом из 32+ дата-тулов + «фокусная» БД через `arango_set_focused_database`; 46 инструментов, включая отдельные CRUD, traverse, shortest-path, explain/profile, backup.
- **Минусы (решающие):** полнофункциональный MCP — сторонний проект с 3★, одним мейнтейнером и полугодом тишины, без готового образа; сервер из официального каталога вендора (`ravenwits`) функционально слабее (только stdio, выбор БД только env на старте); потолок 100 GB + отзывность лицензии.
- Ссылки: <https://github.com/arangodb/arangodb/blob/devel/LICENSE> · <https://arangodb.com/community-license> · <https://github.com/PCfVW/mcp-arangodb-async> · <https://github.com/ravenwits/mcp-server-arangodb>

## Кандидат 3: Graphiti (getzep) + официальный MCP (вариант «с семантикой»)

Knowledge-graph memory поверх Neo4j/FalkorDB; вариант «единый контейнер» существует (образ `zepai/knowledge-graph-mcp` = FalkorDB+MCP в одном).

- **Лицензии:** Apache-2.0 (ядро и MCP). Бэкенд на выбор: Neo4j CE (GPL-3.0) или FalkorDB (SSPL-1.0).
- **Транспорт:** http = streamable HTTP (default, рекомендован), stdio поддержан, sse — deprecated.
- **Изоляция:** `group_id`/`group_ids` — параметр большинства инструментов (`add_memory`, `search_nodes`, `search_memory_facts`, `clear_graph`, `add_triplet`…), поверх одной физической БД. **Но параметр опциональный** — при пропуске молча уходит в дефолтный неймспейс `main`; часть инструментов работает по голому `uuid` вообще без group_id. Изоляция — соглашение, а не граница.
- **LLM-зависимость: обязательная.** Даже `add_triplet` генерирует эмбеддинги (`generate_name_embedding`, `create_entity_edge_embeddings` в `graphiti_core/graphiti.py`); при не заданных клиентах подставляются `OpenAIClient()`/`OpenAIEmbedder()` и требуется `OPENAI_API_KEY`. Чистого CRUD без LLM нет.
- **Живость:** 29 243★, коммиты июль-2026; но готовый образ `zepai/knowledge-graph-mcp:latest` отстаёт от кода на ~4 месяца.
- **Итог:** не для этой задачи (нужен голый property-graph CRUD без LLM-налога на каждую запись), но лучший кандидат, если в будущем понадобится семантическая память (bi-temporal граф, дедупликация сущностей, community summaries).
- Ссылки: <https://github.com/getzep/graphiti> · <https://github.com/getzep/graphiti/tree/main/mcp_server/docker> · <https://hub.docker.com/r/zepai/knowledge-graph-mcp>

## Кандидат 4: Cognee + cognee-mcp

- Apache-2.0, очень живой (29 422★). Изоляция через `dataset_name`, у Kuzu-бэкенда — физическая (отдельная БД на dataset при `ENABLE_BACKEND_ACCESS_CONTROL`).
- **Минусы (решающие):** дефолтный движок Kuzu архивирован апстримом (2025-10-10); физическая изоляция официально не работает на Neo4j-бэкенде (issue #2103); LLM-ключ обязателен; в compose дефолтный транспорт — legacy SSE (надо переопределять), у Neo4j-профиля не объявлен volume.
- Ссылки: <https://github.com/topoteretes/cognee> · <https://github.com/topoteretes/cognee/issues/2103>

## Отсеянные по главному критерию (мульти-граф платный)

| БД | Факт | Первоисточник |
|---|---|---|
| **Neo4j CE** | «Installations of Community Edition can have exactly one standard database» — multi-database только Enterprise. Официальный MCP `mcp-neo4j-cypher` (MIT, Labs) выбирает БД один раз на старте через env `NEO4J_DATABASE` | Operations Manual, Database administration; <https://github.com/neo4j-contrib/mcp-neo4j> |
| **Memgraph** | Multi-tenancy в таблице Enterprise-функций; их MCP умеет `use_database()` на лету, но в Community переключаться не между чем | <https://memgraph.com/docs/database-management/enabling-memgraph-enterprise> |
| **Dgraph** | Enterprise-фичи (включая namespaces) включены 30 дней в новом кластере, затем отключаются без лицензии; «free forever» из превью-анонса v25 не подтверждается докой стабильного релиза. MCP при этом официальный (встроен в бинарник, stdio) | <https://docs.dgraph.io/installation/configuration/license/> |

## Отсеянные по другим причинам

| Кандидат | Причина |
|---|---|
| **Kuzu + kuzu-mcp-server** | Оба репозитория архивированы (последний push 2025-10-10, `archived: true` в GitHub API), компания свернула проект. Вдобавок MCP-сервер и не давал мульти-графа (один файл БД на процесс через env) |
| **Apache AGE** | БД идеальна (Apache-2.0, мульти-граф нативный, Enterprise-версии не существует), но весь MCP-слой — три хоббийных проекта (0–4★): `rioriost/age_mcp_server` помечен автором «Obsoleted», `veloper/agemcp` без произвольного Cypher (активность 2 дня), `neftedollar/age-mcp` — 9 дней активности, 0★ |
| **NebulaGraph** | Spaces бесплатны, но минимальный кластер 7–9 контейнеров; единственный MCP (`nebula-contrib`, 28★) заморожен с 2025-03; выбор space через MCP не подтверждён |
| **JanusGraph** | Мульти-граф бесплатен, но единственный живой MCP (`kpritam/gremlin-mcp`, generic Gremlin) не имеет механизма выбора графа; тяжёлый выбор storage-backend |
| **mcp-neo4j-memory** (+форки) | Флаг `--namespace` только переименовывает инструменты (`myapp-read_graph`), данные не тегируются и не фильтруются — изоляции нет, косметика |
| **mem0 / OpenMemory** | OpenMemory MCP официально сворачивается («Sunsetting Notice» в README); официального MCP-пути к self-hosted graph-памяти нет |
| **Zep CE** | Self-hosted редакция официально прекращена (апрель 2025); преемник — Graphiti (уже в списке) |
| **reference «memory» (modelcontextprotocol/servers)** | Не БД: хранение в JSONL-файле, изоляции нет |
| **Amazon Neptune MCP** | Managed-only AWS, не self-hosted |

Скан каталогов (Docker MCP Catalog, реестр modelcontextprotocol, Smithery, Glama; mcp.so отдал 403 — перекрыт косвенно) других жизнеспособных кандидатов не дал (остальные совпадения — нишевые/неподтверждённые однодневки: `itseasy21/mcp-knowledge-graph`, `aiuluna/knowledge-graph-mcp`, Grimoire и т.п.).
