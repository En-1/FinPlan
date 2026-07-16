# Профиль развёртывания — ФинПлан (batch/ETL)

Проект — **не HTTP-сервис**. Нет Traefik, нет `/healthz`, нет постоянного веб-эндпоинта.
«Деплой» = задание по расписанию / запуск по требованию: **выгрузка из 1С → трансформация →
Excel → запись части данных в mcp-БД**. Стандартные правила по средам — в
[docs/process/environments.md](process/environments.md).

## Среды проекта

| Среда | Где размещена | Как запускается |
|---|---|---|
| `dev` | машина разработчика | `docker compose -f docker-compose.dev.yml run --rm app <команда прогона>` (TODO после /speckit-plan) |
| `test` | int-раннер `int_service` | MR-пайплайн: `check` + `test` + прогон на тестовой выборке |
| `prod` | int-раннер `int_service` (co-located) | по расписанию (CI schedule) или ручной `manual` job из upstream `main` |

## Модель запуска (batch)

- **Чем запускается:** GitLab CI schedule (расписание) и/или ручной `manual` job; на хосте раннера
  `int_service`. Без registry/DinD/SSH.
- **Когда:** периодичность планирования — TODO (уточнить: ежедневно/еженедельно) в `docs/roadmap.md`.
- **Входы:** выгрузка 1С (`Выборка.sql` / `Выборка.sel`), чтение mcp-БД (MS SQL).
- **Выходы:** Excel-отчёт (куда складывается — TODO), запись части данных в mcp-БД (этап 3+).
- **Идемпотентность:** повторный прогон не должен дублировать/портить данные в mcp-БД (требование этапа 3).

## Источники и приёмники данных

- **1С** — источник (чтение). Параметры подключения — только env/CI.
- **mcp-БД (MS SQL)** — чтение (сейчас через MCP `mssql`) и запись (цель этапа 3). Креды — только env/CI.

## Кто выполняет выкладку / запуск

- на `test`: автоматически из MR-пайплайна (форк → upstream).
- на `prod`: по расписанию, либо ответственный запускает защищённый `manual` job из upstream `main`. — TODO: назначить ответственного.

## Контур CI/CD

- Контур развёртывания: **внутренний co-located runner** (`int_service`).
- GitLab Runner: тег `int_service`; executor docker; docker socket доступен: да.
- Container Registry используется: **нет**.
- SSH-деплой используется: **нет**.

### Обязательные CI/CD variables

_Значения секретов в репозитории не хранятся. Хук `secret-scan` блокирует их запись в код._

| Variable | Среда | Обязательно | Назначение | Где задаётся |
|---|---|---|---|---|
| `ONEC_DSN` / `ONEC_*` | test/prod | да | подключение к 1С (источник выгрузки) — точные имена TODO после /speckit-plan | GitLab CI/CD Variables (Protected/Masked) |
| `MSSQL_HOST` | test/prod | да | хост mcp-БД (MS SQL) | GitLab CI/CD Variables (Protected) |
| `MSSQL_USER` | test/prod | да | пользователь mcp-БД | GitLab CI/CD Variables (Protected/Masked) |
| `MSSQL_PASSWORD` | test/prod | да | пароль mcp-БД | GitLab CI/CD Variables (Masked) |
| `MSSQL_DATABASE` | test/prod | да | имя БД mcp-БД | GitLab CI/CD Variables |
| `REPORT_OUTPUT_DIR` | test/prod | нет | каталог для Excel-отчёта (default TODO) | GitLab CI/CD Variables |

> Имена переменных — черновые; финализируются на `/speckit-plan` первого этапа (выбор стека и драйверов).

## Базовый порядок выпуска

1. MR форк → upstream (`origin/main → upstream/main`) при обновлении версии; проходят `check` + `test`.
2. Merge в upstream `main` после гейтов (`/speckit-analyze`, `/speckit-verify`, `/speckit-review`).
3. Прод-прогон: по расписанию или защищённым `manual` job из upstream `main`.

## План отката

- Batch-прогон идемпотентен → откат = не запускать новый прогон + при необходимости откатить
  запись в mcp-БД к предыдущему снимку. Детали снапшота/бэкапа mcp-БД — TODO с владельцем БД.

## Наблюдаемость

Нет HTTP health-эндпоинтов (batch). Вместо этого:

- **Логи прогона** — куда пишутся: TODO (stdout job + артефакт CI).
- **Артефакт отчёта** — Excel сохраняется как artifact CI job для аудита.
- **Критерий успеха job** — ненулевой отчёт + успешная запись в mcp-БД (проверка кол-ва строк).
- Post-run smoke: сверка контрольных сумм/числа строк выгрузки против ожидания (этап 6+ — golden-master).

## Мониторинг после выпуска

- ключевые метрики: длительность прогона, число строк выгрузки, число записей в mcp-БД, расхождения сверки.
- допустимый уровень ошибок: 0 расхождений с golden-master на критичных этапах (6–8).
- критерии отката: расхождение с эталоном/документом 1С, ошибка записи в mcp-БД.

## Секреты

- где хранятся: GitLab CI/CD Variables (Protected/Masked) + локально в `.env` (не коммитится).
- кто имеет доступ: TODO (владелец проекта + архитектор).
- как ротируются: TODO.
