# Мандат окна `125` — CI: unixODBC + msodbcsql18 для pyodbc

## Шапка мандата

**Номер окна:** `125` (мини-задача, слой 3 разбора включения расписания Э1-А).

- **Маршрут:** правка по task-spec. **Гейт: review** (конфигурация CI; чисел расчёта и набора
  станции не меняет).
- **Модель/эффорт:** GLM-5.3 / medium. Точки ротации нет.

**База инкремента:** HEAD на старте — первым действием записать SHA (ожидаемый предок `3c1a95e`).

- **Числа:** набор станции не гоняется и не меняется (правка — только CI-обвязка). Контроль числа —
  post-push: job `test` в CI проходит (интеграция по живой БД — впервые).
- **Граница файлов:** `.gitlab-ci.yml` · `scripts/ci/install-odbc.sh` (новый) ·
  `tests/unit/test_ci_config.py` (только если добавляется статический регресс) ·
  `scripts/ci/README.md`. Прочее не трогать.

## Состав пачки

1. **Факт слоя:** push-пайплайн `13452` (03.11): `check` — **success** (слой 2 закрыт), `test` —
   failed на `tests/integration/conftest.py:30 import pyodbc → ImportError: libodbc.so.2: cannot
   open shared object file` (job 105699). В `python:3.13-slim` нет ни unixODBC, ни MS-драйвера.
   pyodbc нужен job'ам: `test` (integration по живой БД), `run_batch` (выгрузка MSSQL + readiness),
   `watchdog` (проба живости BI). `check`/`observe`/`greenfield` — не нужны.
2. **Правка:** `scripts/ci/install-odbc.sh` — apt-установка: `unixodbc` + ключ/репозиторий
   Microsoft (debian, версия — по `/etc/os-release` образа; ожидаемо bookworm/12) +
   `ACCEPT_EULA=Y apt-get install msodbcsql18`; `--no-install-recommends`; fail-fast (set -euo).
   Вызов — в `before_script` трёх job'ов с pyodbc (после pip install; apt и pip независимы).
   Системные пакеты gitlab-кэшем не кэшируются — не пытаться.
3. **Регресс (по усмотрению реализатора, если не хрупко):** `test_ci_config.py` — job'ы с
   pyodbc-скриптами зовут install-odbc (статический список).

**НЕ входит:** FreeTDS-альтернатива (канон — msodbcsql18), кастомный образ/registry (запрещён
моделью), правки `src/**`, правки `tests/integration/**`, проверка живых кредов (слой 4, если будет).

## Откуда читать

- Диагноз: `docs/process/planning-handoff.md` «Обновление 03.11 ~13:0x»; трейс job 105699.
- Прецедент структуры CI: `.gitlab-ci.yml` (окна 123–124), `scripts/ci/run-batch.sh`.
- Канон образов: `docs/deployment-profile.md` («без Registry/DinD»).

## Что нужно сделать

Доставить в CI-контейнеры unixODBC и msodbcsql18, чтобы pyodbc импортировался и подключался к MSSQL.

## Зачем это нужно

`test` и `run_batch` в CI обязаны работать с MSSQL: без драйвера integration-тесты и выгрузка
невозможны; включение расписания снова заблокировано.

## Как понять, что задача готова

- [ ] `install-odbc.sh` существует, вызывается из `before_script` трёх job'ов; в локальном bash
      невозможен прогон (docker-демон станции поднят не будет) — синтаксис проверен `bash -n`.
- [ ] Набор станции: не менялся (правка только CI) — оговорено.
- [ ] Заморозка `docs/handoff/125-freeze.md`; гейт `125-review` PASS на одном SHA.
- [ ] Post-push (планирующий): `test` в CI — зелёный (установка ODBC + integration по живой БД);
      при падении на кредах/сети — это слой 4, фиксируется отдельно.

## Открытые вопросы

Версия debian образа (bookworm ожидаемо) и доступность `packages.microsoft.com` с раннера не
проверяемы со станции — закрываются post-push контролем; при недоступности репозитория Microsoft
владельцу/архитектору решать (зеркало или FreeTDS) — стоп и эскалация, не самовольная замена.
