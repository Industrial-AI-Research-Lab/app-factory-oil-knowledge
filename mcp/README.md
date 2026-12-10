# mcp — MCP-серверы, шаблоны и общий код серверов

Каталог для исполняемых MCP-проектов репозитория. Human-документации здесь нет:
как подключать MCP-инструменты к AppFactory, описано в
[handbook/how-to/create-mcp-tool.md](../handbook/how-to/create-mcp-tool.md); постоянные
agent contracts, если они нужны серверу, лежат в [docs/contracts](../docs/contracts/).

[Конструктор калькуляторов](calculator-builder/README.md) принимает Python-код и файлы модели, проверяет расчёт в контейнере и возвращает ZIP с автономным MCP-сервером.

## Структура

| Путь | Что хранит | Правило |
|---|---|---|
| `<name>/` (например, [docling/](docling/)) | Собственные MCP-серверы | Каждый сервер — отдельный каталог `mcp/<name>/`; наличие `server/` и compose определяется устройством сервиса |
| [synthetic-data/](synthetic-data/) | Учебные данные для серверов: отдельные HTTP-сервисы, которые собирают данные при сборке образа | `synthetic-data/<dataset>/` с генератором, `serve.py`, Dockerfile и README |
| [templates/](templates/) | Копируемые эталоны серверов под удалённый URL, Docker-образ и Import from ZIP | Каждый лист самодостаточен: скопировал каталог, прогнал smoke локально, зарегистрировал по README листа |
| [shared_code/](shared_code/) | Общие Python-модули нескольких MCP-серверов | Включаются в образы потребителей; Dockerfile и build context должны обеспечивать копирование нужных модулей |

## Серверы

| Сервер | Назначение | Транспорт и порт в контейнере | Smoke |
|---|---|---|---|
| [docling](docling/README.md) | Обёртка над Docling MCP: единый endpoint для агентов и выгрузка Markdown и JSON `DoclingDocument` в S3 по presigned URL | Streamable HTTP, `8002`, `/mcp`; в паре с контейнером Docling MCP | скрипта нет; unit-тесты загрузки |
| [format-adapters](format-adapters/README.md) | Чтение заголовков SEG-Y, скважин WITSML и снимка SCADA, только чтение | Streamable HTTP, `8080`, `/mcp`; `GET /ping` | `server/scripts/smoke.py` |
| [supply-analytics](supply-analytics/README.md) | Наличие материала к дате по учебной SQLite снабжения, только чтение | Streamable HTTP, `8080`, `/mcp` | `server/scripts/smoke.py` |
| [heat-operator](heat-operator/README.md) | Учебный нейрооператор: прогноз 17 температур стержня с нулевыми концами и сверка контрольного опыта; обучается на CPU при старте | STDIO, Docker-образ; порта нет | `tests/test_transport.py`; на стенде — `python -m heat_operator.engineer` |
| [protollm-text](protollm-text/README.md) | Разбиение текста оригинальным RecursiveSplitter из ProtoLLM; без LLM-вызовов | Streamable HTTP, `8080`, `/mcp`; `GET /ping` | `server/smoke.py` |
| [works-csv](../docs/mcp/README.md) | Проверка и нормализация CSV-таблицы работ, публикация в S3 | Streamable HTTP, `8080`, `/mcp` | `scripts/smoke.py` |
| [semantic-mapping](../docs/mcp/README.md) | Сопоставление работ графа проекта с нормативным каталогом через Jev или чат-модель за шлюзом | Streamable HTTP, `8080`, `/mcp` | `scripts/smoke.py` |
| [planning](../docs/mcp/README.md) | Расписание проекта на SAMPO по нормативному каталогу | Streamable HTTP, `8080`, `/mcp` | `scripts/smoke.py` |
| [reporting](reporting/README.md) | Формирует отчёты по снимку результатов и выгружает файлы с манифестом по подписанным URL | Streamable HTTP, `8004`, `/mcp` | `examples/smoke_docling_template_mcp.py` |

Учебные данные:

| Сервис | Для сервера | Что отдаёт |
|---|---|---|
| [synthetic-data/ipr4-formats](synthetic-data/ipr4-formats/README.md) | format-adapters | файлы SEG-Y и WITSML, HTTP-заглушку телеметрии SCADA |
| [synthetic-data/ipr4-supply](synthetic-data/ipr4-supply/README.md) | supply-analytics | `GET /supply.sqlite` |

Также доступны [docling_to_jsonl](docling_to_jsonl/README.md) и [well-pad-monitoring](well-pad-monitoring/README.md). В `domain-research/` находятся тестовые фикстуры и [калькулятор формул](domain-research/server/app/calculators/formula.py), с которым Reporting сверяет свою реализацию.

Workflow `deploy-oil-mcp.yml` удалён. `deploy-mcp.yml` предлагает только цель `protollm-text` и получает её исходники из выбранной ветки. Это не общий деплой Oil MCP стека. Состав серверов определяется каталогами `mcp/`, а не историческим workflow.

## Шаблоны

Карта, матрица режимов, политика адресов, ZIP-импорт и smoke-проверка листа — в [templates/README.md](templates/README.md).

## Правила размещения

- Новый сервер или шаблон добавляется сюда, а не в `docs` или `handbook`.
- Общий Python-код размещается в `mcp/shared_code/` и импортируется как `shared_code.<module>`. Dockerfile потребителя копирует нужные модули в образ; при их изменении образы всех потребителей пересобираются.
- На верхнем уровне `mcp/` — только каталоги серверов и каталоги из таблицы «Структура».
  Тесты, тестовые стенды, примеры данных и скрипты сервера лежат в его каталоге `mcp/<name>/`;
  JSON Schema контрактов агентов — в [docs/contracts](../docs/contracts/).
- README сервера или листа описывает запуск, переменные окружения, smoke и регистрацию в AppFactory актуальными путями. Если smoke-скрипта нет, README говорит, чем сервер проверяется вместо него.
- Эксперименты с MCP, которые не стали сервером, живут в [experiments](../experiments/README.md).
