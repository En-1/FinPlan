# Ранбук: включение регулярной выгрузки (расписания GitLab)

Действие владельца. Код готов (окна 109+120, `c428139`): даты периода выводятся из серверного
момента, журнал — вариант А (регистр захвата), `CAPTURE_PUBLISH` в расписании = 1 кодом.

**Предусловие (жёсткая точка нарезки):** окно `121` (E, наблюдаемость чистоты) принято — ежедневные
слепки не должны писаться в дыру №2. Ранбук можно прорабатывать до, включать — после.

## 1. Переменные проекта

Settings → CI/CD → Variables репозитория `gitlab.karatov.co/eslavyaninov/finplan`.

| Переменная | Значение | Флаги |
|---|---|---|
| `MSSQL_HOST` / `MSSQL_USER` / `MSSQL_PASSWORD` | BI-реплика 1С (`10.0.3.250`) | секреты → Protected + Masked |
| `FINPLAN_REGISTER_HOST` / `FINPLAN_REGISTER_USER` / `FINPLAN_REGISTER_PASSWORD` | `app_fin_plan_db` (`10.0.3.74`, чтение) | Protected + Masked |
| `FINPLAN_UPSTREAM_NAMESPACE` | `eslavyaninov` (= `$CI_PROJECT_NAMESPACE`) | **обычная**, не секрет, не Protected |
| `FINPLAN_SERVICE_URL` | сервис `fin-plan` | обычная |
| `FINPLAN_SERVICE_TOKEN` | токен сервиса | Protected + Masked |

- `FINPLAN_UPSTREAM_NAMESPACE` — гейт `.fork_guard`: без неё (или при несовпадении с namespace)
  job'ы `run_batch`/`watchdog` выключены. Именно она «включает» host-мутирующие job'ы в этом репо.
- `FINPLAN_SERVICE_TOKEN` можно заменить парой `FINPLAN_SERVICE_USER` + `FINPLAN_SERVICE_PASSWORD`.
- **Не задавать:** `CAPTURE_DATE*` (сняты окном 120 — даты из серверного момента) и `CAPTURE_PUBLISH`
  (умолчание кода: расписание = 1, ручной = 0; явная переменная перекрывает оба).

## 2. Раннер

Settings → CI/CD → Runners: доступен раннер с тегом `int_service` (задан в `default` CI).

## 3. Два расписания

Build → Pipeline schedules → New schedule, оба: Target branch **`main`**, Activated on.

| Описание | Cron | Variables |
|---|---|---|
| `finplan-capture` | `30 7 * * 2` (вторник 07:30) | `SCHEDULE_KIND=capture` |
| `finplan-watchdog` | `0 12 * * 2` (вторник 12:00 = 07:30 + 2 ч ожидания + запас) | `SCHEDULE_KIND=watchdog` |

Режим — **1 раз в неделю, по вторникам** (решение владельца 02.11 19:36); прогон `run_batch` и есть
полная выгрузка слепка, отдельных режимов нет. Сервис — парой `FINPLAN_SERVICE_USER` +
`FINPLAN_SERVICE_PASSWORD` (токен не заведён).

Часовой пояс: выбрать в расписании (UTC+03, Europe/Moscow). Если поле недоступно — время в локали
инстанса; сверить по первому срабатыванию. Watchdog ставить **после** первого зелёного прогона
capture.

## 4. Smoke-тест до включения (по желанию)

CI/CD → Pipelines → Run pipeline (`main`) → manual-джоба `run_batch` (не блокирует пайплайн, N6).
Ручной прогон публикует только при явном `CAPTURE_PUBLISH=1` в переменных запуска.

## 5. Как читать результат

- `run_batch`: `resource_group finplan_capture` (один прогон за раз), timeout 4 ч. Коды:
  **0** — ок · **17** — батч BI не пришёл до дедлайна (120 мин) · **30** — принято, но момент
  закрытия вне окна (job жёлтый) · прочее — код `finplan capture`.
- Журнал моментов: истина — регистр захвата (`GET /batches`); кэш раннера `out/sync-journal.jsonl`
  (cache 30 дней) — не носитель истины.
- `watchdog` красный (код 31), если: расписание не ходило / нет свежего принятого захвата / встала
  загрузка BI (проба живости) / просрочка доезда сверх порога.
- `test`/`check` в расписании не идут (окно 120, N7) — красный тест не срывает выгрузку.

## Ограничения

- Правила CI требуют ветку `main`. Запуск из защищённой отдельной ветки — отдельная правка CI
  (новая задача), сейчас не настроено.
- После включения: первый день смотреть `watchdog` и регистр (публикация пошла — `capture_batch`
  у соседа должен наполняться, F8.4).
