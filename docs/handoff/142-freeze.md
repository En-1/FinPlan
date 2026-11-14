# Заморозка и передача — окно `142` (task-spec: сентинел пустого `warehouse_rest_ref`)

> Маршрут task-spec, гейт **review** (правка формы провода: байты ячеек и отпечаток; тело и
> контрольные суммы не меняются). Мандат — `docs/handoff/142-task-spec.md` (коммит 0d61166).
> Вход гейта — этот файл, SHA ниже.

```text
БАЗА: 0d61166
ФАЗА: реализация завершена; гейт review — по этой заморозке
SHA: 1333555 (инкремент — 0d61166..1333555, диф гейту: tmp/142-diff.patch)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -> 1058 passed / 1 skipped / 0 failed
       + 52 deselected (2623,23 с)
  SKIP: test_run_batch_script_fails_before_the_run_on_empty_credentials — bash недоступен (норма)
СОСТАВ ЧИСЛА: 1054 базы + 4 новых (tests/unit/test_balances_wire_sentinel.py) = 1058
СОСТАВ КОММИТА: src/extract/sources/goods_balances_src.py (сентинел в _to_rows + комментарий
                поля), tests/unit/test_goods_balances_src.py (перепин byte-exact: все четыре
                ссылки сентинелы), tests/unit/test_balances_wire_sentinel.py (новый, 4 теста)
СДЕЛАНО:
  REQ-1 _to_rows (:640): пустой СкладОст -> сентинел b"\x00"*16 — симметрия с :637-639;
        комментарий поля GoodsBalanceRow обновлён (сентинел в отображении, окно 142/§13.3).
  REQ-2 провод: ячейка warehouse_rest_ref у «Путей» без СкладОст = 32 нуля (не пустая);
        wh_type_rest остаётся пустой ячейкой (NULL-легально) — тест границы.
  REQ-3 модель не тронута (CaptureRow/GoodsBalanceRow типы прежние; INV-B3 и его тест валидны).
  REQ-4 числа не меняются: тело/суммы/счётчики прежние; меняются байты ~8,4 тыс ячеек и
        отпечаток — версия 23ee10df не переиздаётся, свежий захват согласован их §16.
  REQ-5 тесты: byte-exact (все четыре ссылки + wh_type/wh_type_rest None), e2e-мин
        (raw -> _to_rows -> to_capture_row_balances -> rows_csv: сентинел/настоящий ref/
        пустой wh_type_rest), отпечаток несёт hex-сентинел.
  Мутация M1 «сентинел убран (None)» -> 3 красных (sentinel/byte-exact/fingerprint);
        откат -> 23 зелёных (точечный набор).
ГЕЙТ: review (code-reviewer, диф файлом tmp/142-diff.patch) -> docs/gates/142-review.md.
      FAIL -> одна волна правок -> один перезапуск; предел три прогона. PASS -> свёртка строки
      роадмапа, снятие маркера, push без запроса. Затем: утром 15.11 после батча (окно
      06:00-09:15 МСК) свежий захват + publish (замер длин wh_type <=30 по их §14 — в прогон),
      приёмка 135 (rowdiff >= 99,8 %, день эталона с владельцем), BALANCES_CAPTURE=1.
```
