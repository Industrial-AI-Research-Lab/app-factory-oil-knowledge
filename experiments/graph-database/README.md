# Graph database PoC — FalkorDB + FalkorDB-MCPServer

**Цель:** подобрать для агентов AppFactory изменяемую property-graph БД с доступом через MCP:
несколько изолированных графов на проекты плюс общие графы, только готовые self-hosted
решения, без собственного MCP-адаптера.

**Статус:** завершён, решение принято — FalkorDB `v4.20.1` + официальный `falkordb/mcpserver:1.3.0`.
Этот стек используют [OSDU knowledge graph](../osdu-knowledge-graph/README.md) и
[расширенный граф Volve](../osdu-kg-extended/README.md).

**Last verified:** 2026-07-27, Windows 11, Docker 29.3.1 / Compose v5.1.1; 30.07 повторён LLM e2e.

## Итог

| Проверка | Результат |
|---|---|
| Смоук MCP: 7 инструментов, CRUD узлов и рёбер, поиск, обход, изоляция ×4 графа, read-only enforcement | 28/28 |
| Persistence после `restart` и после `down` + `up` | 9/9 и 9/9 |
| Интеграция с AppFactory: все 7 инструментов `gp_*` продакшен-путём, два проекта на одном общем графе | 13/13 |
| E2E с настоящим LLM через Bifrost: модель сама генерирует Cypher tool-call | 3/3 |
| Воспроизводимость инструкции независимым прогоном с нуля | подтверждена |

Почему FalkorDB и чем не подошли Neo4j, Memgraph, Dgraph, Kuzu, Apache AGE, NebulaGraph,
JanusGraph, ArangoDB и Graphiti — в [notes/00-decision-brief.md](notes/00-decision-brief.md).

## Структура

| Путь | Содержимое |
|---|---|
| [notes/](notes/) | Исследование и решение: [бриф](notes/00-decision-brief.md), [лонг-лист](notes/01-research-longlist.md), [сравнение и выбор](notes/02-comparison-and-choice.md), [PoC-ранбук](notes/03-poc-runbook.md), [подключение к AppFactory](notes/04-AppFactory-integration.md), [чек-лист приёмки](notes/05-acceptance-checklist.md), [локальная установка demo bundle](notes/install-local.md) |
| [scripts/smoke/](scripts/smoke/) | `smoke_mcp.py` — смоук MCP по фазам; `AppFactory_integration_check.py` — вызов инструментов продакшен-путём AppFactory; `llm_agent_e2e.py` — e2e с LLM |
| [scripts/demo/](scripts/demo/) | `bootstrap_graph_demo.py`, `run_graph_demo.py` и helpers `local_api.py`, `local_mongo.py`; их переиспользует OSDU-эксперимент |
| [config/](config/) | `falkordb-mcp.cursor.json` — регистрация MCP в AppFactory; `graph-demo-bundle.json` — config bundle tenant `graph_demo` |
| [compose/](compose/) | `docker-compose.yml` — FalkorDB, MCP-сервер и FalkorDB Browser на `127.0.0.1` |

## Запуск

Команды из корня репозитория; нужны Docker Desktop и `src/venv` по
[локальной инструкции](../../handbook/getting-started/local-development.md).

```powershell
docker compose -f experiments/graph-database/compose/docker-compose.yml up -d
src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/smoke_mcp.py --phase full
```

Фазы смоука, проверка persistence и cleanup — в [notes/03-poc-runbook.md](notes/03-poc-runbook.md).
Подключение к локальному backend и demo workflow `graph_demo_pipeline` —
[notes/install-local.md](notes/install-local.md) и [notes/04-AppFactory-integration.md](notes/04-AppFactory-integration.md).
Контрактные тесты demo-скриптов: из `src` — `pytest tests/test_graph_demo_*.py -q`.

## Известные ограничения

- Изоляция графов — соглашение об именовании (`proj-*` / `shared-*`) и граница движка; прав
  доступа per-graph нет, `MCP_API_KEY` — токен на весь сервер.
- Лицензия БД SSPL: внутреннее self-hosted использование свободно; продажа БД как сервиса
  потребует коммерческого соглашения.
- Volume FalkorDB монтируется в `/var/lib/falkordb/data`, а не в `/data` из вендорского compose;
  иначе данные теряются после `down` + `up`.
