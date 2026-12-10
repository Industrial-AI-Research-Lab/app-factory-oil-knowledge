# Учебные файлы для чтения промышленных форматов

Сервис собирает файлы при сборке образа (`RUN python /app/generate.py --out /data` в `Dockerfile`) и отдаёт их по HTTP. Сервер инструментов [`mcp/format-adapters`](../../format-adapters/README.md) их не хранит.

| Переменная | По умолчанию | Что задаёт |
|---|---|---|
| `DATA_PORT` | `8090` | Порт HTTP-службы. |
| `DATA_DIR` | `/data` | Каталог, из которого отдаются файлы. |

Compose в `mcp/format-adapters` публикует порт как `18090`. Маршрута `/ping` нет; проверка живости — любой адрес из таблицы ниже.

| Адрес | Что это |
|---|---|
| `/segy/ok_rev1.sgy`, `/segy/ok_rev0.sgy` | сейсмический файл, версии 1 и 0 |
| `/segy/unsupported_rev2.sgy` | та же линия, версия 2 |
| `/segy/empty.sgy` | пустой файл |
| `/segy/corrupt.sgy` | короткая строка вместо шапки |
| `/witsml/ok_well_1411.xml` | пять скважин, версия 1.4.1.1 |
| `/witsml/incomplete_no_elevation.xml` | нет высоты устья |
| `/witsml/incomplete_elevation_no_uom.xml` | высота есть, единицы нет |
| `/witsml/empty_no_well.xml` | списка скважин нет |
| `/witsml/unsupported_1311.xml`, `/witsml/unsupported_20.xml` | другие версии |
| `/witsml/corrupt.xml` | оборванный текст |
| `GET /v1/telemetry` | снимок, давление 12.5 |
| `GET /v1/telemetry/null` | значения нет |
| `GET /v1/telemetry/zero` | измеренный ноль |
| `GET /v1/telemetry/incomplete` | нет единицы |
| `GET /v2/telemetry` | версия интерфейса 2 |
| `GET /v1/error` | отказ 503 |
| `GET /v1/hang` | служба не отвечает |
| POST, PUT, PATCH, DELETE | отказ 405 |

Полный сейсмический файл: текстовая шапка 3200 байт, двоичная шапка 400 байт и 240 трасс по 1000 чисел.

Генератор — `generate.py`. Он входит в образ этого сервиса и запускается при его сборке; в образ сервера инструментов он не входит.
