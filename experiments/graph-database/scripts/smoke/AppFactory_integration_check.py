#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Интеграционный чек AppFactory-245: вызов инструментов graph-poc через продакшен-путь AppFactory.

Проверяет критерии приёмки на уровне механики AppFactory (тот же код-путь, которым
исполняется tool-call агента: MCPToolExecutor.execute_tool -> external MCP по
streamable-http -> FalkorDB):

  1. ВСЕ 7 инструментов graph-poc (gp_*) из tool_configurations реально исполняются
     продакшен-путём (query_graph, query_graph_readonly, list_graphs, delete_graph,
     get_graph_schema, get_node_schema, get_relationship_schema).
  2. ДВА РАЗНЫХ проекта AppFactory работают с ОДНИМ общим графом (shared-kb):
     проект A пишет -> проект B читает, и наоборот.
  3. Проектные графы выбираются явно (graphName в каждом вызове), изоляция соблюдена.

ВАЖНО о вердиктах: транспортный слой AppFactory (external_mcp._normalize_stdio_result)
всегда возвращает {"status": "success", ...} и НЕ пробрасывает isError из MCP-ответа,
поэтому status как признак успеха бесполезен (мёртвая ветка — находка независимого
ревью). Каждая проверка здесь выносит вердикт ТОЛЬКО по содержимому ответа
(ожидаемая подстрока / пост-условие отдельным чтением), а тексты, похожие на ошибки
("Failed to execute", "ERR "), трактуются как провал.

Предпосылки: PoC-стек поднят (compose), смоук full прогнан (графы существуют),
MCP-сервер graph-poc импортирован через cursor-json (см. 04-AppFactory-integration.md).

ВНИМАНИЕ: запускать только против ЛОКАЛЬНОЙ Mongo из src/.env — storage.initialize()
выполняет ту же DDL, что и старт backend (создание/пересоздание индексов), плюс скрипт
создаёт и удаляет тестовые проекты в коллекции projects.

Запуск из корня репозитория:
    src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/AppFactory_integration_check.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SRC = REPO_ROOT / "src"
sys.path.insert(0, str(SRC))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(SRC / ".env")

from storage.mongo_backend import MongoStorageBackend  # noqa: E402
from tools.mcp_executor import MCPToolExecutor  # noqa: E402

PROJECT_A = "poc-project-a"
PROJECT_B = "poc-project-b"
SHARED_GRAPH = "shared-kb"
TMP_GRAPH = "poc-tmp-delete"  # временный граф для проверки gp_delete_graph

# Маркеры текстовых ошибок САМОЙ БД (FalkorDB отвечает "ERR ...", "Failed to execute ...").
# Отказы транспорта/executor'а AppFactory ловятся НЕ здесь, а структурно в call() по
# res["status"] == "error" (см. ниже) — внешнее ревью PR #121 показало, что текстовые маркеры
# конверт ошибки executor'а не ловят ({"status": "error", ...} сериализуется как '"error":',
# без совпадения с 'error:'), и три проверки давали ложный PASS при погашенном стенде.
EXECUTOR_ERROR_PREFIX = "EXECUTOR_ERROR:"
ERROR_MARKERS = ("failed to execute", "err ", "error:", "unauthorized", "not found",
                 EXECUTOR_ERROR_PREFIX.lower())


class Reporter:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def ok(self, msg: str) -> None:
        self.passed += 1
        print(f"[PASS] {msg}")

    def fail(self, msg: str) -> None:
        self.failed += 1
        print(f"[FAIL] {msg}")

    def summary(self) -> int:
        print(f"\n=== ИТОГО: {self.passed} passed / {self.failed} failed ===")
        return 0 if self.failed == 0 else 1


def result_text(res: dict) -> str:
    """Достаёт текст из результата execute_tool, не завися от точной формы."""
    if not isinstance(res, dict):
        return str(res)
    for key in ("result", "content", "data", "output", "text"):
        v = res.get(key)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
    return json.dumps(res, ensure_ascii=False)


def looks_like_error(txt: str) -> bool:
    low = txt.lower()
    return any(m in low for m in ERROR_MARKERS)


async def call(executor: MCPToolExecutor, project_id: str, tool: str, params: dict) -> str:
    """Вызов инструмента продакшен-путём; возвращает текст ответа.

    Структурная проверка ДО любого текстового матчинга: ``status == "error"`` приходит
    как из error-конверта executor'а, так и из проброшенного ``isError`` внешнего MCP.
    Возвращаем текст с префиксом EXECUTOR_ERROR_PREFIX, который looks_like_error()
    гарантированно считает провалом."""
    try:
        res = await executor.execute_tool(tool, project_id, params)
    except asyncio.CancelledError:
        # Живой прогон против погашенного стенда показал: транспорт (anyio cancel scope в
        # external_mcp._connect_streamable_http) роняет CancelledError, который НЕ ловится
        # `except Exception` в executor'е и убивал скрипт без сводки. Здесь скрипт
        # однозадачный, поэтому трактуем как провал вызова, а не как отмену самого чека.
        return f"{EXECUTOR_ERROR_PREFIX} transport cancelled (стенд недоступен?) tool={tool}"
    except Exception as exc:  # noqa: BLE001 - любой отказ вызова = провал проверки, не краш чека
        return f"{EXECUTOR_ERROR_PREFIX} {type(exc).__name__}: {exc} (tool={tool})"
    if isinstance(res, dict) and str(res.get("status") or "").lower() == "error":
        return f"{EXECUTOR_ERROR_PREFIX} {res.get('error')!r} (tool_id={res.get('tool_id')})"
    return result_text(res)


async def qg(executor: MCPToolExecutor, project_id: str, graph: str, query: str) -> str:
    return await call(executor, project_id, "gp_query_graph",
                      {"graphName": graph, "query": query})


async def main() -> int:
    rep = Reporter()

    storage = MongoStorageBackend(
        connection_string=os.getenv("MONGODB_URI") or "mongodb://localhost:27017",
        database=os.getenv("MONGODB_DATABASE", "synaps"),
        enable_transactions=os.getenv("MONGODB_ENABLE_TRANSACTIONS", "true").lower() == "true",
    )
    await storage.initialize()

    # Два минимальных проекта AppFactory (upsert, tenant по умолчанию — как у импортированных gp_* тулов).
    for pid, name in ((PROJECT_A, "PoC Project A"), (PROJECT_B, "PoC Project B")):
        await storage.projects.update_one(
            {"project_id": pid},
            {"$set": {"project_id": pid, "name": name, "tenant_id": "__default__",
                      "status": "poc", "description": "AppFactory-245 integration check"}},
            upsert=True,
        )
    rep.ok(f"проекты {PROJECT_A} и {PROJECT_B} созданы/обновлены в Mongo")

    executor = MCPToolExecutor(None, storage=storage)

    try:
        # --- [gp_query_graph] Проект A пишет в ОБЩИЙ граф; вердикт — по немедленному чтению от A ---
        await qg(executor, PROJECT_A, SHARED_GRAPH,
                 "MERGE (n:CrossProject {writtenBy:'poc-project-a'}) SET n.check = 'a->shared'")
        txt = await qg(executor, PROJECT_A, SHARED_GRAPH,
                       "MATCH (n:CrossProject {writtenBy:'poc-project-a'}) RETURN n.check AS check")
        if "a->shared" in txt and not looks_like_error(txt):
            rep.ok(f"{PROJECT_A}: запись в общий {SHARED_GRAPH} подтверждена чтением (gp_query_graph)")
        else:
            rep.fail(f"{PROJECT_A}: запись в {SHARED_GRAPH} не подтвердилась: {txt[:300]}")

        # --- Проект B ЧИТАЕТ запись проекта A из общего графа ---
        txt = await qg(executor, PROJECT_B, SHARED_GRAPH,
                       "MATCH (n:CrossProject {writtenBy:'poc-project-a'}) RETURN n.check AS check")
        if "a->shared" in txt and not looks_like_error(txt):
            rep.ok(f"{PROJECT_B}: видит запись проекта A в общем графе (check='a->shared')")
        else:
            rep.fail(f"{PROJECT_B}: не видит запись проекта A: {txt[:300]}")

        # --- Обратное направление: B пишет, A читает ---
        await qg(executor, PROJECT_B, SHARED_GRAPH,
                 "MERGE (n:CrossProject {writtenBy:'poc-project-b'}) SET n.check = 'b->shared'")
        txt = await qg(executor, PROJECT_A, SHARED_GRAPH,
                       "MATCH (n:CrossProject {writtenBy:'poc-project-b'}) RETURN n.check AS check")
        if "b->shared" in txt and not looks_like_error(txt):
            rep.ok(f"{PROJECT_A}: видит запись проекта B (двунаправленный общий доступ)")
        else:
            rep.fail(f"обратное направление B->A через {SHARED_GRAPH} не сработало: {txt[:300]}")

        # --- [gp_query_graph_readonly] чтение проектного графа + изоляция ---
        txt = await call(executor, PROJECT_A, "gp_query_graph_readonly",
                         {"graphName": "proj-alpha", "query": "MATCH (n:AlphaOnly) RETURN count(n) AS cnt"})
        if '"cnt": 1' in txt.replace("'", '"') and not looks_like_error(txt):
            rep.ok(f"{PROJECT_A}: gp_query_graph_readonly читает proj-alpha (маркер AlphaOnly найден)")
        else:
            rep.fail(f"{PROJECT_A}: gp_query_graph_readonly proj-alpha: {txt[:300]}")

        txt = await call(executor, PROJECT_B, "gp_query_graph_readonly",
                         {"graphName": "proj-beta", "query": "MATCH (n:AlphaOnly) RETURN count(n) AS cnt"})
        if '"cnt": 0' in txt.replace("'", '"') and not looks_like_error(txt):
            rep.ok(f"{PROJECT_B}: в proj-beta маркера proj-alpha нет (изоляция графов)")
        else:
            rep.fail(f"{PROJECT_B}: изоляция proj-beta: {txt[:300]}")

        # --- [gp_query_graph_readonly] негативный тест: CREATE должен быть отвергнут ---
        txt = await call(executor, PROJECT_A, "gp_query_graph_readonly",
                         {"graphName": "proj-alpha", "query": "CREATE (:ShouldNotExistSyn {x:1})"})
        post = await qg(executor, PROJECT_A, "proj-alpha",
                        "MATCH (n:ShouldNotExistSyn) RETURN count(n) AS cnt")
        rejected = looks_like_error(txt) or "ro_query" in txt.lower() or "read-only" in txt.lower()
        node_absent = '"cnt": 0' in post.replace("'", '"')
        if rejected and node_absent:
            rep.ok("gp_query_graph_readonly отклонил CREATE, узел не создан (read-only enforcement)")
        else:
            rep.fail(f"read-only enforcement: rejected={rejected}, node_absent={node_absent} (raw={txt[:200]})")

        # --- [gp_get_graph_schema / gp_get_node_schema / gp_get_relationship_schema] ---
        txt = await call(executor, PROJECT_A, "gp_get_graph_schema", {"graphName": SHARED_GRAPH})
        if ("Doc" in txt and "REFERENCES" in txt) and not looks_like_error(txt):
            rep.ok("gp_get_graph_schema: схема shared-kb содержит Doc и REFERENCES")
        else:
            rep.fail(f"gp_get_graph_schema: {txt[:300]}")

        txt = await call(executor, PROJECT_A, "gp_get_node_schema",
                         {"graphName": SHARED_GRAPH, "label": "Doc"})
        # Позитивное условие — конкретное свойство посеянной схемы Doc ("title").
        # Слово "status" из условия убрано: оно встречается и как КЛЮЧ конверта ошибки
        # executor'а и давало ложный PASS (находка внешнего ревью PR #121).
        if "title" in txt and not looks_like_error(txt):
            rep.ok("gp_get_node_schema(Doc): свойство title посеянной схемы видно")
        else:
            rep.fail(f"gp_get_node_schema: {txt[:300]}")

        txt = await call(executor, PROJECT_A, "gp_get_relationship_schema",
                         {"graphName": SHARED_GRAPH, "relationshipType": "REFERENCES"})
        # Позитивное условие: в ответе схемы должен фигурировать сам тип связи.
        if "REFERENCES" in txt and not looks_like_error(txt):
            rep.ok("gp_get_relationship_schema(REFERENCES): тип связи присутствует в ответе схемы")
        else:
            rep.fail(f"gp_get_relationship_schema: {txt[:300]}")

        # --- [gp_delete_graph] на временном графе + [gp_list_graphs] до/после ---
        await qg(executor, PROJECT_A, TMP_GRAPH, "CREATE (:Tmp {x:1})")
        txt = await call(executor, PROJECT_A, "gp_list_graphs", {})
        if TMP_GRAPH in txt:
            rep.ok(f"gp_list_graphs: временный граф {TMP_GRAPH} создан и виден")
        else:
            rep.fail(f"gp_list_graphs: {TMP_GRAPH} не появился: {txt[:300]}")

        txt = await call(executor, PROJECT_A, "gp_delete_graph",
                         {"graphName": TMP_GRAPH, "confirmDelete": True})
        after = await call(executor, PROJECT_A, "gp_list_graphs", {})
        # «Графа нет в списке» доказательно только если список реально получен: требуем,
        # чтобы в after присутствовали все 4 графа PoC (иначе after может быть конвертом
        # ошибки, в котором TMP_GRAPH отсутствует тривиально — находка внешнего ревью).
        list_is_real = all(g in after for g in ("proj-alpha", "proj-beta", "shared-kb", "shared-ontology"))
        if list_is_real and TMP_GRAPH not in after and not looks_like_error(txt) and not looks_like_error(after):
            rep.ok(f"gp_delete_graph: {TMP_GRAPH} удалён; list_graphs валиден (4 графа PoC на месте)")
        else:
            rep.fail(f"gp_delete_graph: до='{txt[:120]}', после list: {after[:200]}")

        # --- [gp_list_graphs] все 4 графа PoC на месте ---
        if all(g in after for g in ("proj-alpha", "proj-beta", "shared-kb", "shared-ontology")):
            rep.ok("gp_list_graphs: все 4 графа PoC видны через AppFactory-executor")
        else:
            rep.fail(f"gp_list_graphs: не все графы PoC на месте: {after[:300]}")

    finally:
        # Cleanup: тестовые узлы и тестовые проекты (временный граф удалён самим тестом).
        try:
            await qg(executor, PROJECT_A, SHARED_GRAPH, "MATCH (n:CrossProject) DELETE n")
        except Exception:
            pass
        await storage.projects.delete_many({"project_id": {"$in": [PROJECT_A, PROJECT_B]}})
        print("(cleanup: узлы CrossProject удалены, тестовые проекты удалены из Mongo)")

    return rep.summary()


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(asyncio.run(main()))
