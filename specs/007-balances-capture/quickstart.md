# Quickstart: выгрузка товарных остатков (007)

## Прогон захвата остатков (ручной, до включения в поезд)

```pwsh
# env как у основного слепка + флаги нового шага (см. scheduled.py: env-флаг в стиле _resolve_publish)
$env:CAPTURE_GRAIN = "balances"
.venv\Scripts\python.exe -m src.cli capture --grain balances --publish
```

Сборка читает BI-реплику (`bigsoft5_bi_storage`, MCP `mssql`), публикует через сервис `fin-plan`
(`POST /capture/load`). Повтор с тем же `as_of` → существующая версия; другой отпечаток → 409.

## Канонический набор тестов

```pwsh
.venv\Scripts\pytest.exe -m "not data_dependent" -n auto        # канон (гейтит MR)
.venv\Scripts\pytest.exe -m "data_dependent"                    # набор данных (живая BI)
.venv\Scripts\pytest.exe --collect-only -q                      # сверка deselected
```

Эталон входа окна 135: 981 passed / 0 failed / 1 skipped + 49 deselected. Рост набора называется
числом в вердикте.

## Сверка с эталоном 1С (приёмка)

1. Оператор снимает выход единого запроса в 1С в день приёмки (тот же день — REQ-1).
2. `rowdiff_*` (прецедент 104/134): итоги Склад × Поле1 + строчно; планка ≥ 99,8 %.
3. Расхождения — классы 104/134 + «ожидаемое следствие объединения» (research §4).

## Поезд CI

Шаг «слепок остатков» — после успешного основного слепка (`scheduled.py`, точка `:604–617`);
журнал — той же записью `build_record`; сигнал отказа — свой код возврата.
