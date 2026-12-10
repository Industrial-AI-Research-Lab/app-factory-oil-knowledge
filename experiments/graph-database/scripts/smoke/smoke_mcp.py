#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Смоук-тест AppFactory-245 для PoC-стека FalkorDB + официальный FalkorDB-MCPServer.

Подключается к MCP-серверу по streamable-HTTP транспорту (пакет ``mcp``, официальный
python-SDK: mcp.client.streamable_http.streamablehttp_client + mcp.ClientSession) и
прогоняет проверки из трёх независимых фаз:

  full                - список инструментов, сев данных в 4 изолированных графа,
                        CRUD-цикл, поиск по свойству, обход (variable-length + shortestPath),
                        проверка изоляции графов, list_graphs, негативный тест read-only
                        enforcement, запись маркера персистентности в каждый граф.
  verify-persistence  - гоняется ПОСЛЕ docker compose restart (или down без -v + up):
                        проверяет, что все 4 графа и их маркеры/счётчики пережили рестарт.
  cleanup             - удаляет все 4 графа PoC (delete_graph с confirmDelete=true).

Каждая проверка печатает один [PASS]/[FAIL] с кратким фактом. Формат ответа MCP-тулов
(TextContent с JSON внутри) разбирается устойчиво: сперва json.loads, при неудаче —
работаем с сырым текстом и не падаем. Вывод — только ASCII-маркеры (без эмодзи),
пригодно для консоли Windows с любой кодовой страницей.

Пример запуска (из корня репозитория, python-окружение из src/):
    src/venv/Scripts/python.exe experiments/graph-database/scripts/smoke/smoke_mcp.py --phase full
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Optional

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.exceptions import McpError

# Корневой URL MCP-сервера. Подтверждено чтением src/index.ts в репозитории FalkorDB-MCPServer:
# сервер обрабатывает HTTP-запрос по методу (POST/GET/DELETE) и заголовку mcp-session-id,
# путь (req.url) НЕ проверяется вообще — выделенного /mcp-пути в коде нет. Корень и есть эндпоинт.
DEFAULT_URL = "http://127.0.0.1:8080/"

# Полный набор инструментов сервера (7 штук), см. src/mcp/tools.ts вендора.
EXPECTED_TOOLS = {
    "query_graph",
    "query_graph_readonly",
    "list_graphs",
    "delete_graph",
    "get_graph_schema",
    "get_node_schema",
    "get_relationship_schema",
}

PROJECT_GRAPHS = ["proj-alpha", "proj-beta"]
SHARED_GRAPHS = ["shared-kb", "shared-ontology"]
ALL_GRAPHS = PROJECT_GRAPHS + SHARED_GRAPHS

# Фиксированное значение по умолчанию для маркера персистентности — если пользователь не передаст
# --stamp явно ни в full, ни в verify-persistence, значения всё равно совпадут между двумя запусками.
DEFAULT_STAMP = "AppFactory-245-poc-marker"


# --------------------------------------------------------------------------------------
# Учёт результатов
# --------------------------------------------------------------------------------------


class Reporter:
    """Копит PASS/FAIL, печатает построчно, в конце выводит сводку и код возврата."""

    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def ok(self, message: str) -> None:
        self.passed += 1
        print(f"[PASS] {message}")

    def fail(self, message: str) -> None:
        self.failed += 1
        print(f"[FAIL] {message}")

    def summary(self) -> None:
        total = self.passed + self.failed
        print(f"\n=== ИТОГО: {self.passed} passed / {self.failed} failed (всего проверок: {total}) ===")

    def exit_code(self) -> int:
        return 0 if self.failed == 0 else 1


# --------------------------------------------------------------------------------------
# Разбор ответов MCP-тулов (content-блоки с TextContent, внутри которого JSON или plain text)
# --------------------------------------------------------------------------------------


def extract_text(result: Any) -> str:
    """Склеивает текст всех content-блоков ответа в одну строку. Не падает на пустом/чужом формате."""
    parts = []
    content = getattr(result, "content", None) or []
    for block in content:
        text = getattr(block, "text", None)
        parts.append(text if text is not None else str(block))
    return "\n".join(parts).strip()


def parse_json_loose(text: str) -> Optional[Any]:
    """Пробует json.loads; при неудаче возвращает None — вызывающий код тогда работает с сырым текстом."""
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def rows_of(data: Any) -> Optional[list]:
    """Достаёт список строк результата query_graph/query_graph_readonly (поле "data" по факт-чеку
    исходников falkordb.service.ts: query_graph tools.ts читают именно result.data). Устойчиво
    к None/другой форме — тогда вызывающий код должен опираться на сырой текст."""
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    if isinstance(data, list):
        return data
    return None


def first_value(rows: Optional[list], key: str) -> Any:
    if not rows:
        return None
    row = rows[0]
    if isinstance(row, dict):
        return row.get(key)
    return None


# --------------------------------------------------------------------------------------
# Вызов тулов
# --------------------------------------------------------------------------------------


async def call_tool(session: ClientSession, name: str, arguments: dict) -> tuple[str, Optional[Any], bool]:
    """Обёртка над session.call_tool. Возвращает (raw_text, parsed_json_or_None, is_error).

    is_error учитывает оба возможных пути сигнализации ошибки MCP-инструмента: явный
    CallToolResult.isError=True (штатный путь для ошибок бизнес-логики, напр. read-only
    enforcement) и проброс исключения на уровне протокола (McpError) или транспорта —
    в этом случае тоже считаем вызов "ошибочным", а не падаем со стеком.
    """
    try:
        result = await session.call_tool(name, arguments=arguments)
    except McpError as exc:
        return str(exc), None, True
    except Exception as exc:  # noqa: BLE001 - намеренно широкий catch, см. докстринг
        return f"{type(exc).__name__}: {exc}", None, True

    text = extract_text(result)
    data = parse_json_loose(text)
    return text, data, bool(getattr(result, "isError", False))


async def query_graph(
    session: ClientSession,
    graph_name: str,
    query: str,
    params: Optional[dict] = None,
    read_only: Optional[bool] = None,
) -> tuple[str, Optional[Any], bool]:
    args: dict = {"graphName": graph_name, "query": query}
    if params is not None:
        args["params"] = params
    if read_only is not None:
        args["readOnly"] = read_only
    return await call_tool(session, "query_graph", args)


async def query_graph_readonly(
    session: ClientSession,
    graph_name: str,
    query: str,
    params: Optional[dict] = None,
) -> tuple[str, Optional[Any], bool]:
    args: dict = {"graphName": graph_name, "query": query}
    if params is not None:
        args["params"] = params
    return await call_tool(session, "query_graph_readonly", args)


# --------------------------------------------------------------------------------------
# Фаза full: список тулов
# --------------------------------------------------------------------------------------


async def check_list_tools(session: ClientSession, reporter: Reporter) -> None:
    result = await session.list_tools()
    names = sorted(t.name for t in result.tools)
    print(f"Обнаруженные инструменты ({len(names)}): {', '.join(names)}")
    missing = EXPECTED_TOOLS - set(names)
    if not missing:
        reporter.ok(f"list_tools вернул все 7 ожидаемых инструментов")
    else:
        reporter.fail(f"list_tools: отсутствуют {sorted(missing)}")


# --------------------------------------------------------------------------------------
# Фаза full: сев данных в 4 изолированных графа
# --------------------------------------------------------------------------------------


async def seed_project_graph(session: ClientSession, reporter: Reporter, graph: str) -> None:
    """3 узла Person + 1 узел Team + 4 ребра. В proj-alpha дополнительно узел-маркер AlphaOnly
    для последующей проверки изоляции (см. isolation_checks).

    Имена в proj-alpha и proj-beta НАМЕРЕННО разные: иначе проверка изоляции
    «Alice из proj-alpha не видна в proj-beta» ловила бы собственную Alice из proj-beta
    и давала ложный FAIL (проверено живым прогоном)."""
    people = ("Alice", "Bob", "Carol", "Core") if graph == "proj-alpha" else ("Dave", "Eve", "Frank", "Beta")
    # Сев идемпотентен (MERGE узлов по имени, затем MERGE рёбер): повторный --phase full без
    # промежуточного cleanup не удваивает данные и не ломает строгие проверки (== / cnt == 1) —
    # находка внешнего ревью PR #121 (безусловный CREATE давал 3-4 ложных FAIL на втором прогоне).
    alpha_marker = "\nMERGE (:AlphaOnly {createdBy:'smoke'})" if graph == "proj-alpha" else ""
    query = (
        f"MERGE (a:Person {{name:'{people[0]}'}}) SET a.role = 'lead'\n"
        f"MERGE (b:Person {{name:'{people[1]}'}}) SET b.role = 'dev'\n"
        f"MERGE (c:Person {{name:'{people[2]}'}}) SET c.role = 'dev'\n"
        f"MERGE (t:Team {{name:'{people[3]}'}})\n"
        "MERGE (a)-[:MEMBER_OF]->(t)\n"
        "MERGE (b)-[:MEMBER_OF]->(t)\n"
        "MERGE (a)-[:MENTORS]->(b)\n"
        "MERGE (b)-[:COLLABORATES_WITH]->(c)" + alpha_marker
    )
    _, _, is_error = await query_graph(session, graph, query)
    if not is_error:
        extra = " + маркер AlphaOnly" if alpha_marker else ""
        reporter.ok(f"{graph}: посеяны узлы Person/Team (4 узла, 4 ребра){extra}")
    else:
        reporter.fail(f"{graph}: сев данных Person/Team вернул ошибку")


async def seed_shared_graph(session: ClientSession, reporter: Reporter, graph: str) -> None:
    """3 узла Doc + 1 узел Topic + 4 ребра. Цепочка d1->d2->d3 через REFERENCES нужна
    ниже для теста обхода (variable-length path + shortestPath)."""
    # MERGE вместо CREATE — см. комментарий об идемпотентности в seed_project_graph.
    query = (
        "MERGE (d1:Doc {title:'Runbook'}) SET d1.status = 'published'\n"
        "MERGE (d2:Doc {title:'API Guide'}) SET d2.status = 'draft'\n"
        "MERGE (d3:Doc {title:'Glossary'}) SET d3.status = 'published'\n"
        "MERGE (t1:Topic {name:'Infra'})\n"
        "MERGE (d1)-[:REFERENCES]->(d2)\n"
        "MERGE (d2)-[:REFERENCES]->(d3)\n"
        "MERGE (d1)-[:TAGGED_AS]->(t1)\n"
        "MERGE (d2)-[:TAGGED_AS]->(t1)"
    )
    _, _, is_error = await query_graph(session, graph, query)
    if not is_error:
        reporter.ok(f"{graph}: посеяны узлы Doc/Topic (4 узла, 4 ребра)")
    else:
        reporter.fail(f"{graph}: сев данных Doc/Topic вернул ошибку")


# --------------------------------------------------------------------------------------
# Фаза full: CRUD-цикл в proj-alpha
# --------------------------------------------------------------------------------------


async def crud_cycle(session: ClientSession, reporter: Reporter) -> None:
    graph = "proj-alpha"

    _, _, is_error = await query_graph(session, graph, "CREATE (:CrudProbe {id:'crud-1', stage:'created'})")
    if not is_error:
        reporter.ok(f"{graph}: CRUD CREATE выполнен")
    else:
        reporter.fail(f"{graph}: CRUD CREATE вернул ошибку")

    text, data, is_error = await query_graph(session, graph, "MATCH (n:CrudProbe {id:'crud-1'}) RETURN n.stage AS stage")
    stage = first_value(rows_of(data), "stage")
    if not is_error and stage == "created":
        reporter.ok(f"{graph}: CRUD read после CREATE -> stage={stage!r}")
    else:
        reporter.fail(f"{graph}: CRUD read после CREATE — ожидали 'created', получили {stage!r} (raw={text[:200]!r})")

    _, _, is_error = await query_graph(session, graph, "MATCH (n:CrudProbe {id:'crud-1'}) SET n.stage = 'updated'")
    if not is_error:
        reporter.ok(f"{graph}: CRUD SET (update) выполнен")
    else:
        reporter.fail(f"{graph}: CRUD SET вернул ошибку")

    text, data, is_error = await query_graph(session, graph, "MATCH (n:CrudProbe {id:'crud-1'}) RETURN n.stage AS stage")
    stage = first_value(rows_of(data), "stage")
    if not is_error and stage == "updated":
        reporter.ok(f"{graph}: CRUD read после SET -> stage={stage!r}")
    else:
        reporter.fail(f"{graph}: CRUD read после SET — ожидали 'updated', получили {stage!r} (raw={text[:200]!r})")

    _, _, is_error = await query_graph(session, graph, "MATCH (n:CrudProbe {id:'crud-1'}) DELETE n")
    if not is_error:
        reporter.ok(f"{graph}: CRUD DELETE выполнен")
    else:
        reporter.fail(f"{graph}: CRUD DELETE вернул ошибку")

    text, data, is_error = await query_graph(session, graph, "MATCH (n:CrudProbe {id:'crud-1'}) RETURN count(n) AS cnt")
    cnt = first_value(rows_of(data), "cnt")
    if not is_error and cnt == 0:
        reporter.ok(f"{graph}: CRUD read после DELETE подтвердил отсутствие узла (cnt=0)")
    else:
        reporter.fail(f"{graph}: узел CrudProbe всё ещё существует после DELETE (cnt={cnt!r}, raw={text[:200]!r})")

    # --- CRUD РЁБЕР (замечание независимого ревью: U и D для связей не были покрыты) ---
    _, _, is_error = await query_graph(
        session, graph,
        "CREATE (:CrudProbe {id:'crud-e1'})-[:PROBE_REL {weight:1}]->(:CrudProbe {id:'crud-e2'})",
    )
    text, data, is_error2 = await query_graph(
        session, graph,
        "MATCH (:CrudProbe {id:'crud-e1'})-[r:PROBE_REL]->(:CrudProbe {id:'crud-e2'}) RETURN r.weight AS w",
    )
    w = first_value(rows_of(data), "w")
    if not is_error and not is_error2 and w == 1:
        reporter.ok(f"{graph}: CRUD ребра — CREATE + чтение свойства (weight={w})")
    else:
        reporter.fail(f"{graph}: CRUD ребра CREATE/read — ожидали weight=1, получили {w!r} (raw={text[:200]!r})")

    _, _, is_error = await query_graph(
        session, graph, "MATCH ()-[r:PROBE_REL]->() SET r.weight = 2"
    )
    text, data, is_error2 = await query_graph(
        session, graph, "MATCH ()-[r:PROBE_REL]->() RETURN r.weight AS w"
    )
    w = first_value(rows_of(data), "w")
    if not is_error and not is_error2 and w == 2:
        reporter.ok(f"{graph}: CRUD ребра — SET свойства подтверждён чтением (weight={w})")
    else:
        reporter.fail(f"{graph}: CRUD ребра SET — ожидали weight=2, получили {w!r} (raw={text[:200]!r})")

    _, _, is_error = await query_graph(session, graph, "MATCH ()-[r:PROBE_REL]->() DELETE r")
    text, data, is_error2 = await query_graph(
        session, graph, "MATCH ()-[r:PROBE_REL]->() RETURN count(r) AS cnt"
    )
    rel_cnt = first_value(rows_of(data), "cnt")
    text2, data2, is_error3 = await query_graph(
        session, graph, "MATCH (n:CrudProbe) WHERE n.id IN ['crud-e1','crud-e2'] RETURN count(n) AS cnt"
    )
    node_cnt = first_value(rows_of(data2), "cnt")
    if not is_error and not is_error2 and not is_error3 and rel_cnt == 0 and node_cnt == 2:
        reporter.ok(f"{graph}: CRUD ребра — точечный DELETE ребра (rel=0), узлы не задеты (nodes=2)")
    else:
        reporter.fail(
            f"{graph}: CRUD ребра DELETE — rel_cnt={rel_cnt!r} (ожидали 0), node_cnt={node_cnt!r} (ожидали 2)"
        )

    # Прибрать probe-узлы, чтобы не влиять на счётчики persistence-фазы.
    await query_graph(session, graph, "MATCH (n:CrudProbe) DELETE n")


# --------------------------------------------------------------------------------------
# Фаза full: поиск по свойству + обход в shared-kb
# --------------------------------------------------------------------------------------


async def property_search(session: ClientSession, reporter: Reporter) -> None:
    graph = "shared-kb"
    text, data, is_error = await query_graph_readonly(
        session, graph, "MATCH (n:Doc) WHERE n.status = 'published' RETURN n.title AS title ORDER BY title"
    )
    rows = rows_of(data) or []
    titles = [r.get("title") for r in rows if isinstance(r, dict)]
    if not is_error and titles == ["Glossary", "Runbook"]:
        reporter.ok(f"{graph}: поиск по свойству status='published' -> {titles}")
    else:
        reporter.fail(f"{graph}: поиск по свойству — ожидали ['Glossary','Runbook'], получили {titles} (raw={text[:200]!r})")


async def traversal(session: ClientSession, reporter: Reporter) -> None:
    graph = "shared-kb"

    text, data, is_error = await query_graph_readonly(
        session,
        graph,
        "MATCH (d1:Doc {title:'Runbook'})-[:REFERENCES*1..3]->(end:Doc) RETURN end.title AS title ORDER BY title",
    )
    rows = rows_of(data) or []
    titles = [r.get("title") for r in rows if isinstance(r, dict)]
    if not is_error and titles == ["API Guide", "Glossary"]:
        reporter.ok(f"{graph}: variable-length path *1..3 от Runbook -> {titles}")
    else:
        reporter.fail(
            f"{graph}: variable-length path — ожидали ['API Guide','Glossary'], получили {titles} (raw={text[:200]!r})"
        )

    # Диалект FalkorDB: shortestPath допустим только в WITH/RETURN, а не в MATCH p = ...
    # (текст ошибки сервера при живом прогоне: "FalkorDB currently only supports shortestPaths
    # in WITH or RETURN clauses").
    text2, data2, is_error2 = await query_graph_readonly(
        session,
        graph,
        "MATCH (a:Doc {title:'Runbook'}), (b:Doc {title:'Glossary'}) "
        "RETURN length(shortestPath((a)-[:REFERENCES*]->(b))) AS len",
    )
    length = first_value(rows_of(data2), "len")
    if not is_error2 and length == 2:
        reporter.ok(f"{graph}: shortestPath(Runbook..Glossary) длина={length}")
    else:
        reporter.fail(f"{graph}: shortestPath — ожидали длину 2, получили {length!r} (raw={text2[:200]!r})")


# --------------------------------------------------------------------------------------
# Фаза full: изоляция графов
# --------------------------------------------------------------------------------------


async def isolation_checks(session: ClientSession, reporter: Reporter) -> None:
    # Маркер AlphaOnly должен существовать ровно в proj-alpha и отсутствовать в остальных трёх графах.
    # Это одновременно закрывает и общий пункт ТЗ "запрос узлов proj-alpha в графе proj-beta -> 0 строк"
    # (proj-beta — один из четырёх графов цикла ниже) и специальный пункт про сам маркер AlphaOnly.
    for graph in ALL_GRAPHS:
        text, data, is_error = await query_graph_readonly(session, graph, "MATCH (n:AlphaOnly) RETURN count(n) AS cnt")
        cnt = first_value(rows_of(data), "cnt")
        expected = 1 if graph == "proj-alpha" else 0
        if not is_error and cnt == expected:
            reporter.ok(f"{graph}: AlphaOnly cnt={cnt} (ожидали {expected})")
        else:
            reporter.fail(f"{graph}: AlphaOnly cnt={cnt!r}, ожидали {expected} (raw={text[:200]!r})")

    # Доп. проверка изоляции обычных (не маркерных) данных: узел 'Alice' из proj-alpha не виден в proj-beta.
    text, data, is_error = await query_graph_readonly(
        session, "proj-beta", "MATCH (n:Person {name:'Alice'}) RETURN count(n) AS cnt"
    )
    cnt = first_value(rows_of(data), "cnt")
    if not is_error and cnt == 0:
        reporter.ok("proj-beta: запрос узла из proj-alpha ('Alice') внутри proj-beta вернул 0 строк")
    else:
        reporter.fail(f"proj-beta: узел 'Alice' из proj-alpha неожиданно виден в proj-beta (cnt={cnt!r})")


# --------------------------------------------------------------------------------------
# Фаза full/cleanup: list_graphs
# --------------------------------------------------------------------------------------


async def check_list_graphs(session: ClientSession, reporter: Reporter, expect_present: bool) -> None:
    """list_graphs отдаёт content как plain-text список имён через "\\n" (не JSON — см. tools.ts:
    result.join("\\n")), поэтому парсим построчно и подстрокой, JSON тут не пробуем."""
    text, _data, is_error = await call_tool(session, "list_graphs", {})
    lines = set(text.splitlines()) if text else set()

    if expect_present:
        missing = [g for g in ALL_GRAPHS if g not in lines and g not in text]
        if not is_error and not missing:
            reporter.ok(f"list_graphs: все 4 графа PoC присутствуют ({sorted(lines)})")
        else:
            reporter.fail(f"list_graphs: отсутствуют {missing} (raw={text[:300]!r})")
    else:
        remaining = [g for g in ALL_GRAPHS if g in lines or g in text]
        if not is_error and not remaining:
            reporter.ok("list_graphs: ни один из 4 графов PoC не остался")
        else:
            reporter.fail(f"list_graphs: всё ещё присутствуют {remaining}")


# --------------------------------------------------------------------------------------
# Фаза full: негативный тест read-only enforcement
# --------------------------------------------------------------------------------------


async def readonly_enforcement(session: ClientSession, reporter: Reporter) -> None:
    text, _data, is_error = await query_graph_readonly(session, "proj-alpha", "CREATE (:ShouldNotExist {x:1})")
    # Пост-условие (замечание независимого ревью): мало получить ошибку — узел действительно
    # не должен был появиться в графе.
    text2, data2, is_error2 = await query_graph(
        session, "proj-alpha", "MATCH (n:ShouldNotExist) RETURN count(n) AS cnt"
    )
    cnt = first_value(rows_of(data2), "cnt")
    if is_error and not is_error2 and cnt == 0:
        reporter.ok(f"query_graph_readonly отклонил CREATE и узел не создан (cnt=0): {text[:160]}")
    else:
        reporter.fail(
            f"read-only enforcement: rejected={is_error}, cnt={cnt!r} (ожидали 0) (raw={text[:200]!r})"
        )


# --------------------------------------------------------------------------------------
# Фаза full: маркер персистентности
# --------------------------------------------------------------------------------------


async def write_persist_markers(session: ClientSession, reporter: Reporter, stamp: str) -> None:
    for graph in ALL_GRAPHS:
        _, _, is_error = await query_graph(
            session,
            graph,
            "MERGE (m:PersistMarker {graph:$g}) SET m.stamp = $stamp",
            params={"g": graph, "stamp": stamp},
        )
        if not is_error:
            reporter.ok(f"{graph}: PersistMarker.stamp={stamp!r} записан")
        else:
            reporter.fail(f"{graph}: запись PersistMarker вернула ошибку")


# --------------------------------------------------------------------------------------
# Фаза verify-persistence
# --------------------------------------------------------------------------------------


async def verify_persist_markers(session: ClientSession, reporter: Reporter, stamp: str) -> None:
    for graph in ALL_GRAPHS:
        text, data, is_error = await query_graph_readonly(
            session, graph, "MATCH (m:PersistMarker {graph:$g}) RETURN m.stamp AS stamp", params={"g": graph}
        )
        rows = rows_of(data)
        stamp_val = first_value(rows, "stamp")
        if not is_error and rows and stamp_val == stamp:
            reporter.ok(f"{graph}: PersistMarker.stamp == {stamp_val!r} пережил рестарт")
        else:
            reporter.fail(
                f"{graph}: PersistMarker не найден или stamp не совпадает "
                f"(получено {stamp_val!r}, ожидали {stamp!r}, raw={text[:200]!r})"
            )

        text2, data2, is_error2 = await query_graph_readonly(session, graph, "MATCH (n) RETURN count(n) AS nodes")
        node_cnt = first_value(rows_of(data2), "nodes")

        text3, data3, is_error3 = await query_graph_readonly(session, graph, "MATCH ()-[r]->() RETURN count(r) AS rels")
        rel_cnt = first_value(rows_of(data3), "rels")

        if not is_error2 and not is_error3 and isinstance(node_cnt, int) and node_cnt > 0:
            reporter.ok(f"{graph}: {node_cnt} узлов, {rel_cnt} рёбер после рестарта")
        else:
            reporter.fail(f"{graph}: не удалось прочитать счётчики (nodes={node_cnt!r}, rels={rel_cnt!r})")


# --------------------------------------------------------------------------------------
# Фаза cleanup
# --------------------------------------------------------------------------------------


async def cleanup_graphs(session: ClientSession, reporter: Reporter) -> None:
    for graph in ALL_GRAPHS:
        text, _data, is_error = await call_tool(session, "delete_graph", {"graphName": graph, "confirmDelete": True})
        if not is_error:
            reporter.ok(f"{graph}: граф удалён ({text[:100]})")
        else:
            reporter.fail(f"{graph}: delete_graph вернул ошибку: {text[:200]}")

    await check_list_graphs(session, reporter, expect_present=False)


# --------------------------------------------------------------------------------------
# Оркестрация фаз + точка входа
# --------------------------------------------------------------------------------------


async def phase_full(session: ClientSession, reporter: Reporter, stamp: str) -> None:
    await check_list_tools(session, reporter)

    for graph in PROJECT_GRAPHS:
        await seed_project_graph(session, reporter, graph)
    for graph in SHARED_GRAPHS:
        await seed_shared_graph(session, reporter, graph)

    await crud_cycle(session, reporter)
    await property_search(session, reporter)
    await traversal(session, reporter)
    await isolation_checks(session, reporter)
    await check_list_graphs(session, reporter, expect_present=True)
    await readonly_enforcement(session, reporter)
    await write_persist_markers(session, reporter, stamp)


async def run(url: str, phase: str, stamp: str) -> int:
    reporter = Reporter()

    try:
        async with streamablehttp_client(url) as (read, write, _get_session_id):
            async with ClientSession(read, write) as session:
                await session.initialize()
                print(f"Подключились к {url} (transport=streamable-http, phase={phase})\n")

                if phase == "full":
                    await phase_full(session, reporter, stamp)
                elif phase == "verify-persistence":
                    await check_list_graphs(session, reporter, expect_present=True)
                    await verify_persist_markers(session, reporter, stamp)
                elif phase == "cleanup":
                    await cleanup_graphs(session, reporter)
                else:
                    raise ValueError(f"Неизвестная фаза: {phase}")
    except Exception as exc:  # noqa: BLE001 - соединение/протокол не должны ронять скрипт без сводки
        reporter.fail(f"не удалось выполнить фазу {phase!r}: {type(exc).__name__}: {exc}")

    reporter.summary()
    return reporter.exit_code()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Смоук-тест FalkorDB-MCPServer (AppFactory-245 PoC).")
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help=f"URL streamable-HTTP эндпоинта MCP-сервера (по умолчанию {DEFAULT_URL!r}).",
    )
    parser.add_argument(
        "--phase",
        choices=["full", "verify-persistence", "cleanup"],
        default="full",
        help="full - сев+проверки+маркеры; verify-persistence - после рестарта контейнеров; cleanup - удалить графы.",
    )
    parser.add_argument(
        "--stamp",
        default=DEFAULT_STAMP,
        help="Значение маркера PersistMarker.stamp. Должно совпадать между --phase full и verify-persistence.",
    )
    return parser.parse_args()


def main() -> None:
    # Защита от UnicodeEncodeError на Windows-консоли с нестандартной кодовой страницей (cp1251/cp866):
    # сообщения ниже печатаются по-русски, errors="replace" гарантирует, что скрипт не упадёт на выводе.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass  # старые Python без reconfigure() - просто пропускаем, это не критично

    args = parse_args()
    exit_code = asyncio.run(run(args.url, args.phase, args.stamp))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
