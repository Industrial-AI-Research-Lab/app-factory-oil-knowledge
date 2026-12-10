# AppFactory-245 — локальный чек-лист

Эта ветка — воспроизводимый local reference, а не cluster-ready поставка. Основной сценарий
описан в [install-local.md](install-local.md).

## Автоматические проверки

Из `src`:

```powershell
.\venv\Scripts\python.exe -m pytest -p no:cacheprovider `
  tests/test_external_mcp.py `
  tests/test_auth_legacy_objectid.py `
  tests/test_mcp_public_allow_selection.py `
  tests/test_graph_demo_bundle.py `
  tests/test_graph_demo_bootstrap.py `
  tests/test_graph_demo_local_api.py `
  tests/test_graph_demo_local_mongo.py `
  tests/test_graph_demo_polling.py `
  tests/test_graph_demo_runner.py
```

Они проверяют три системных контракта, обнаруженных при локальном прогоне: MCP `isError`, legacy
Mongo `ObjectId` в auth API и public MCP tool ID в allowlist. Demo-тесты дополнительно проверяют
bundle, tenant bootstrap, loopback-only Mongo read, bounded polling и независимый MCP postcondition.

## Live local

- [ ] Поднять Compose и backend по `install-local.md`; frontend нужен только для ручной UI-проверки.
- [ ] Выполнить `bootstrap_graph_demo.py`; в tenant `graph_demo` должны появиться семь MCP tools,
      два generic agents и workflow `graph_demo_pipeline`.
- [ ] Выполнить `run_graph_demo.py`; оба проекта должны завершиться и сохранить
      `graph_write_result` и `graph_analysis_report`.
- [ ] Runner должен независимо подтвердить North=1050, South=300 и ровно три школы.
- [ ] В AppFactory UI проверить завершённый проект и analyst output.
- [ ] В FalkorDB Browser на <http://127.0.0.1:3000> выполнить:

  ```cypher
  MATCH (s:School)-[r:LOCATED_IN]->(d:District) RETURN s, r, d
  ```

  Ожидаются три школы, два района и три связи `LOCATED_IN`.

## Намеренные границы

- Bundle не содержит run configuration: portable name и storage UUID пока не имеют общего
  tenant-scoped resolver. Для local reference используются настройки agents/defaults.
- Ветка не содержит Kubernetes manifests, cluster secrets, ingress, volumes или network policy.
- UI и Browser проверяются вручную; unit-тесты не выдают их за end-to-end evidence.
