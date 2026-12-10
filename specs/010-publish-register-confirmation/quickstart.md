# Quickstart: Подтверждение публикации по регистру (M1б)

Локальная проверка без сети и секретов (все сценарии — на подставном транспорте).

## Прогон новых тестов

```powershell
[Console]::OutputEncoding=[Text.Encoding]::UTF8
.venv/Scripts/pytest.exe tests/unit/test_publish_register_poll.py tests/unit/test_publish_idempotency.py tests/unit/test_scheduled_capture.py -q
```

Ожидание: все зелёные. Ключевые сценарии файла `test_publish_register_poll.py`:

- `test_fast_live_response_skips_poll` — 201 за секунды: ни одного GET /batches;
- `test_transport_error_poll_confirms_via_register` — read-timeout POST, версия с нашим
  отпечатком → успех из регистра, повтор POST не отправлялся;
- `test_transport_error_foreign_fingerprint_raises_conflict` — чужой отпечаток → конфликт;
- `test_poll_budget_exhausted_falls_back_to_retry` — версии нет → страховочный POST → 200;
- `test_all_attempts_fail_unknown_outcome` — промах опроса и страховки → код 19;
- `test_first_post_uses_short_read_timeout` — шпион-клиент видит kwarg `timeout`;
- `test_unexpected_batches_shape_routes_to_retry` — сломанная форма → ERROR + страховка.

## Канон юнит-набора

```powershell
.venv/Scripts/pytest.exe -m "not data_dependent" -q 2>&1 | Out-File -Encoding UTF8 tmp/pytest-unit-159.txt
Get-Content -Encoding UTF8 tmp/pytest-unit-159.txt | Select-Object -Last 5
```

База 1167/1/0; новое итоговое число — одно, в tasks.md и заморозке; skip назван.

## Живой прогон (вне окна)

Не запускать: прод-прогон и живой поезд — вне мандата. Фактические тайминги ворот balances —
контроль следующего CI-поезда по журналу джобы (строка «подтверждено регистром» или ответ POST),
условия зафиксированы в заморозке `docs/handoff/159-freeze.md`.
