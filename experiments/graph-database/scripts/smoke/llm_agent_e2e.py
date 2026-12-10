#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
E2E-тест AppFactory-245 с настоящим LLM: агент сам вызывает графовые MCP-инструменты.

Закрывает оговорку критерия приёмки №2: здесь tool-call'ы генерирует не скрипт, а
реальная LLM (продакшен-компонент LLMClient через Bifrost), получившая задание и
OpenAI-схемы инструментов gp_* из tool_configurations. Исполнение — продакшен-путь
MCPToolExecutor (как в GenericAgent). Скрипт лишь крутит стандартный агентный цикл
"LLM -> tool_calls -> исполнение -> результаты обратно в LLM".

Проверки:
  1. LLM сам сделал хотя бы один tool-call к графу llm-e2e (запись факта).
  2. Данные реально легли в БД (контрольное чтение мимо LLM).
  3. LLM сам прочитал данные из графа и вернул их в финальном ответе.

Граф llm-e2e после прогона НЕ удаляется — его можно посмотреть в FalkorDB Browser.

Запуск из корня репозитория (нужен рабочий Bifrost из src/.env):
    src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/llm_agent_e2e.py

ВНИМАНИЕ: запускать только против ЛОКАЛЬНОЙ Mongo из src/.env — storage.initialize()
выполняет ту же DDL, что и старт backend; скрипт создаёт/удаляет тестовый проект в projects.
Модель переопределяется переменной E2E_MODEL (по умолчанию — default_model клиента).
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

from config.tool_configuration_schema import render_tool_openai_schema, tool_wire_name_from_doc  # noqa: E402
from llm.client import LLMClient  # noqa: E402
from storage.mongo_backend import MongoStorageBackend  # noqa: E402
from tools.mcp_executor import MCPToolExecutor  # noqa: E402

PROJECT_ID = "llm-e2e-project"
GRAPH = "llm-e2e"
TOOL_IDS = ["gp_query_graph", "gp_query_graph_readonly", "gp_list_graphs", "gp_get_graph_schema"]
MAX_TURNS = 8

SYSTEM_PROMPT = (
    "Ты — агент системы AppFactory с доступом к графовой базе знаний (FalkorDB, openCypher). "
    f"Все факты этого проекта храни в графе с именем '{GRAPH}' (параметр graphName). "
    "Чтобы записать или прочитать данные, вызывай инструмент gp_query_graph с Cypher-запросом. "
    "Выполняй задание шаг за шагом, вызывая инструменты, и в конце дай краткий текстовый ответ."
)

TASK = (
    "1) Сохрани в граф знаний два факта: школа 'Школа №5' вместимостью 800 мест находится в районе "
    "'Центральный'; школа 'Школа №12' вместимостью 550 мест находится в районе 'Северный'. "
    "Используй узлы :School {name, capacity} и :District {name}, связь :LOCATED_IN. "
    "2) Затем прочитай из графа все школы с их вместимостью и районами. "
    "3) В финальном ответе перечисли школы с вместимостью и посчитай суммарную вместимость."
)


def tc_fields(tc: object, turn: int, idx: int) -> tuple[str, str, str]:
    """(id, function_name, arguments_json) из tool-call'а — dict ИЛИ pydantic-объект OpenAI SDK."""
    if isinstance(tc, dict):
        fn = tc.get("function") or {}
        return (tc.get("id") or f"call_{turn}_{idx}",
                fn.get("name") or "",
                fn.get("arguments") or "{}")
    fn = getattr(tc, "function", None)
    return (getattr(tc, "id", None) or f"call_{turn}_{idx}",
            getattr(fn, "name", "") or "",
            getattr(fn, "arguments", None) or "{}")


def result_text(res: object) -> str:
    if not isinstance(res, dict):
        return str(res)
    for key in ("result", "content", "data", "output", "text"):
        v = res.get(key)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
    return json.dumps(res, ensure_ascii=False)


async def main() -> int:
    storage = MongoStorageBackend(
        connection_string=os.getenv("MONGODB_URI") or "mongodb://localhost:27017",
        database=os.getenv("MONGODB_DATABASE", "synaps"),
        enable_transactions=os.getenv("MONGODB_ENABLE_TRANSACTIONS", "true").lower() == "true",
    )
    await storage.initialize()

    await storage.projects.update_one(
        {"project_id": PROJECT_ID},
        {"$set": {"project_id": PROJECT_ID, "name": "LLM E2E (AppFactory-245)",
                  "tenant_id": "__default__", "status": "poc"}},
        upsert=True,
    )

    # OpenAI-схемы инструментов — из тех же документов, что видят агенты. MCP-тулы хранятся в
    # коллекции tool_mcp_configurations (в _id — UUIDv7, wire-имя вида gp_* — в поле name);
    # executor резолвит вызов по этому имени.
    docs = {}
    tools_schemas = []
    for tid in TOOL_IDS:
        doc = await storage.db.tool_mcp_configurations.find_one({"name": tid})
        if not doc:
            print(f"[FAIL] инструмент {tid} не найден в tool_mcp_configurations — сначала импортируй сервер graph-poc")
            return 1
        wire = tool_wire_name_from_doc(doc) or tid
        docs[wire] = tid
        tools_schemas.append(render_tool_openai_schema(doc))
    print(f"Инструменты для LLM: {sorted(docs)}")

    llm = LLMClient(model_config_storage=storage)
    executor = MCPToolExecutor(None, storage=storage)
    model = os.getenv("E2E_MODEL") or None  # None -> default_model клиента

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": TASK},
    ]

    graph_tool_calls = 0
    final_answer = ""

    # Счётчики и check() объявлены ДО агентного цикла, чтобы провал «нет финального ответа»
    # из ветки for..else попадал в сводку (находка внешнего ревью PR #121: раньше этот [FAIL]
    # печатался мимо счётчиков).
    passed = failed = 0

    def check(cond: bool, ok_msg: str, fail_msg: str) -> None:
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"[PASS] {ok_msg}")
        else:
            failed += 1
            print(f"[FAIL] {fail_msg}")

    for turn in range(1, MAX_TURNS + 1):
        resp = await llm.chat_completion(messages=messages, model=model,
                                         tools=tools_schemas, tool_choice="auto")
        content = resp.get("content") or ""
        tool_calls = resp.get("tool_calls") or []

        if not tool_calls:
            final_answer = content
            print(f"\n--- Ход {turn}: финальный ответ LLM ---\n{content}\n")
            break

        # Эхо assistant-сообщения с tool_calls в историю (OpenAI-формат)
        norm = [tc_fields(tc, turn, i) for i, tc in enumerate(tool_calls)]
        messages.append({
            "role": "assistant",
            "content": content or None,
            "tool_calls": [
                {"id": cid, "type": "function",
                 "function": {"name": fname, "arguments": fargs}}
                for cid, fname, fargs in norm
            ],
        })

        for cid, fname, fargs in norm:
            try:
                args = json.loads(fargs or "{}")
            except json.JSONDecodeError:
                args = {}
            tool_id = docs.get(fname, fname)
            print(f"Ход {turn}: LLM вызвал {fname}({json.dumps(args, ensure_ascii=False)[:160]})")
            if args.get("graphName") == GRAPH:
                graph_tool_calls += 1
            res = await executor.execute_tool(tool_id, PROJECT_ID, args)
            txt = result_text(res)
            messages.append({
                "role": "tool",
                "tool_call_id": cid,
                "content": txt[:4000],
            })
    else:
        check(False, "", f"LLM не дал финального ответа за {MAX_TURNS} ходов")

    # --- Проверки ---
    check(graph_tool_calls >= 2,
          f"LLM самостоятельно сделал {graph_tool_calls} tool-call(ов) к графу {GRAPH}",
          f"LLM сделал только {graph_tool_calls} tool-call(ов) к графу {GRAPH} (ожидали >=2: запись и чтение)")

    # Контрольное чтение МИМО LLM: данные реально в БД
    res = await executor.execute_tool(
        "gp_query_graph_readonly", PROJECT_ID,
        {"graphName": GRAPH,
         "query": "MATCH (s:School)-[:LOCATED_IN]->(d:District) RETURN s.name AS school, s.capacity AS cap, d.name AS district ORDER BY school"},
    )
    txt = result_text(res)
    check("Школа №5" in txt and "800" in txt and "Школа №12" in txt and "550" in txt,
          "контрольное чтение мимо LLM: обе школы с вместимостью и районами лежат в БД",
          f"контрольное чтение: данных нет или неполные: {txt[:300]}")

    check(("1350" in final_answer) or ("1 350" in final_answer),
          "финальный ответ LLM содержит верную суммарную вместимость (1350) — агент реально прочитал граф",
          f"в финальном ответе нет суммы 1350: {final_answer[:300]}")

    await storage.projects.delete_many({"project_id": PROJECT_ID})
    print(f"\n(граф {GRAPH} оставлен в БД — посмотри его в FalkorDB Browser; тестовый проект удалён из Mongo)")
    print(f"\n=== ИТОГО: {passed} passed / {failed} failed ===")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(asyncio.run(main()))
