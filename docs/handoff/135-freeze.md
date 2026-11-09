# Заморозка и передача — окно 135 «Этап 4, домен 1: выгрузка товарных остатков» (фича 007)

> Шаблон `templates/handoff-template.md`. Пишется до коммита; вход гейт-прогона.

```text
БАЗА: 07fb9e4 (голова на старте — a513606: сверху один docs-коммит ротации мета-каталога)
ФАЗА: SDD + реализация (продолжение по слову владельца «Продолжай» после точки ротации
      tasks.md), завершена до приёмки; гейты — следующий шаг этого же окна
SHA: 3f19036 (диапазон 07fb9e4..3f19036; круги: круг 1 review FAIL → волна 5b1be89+b659a98 → круг 2 review FAIL (М2/С3) → волна 2 = 3f19036; N1 круга 2 отклонён окном с обоснованием — литеральный серийный JOIN удерживает соединение в поле зрения конституционного гейта лукапов)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -q -> 1007 passed / 0 failed / 1 skipped
  SKIP: 1 skipped — тот же условный скип, что на входе окна (эталон входа 981/0/1), условие не менялось;
        deselected 52 (сверено --collect-only -q: 1060 collected, 52 deselected; на входе 49 — +3
        новых data_dependent ФЗ-теста tests/integration/test_balances_fd.py)
СОСТАВ ЧИСЛА: 981 базы + 26 новых (tests/unit/test_balances_grain.py) = 1007
СОСТАВ КОММИТА (диапазон):
  d855096 specs/007-balances-capture/spec.md + checklists/requirements.md
  9b0b34a specs/007-balances-capture/{plan,research,data-model,quickstart}.md + contracts/balances-grain-extension.md
  64db8b9 specs/007-balances-capture/tasks.md
  9c1bb56 specs/001-*/params.md (раздел «Этап 4») + docs/contracts/capture-register-v1.md (§3/§4.6/§9 — аддитивно)
  d8a3147 src/capture/{model,grains→balances_grain,validate,fingerprint,publisher,service,scheduled,retention}.py,
           src/extract/sources/goods_balances_src.py, src/config/{resolved_params,source_registry}.py,
           src/cli.py (capture-balances), tests/unit/{test_balances_grain.py, test_admdeleted_gate.py}
  cb87ae8 docs/data-freshness.md (раздел домена) + docs/calc-assumptions.md (Б1–Б7)
  6099127 scripts/rowdiff_balances.py + tests/integration/test_balances_fd.py + tasks/spec/roadmap
  (src-коммиты d8a3147/6099127 — push ПОСЛЕ слова владельца; docs — запушены)
СДЕЛАНО: T001–T014, T016–T020, T022 (tasks.md, отмечены):
  полный SDD (spec/plan/tasks + data-model + контракт-расширение); реализация grain balances
  на точках расширения 2.5 (исследовательская карта — research §5); T-SQL товарных секций
  единого запроса (без ЗЗ — research §1; вырез таб2); параметры 11→8 (&ДЖерум TODO-резолв,
  НБ-строки DISTINCT-подтверждены); INV-B1..B4; fields_for по grain — отпечатки существующих
  grain байт-в-байт неизменны (регресс-тест); реестр: 6 фактовых + 2 справочных таблицы,
  классы .Итоги = upsert-агрегат ПО ЗАМЕРУ (100% AdmUpdated>AdmInserted, 84 036/31 значений —
  НЕ снимки); AdmDeleted-снимок схемы дополнен (5 таблиц; у шапок документов колонки нет);
  шаг поезда после основного слепка (env BALANCES_CAPTURE, журнал balances_ok/failed, код 32);
  ретенция balances=6 (до замера тела); 26 тестов; мутационное зондирование: 4 RED + 1 выжившая
  (> vs >= в zero-mass) — дыра закрыта тестом test_fold_balances_negative_qty_is_not_zero_mass;
  живой smoke capture-balances: readiness-гейты и отказ-механика штатны (вечер — батч не
  стабилен, CaptureRejected 17, версия не создана — верное поведение гарантий §6);
  rowdiff-заготовка приёмки; ФЗ-тесты (data_dependent); реестр допущений Б1–Б7; роадмап-строка 4
НЕ СДЕЛАНО: T015 — прогон сверки (эталон 1С снимает оператор в ДЕНЬ приёмки, REQ-1);
  T021 — утренний стенд-поезд/первый поезд (первый реальный замер тела и паспорта; вечерний
  smoke прошёл до гейта готовности корректно)
ОТЛОЖЕНО: backlog — (1) оптимизация SQL домена: первая строка ≈13 мин живой BI (коррелированные
  анти-соединения; canonical 31:19 из-за живых freshness-гейтов по тяжёлым Продажи/Реализация —
  MAX ≈ 41 с без индекса Adm*); (2) класс Продажи подтвердить classify-sources первым прогоном;
  (3) свежесть тяжёлых таблиц — кандидат на индексы со стороны BI (вопрос владельцу)
ОТКРЫТО: (1) справочник ГруппировкиСкладов не синхронизирован в BI — ветвь «ОСП ТТ» и
  анти-фильтр ДопРозн не применяются (допущение Б3, вопрос владельцу BI; видно в сверке по
  ТипСклад); (2) &ДЖерум резолвлен по точному имени, подтверждение владельцем — до прод-прогона;
  (3) меры Резерв/ПутиКЗХ/ПутиТранз несут вес в колонке количества (буква исходника, Б2) —
  вопрос владельцу в приёмке; (4) сервис fin-plan: примет ли grain balances с NULL-колонками —
  первый publish (стенд) снимет
ДАЛЬШЕ: гейты этого окна — verify (инварианты нового grain: INV-B, состав, счётчики, контракт
  §4.6, трасса FR→код→тест) + review (diff 07fb9e4..6099127 свежим взглядом); вердикты —
  docs/gates/135-{verify,review}.md на SHA 6099127. Приёмка (окно приёмки): утренний
  стенд-поезд → первый паспорт/замер тела → пересчёт ретенции от факта → эталон 1С оператора →
  rowdiff ≥ 99,8 % → отнесение расхождений
ГРАБЛИ: (1) `.Итоги` товарных остатков НЕ снимки — класс ставится замером (100% мутаций), не по
  имени-прецеденту ОстаткиЗаявок.Итоги; (2) у шапок документов в BI нет AdmDeleted — гигиена
  только по ТЧ; (3) edit-инструмент падает на многострочных якорях в CRLF-файлах — правки
  скриптами/однострочными якорями; (4) круг 1 review: регистрация справочника в реестре включает
  гейты лукапов — серийные JOIN обязаны стать LEFT (конституция 1.4.0) И проверяется битая
  серия ISNULL(Вес,0)+zero-mass, не потерей строки; замена «JOIN X» → «LEFT JOIN X» глобально
  ловит уже-LEFT вхождения («LEFT LEFT») — проверять двойные ключевые слова
```

## Трассировка FR → код → проверка (для verify)

| FR | Код | Проверка |
|---|---|---|
| FR-001/FR-002 товарные блоки, без ЗЗ | `src/extract/sources/goods_balances_src.py` (_SQL: 9 UNION-веток, ЗЗ отсутствует) | test_goods_balances_params_order; сверка — T015 |
| FR-003 зерно/меры | `goods_balances_src.py` (вырез таб2, КоличествоШт=замер ТЗ) + `balances_grain.py` | test_to_capture_row_balances_field_semantics, test_balances_key_distinguishes_wh_type |
| FR-004 классификация | `goods_balances_src.py` (таб2 CASE, гейт opt_h) | живая сверка + замер 430 285/16 958 810,72 |
| FR-005 контракт аддитивно | `docs/contracts/capture-register-v1.md` §4.6; `fingerprint.fields_for` | test_fields_for_balances_is_own_set, test_existing_grain_fingerprint_regression_after_fields_for |
| FR-006 ФЗ производных | не дублируются; `tests/integration/test_balances_fd.py` | data_dependent: 2 passed |
| FR-007 as_of/свежесть | `source_registry.py` (блок bal), `_source_stamps(grain)` | test_source_registry.py 10 passed; freshness_live |
| FR-008 параметры | `resolved_params.py` (CONTRACTOR_JEROOM), NB_* | params.md «Этап 4»; test_goods_balances_params_order |
| FR-009 AdmDeleted-гигиена | WHERE каждого источника + `adm_deleted_counts` | снимок схемы + test_admdeleted_gate (unit+integration) |
| FR-010 ретенция | `retention.py` balances=6 | test_retention_limit_for_balances_is_conservative_until_measured |
| FR-011 сверка | `scripts/rowdiff_balances.py` | приёмка (T015) |
| FR-012 поезд | `scheduled.py` (BALANCES_CAPTURE, код 32), `cli.py capture-balances` | test_resolve_balances…, test_balances_capture_argv…; вечерний smoke |
| FR-013 реестр допущений | `docs/calc-assumptions.md` Б1–Б7 | коммит cb87ae8 |
