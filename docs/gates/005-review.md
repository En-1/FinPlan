# Гейт /speckit-review — фича 005 «Сопоставление резерва в B6»

verdict: **FAIL**
commit: 9636c7a7a11e8eba88b9aacb53635119963722de
base: 328196e546be60a95aa3fdde9b354cbbc4538c92
gate: /speckit-review → субагент `code-reviewer` (opus)
run: 2026-09-01, дифф 28 файлов / 5 634 строки
suite: **577 passed** / 0 failed / 16 errors / 1 skipped (замер `formula-verifier`, тот же коммит).
Ревьюер прогонял по частям: `tests/unit` + `tests/contract` — 547 passed (7 с);
`test_reserve_acceptance` — 4 passed / 1 skipped; `test_invariant_mutations` — 9 passed;
`test_capture_live` — 12 errors. `ruff` и `mypy` — чисто

## must_fix

- `tests/unit/test_as_of_cutoff.py:193` — `test_b6_reserve_movements_are_cut` стал **зелёным по
  построению**. Срез `sql.split("rez AS (")[1].split("kamap AS (")[0]`: дифф удалил `kamap AS (` из
  пути по умолчанию, поэтому второй `split` больше ничего не отрезает — захватывается 4 171 символ из
  4 185 всего запроса. Обе проверки (наличие таблицы регистра и `_CUT_RE.search`) проходят за счёт
  остальных CTE. Смоделировано симметричное удаление отсечки из `_REZ` (`{cut}` → пусто) — тест
  остаётся зелёным. Это ровно тот класс, ради которого писалась фича: проверка, потерявшая
  способность падать, и притом та, что стережёт отсечку резерва (FR-034).
  Направление фикса: резать CTE его собственным терминатором, как соседний
  `test_b6_upsert_aggregate_is_not_cut`, либо брать текст через `granularity_gate._extract_cte`.
  После правки предъявить, что тест краснеет при снятом `{cut}`.
- `specs/005-sopostavlenie-rezerva-b6/tasks.md:138` — T037 утверждает «567 passed, 1 skipped,
  0 failed»; `docs/handoff/005-freeze.md:2` фиксирует «561 passed / 4 failed / 29 errors»; фактический
  прогон на этом коммите даёт 577 passed / 16 errors / 1 skipped. Запись о выполненной задаче в
  поставляемом артефакте противоречит и заморозке, и состоянию — скрытая неполнота (принцип V).
  Направление фикса: актуализировать T037 фактическими числами и именами, пометив ошибки
  `test_capture_live` как предсуществующие и данными-обусловленные (`INV-9`, `ЗаяНеСогл`, долг Ш6);
  либо снять `[X]` с T037 до перепрогона.

## deferred (в бэклог; чинить в этом окне запрещено)

- `src/reconcile/granularity_gate.py:715` — `_check_declared_shape` делает `return`, если
  `cte_constants` пуст при заданном `required_shape`. Fail-open внутри fail-closed гейта: объявление
  с забытым `cte_constants` тихо откатывает G5 на разбор собранного текста, у которого уже найдено
  три обхода. `__post_init__` стережёт `population_key` и пару `<CUT>`/`cutoff_table`, но не эту.
- **SC-001 сегодня не выполнен в объявленной форме**: `test_secondary_case_bridge_loses_own_reserve`
  — skipped, все три `CASES_SECONDARY` (`0178825188`, `ЗС00377387`, `0178825327`) дают 0 строк / 0 шт
  обоими путями. По спеке skip = «не проверено». Существо критерия («оба знака в одном прогоне»)
  держат `test_both_directions_present_in_the_population` и
  `test_primary_case_shows_both_signs_row_by_row` — оба зелёные. Пересобрать `CASES_SECONDARY` до MR.
- `tests/integration/test_reserve_acceptance.py:206` — случай `(0,0)/(0,0)` попадает в ведро
  `degenerate` («оба пути дают одно и то же»), хотя `_require_case:172` для той же ситуации даёт
  отдельный диагноз «вышла из публикуемого населения»; сообщение уводит от настоящей причины.
- `tests/integration/test_reserve_acceptance.py:299,304` —
  `test_primary_case_shows_both_signs_row_by_row` жёстко падает, если внутри `ЗС00372537` останется
  одна сторона дефекта; докстринг соседнего теста сам описывает, что эта хрупкость уже давала ложный
  красный на дрейфе BI. Нужен громкий skip той же формы, что в `_require_case`.
- `src/cli.py:384-393` и `src/cli.py:461` — после `UsageError` значение `rez_match` может быть только
  `"ka"`, поэтому `invariant_is_defined(..., reserve_match=rez_match)` — мёртвая ветка, а `build_tab`
  параметр `reserve_match` не принимает: `--reserve-match ka|bridge` фактически «ka либо ошибка».
- `src/cli.py:609-705` (`reserve-match-ab`) — SC-004 требует число разошедшихся ключей; команда
  печатает только итоги и Δ по видам строк.
- `src/reconcile/granularity_gate.py:670,679-683` — `sql_of_copies` обращается к приватным
  `balance_terms._cte`, `_REZ_SUM`, `_PUBLISHED_SUM`, `_ROW_TERMS`; переименование уронит гейт
  `AttributeError` на импорте, а не сообщением G4 «копия не найдена» — вопреки его же контракту.
- `src/reconcile/granularity_gate.py:705` — `raise … from None` гасит исходный traceback; на CI
  теряется место срабатывания.
- `tests/unit/test_cutoff_gate.py:69` — обоснование в assert ссылается на «отсечку kamap», которой
  больше нет; в `src/reconcile/cutoff_gate.py:105-109` то же обоснование уже переписано.
- `specs/005-sopostavlenie-rezerva-b6/contracts/granularity-gate.md` — таблица объявления члена
  называет поле `copies`, реализация — `cte_constants`; строка «зелёный на всех шести конфигурациях»
  против фактических 12 параметризаций.
- `tests/unit/test_mutation_harness.py:80-87` — `test_registry_has_no_b6_specific_assumptions`
  проверяет только `isinstance(LOGIC_COPIES, dict)` и непустоту кортежей: зелёное по построению,
  SC-008 не доказывает.
- `docs/roadmap.md:413` — ссылка `balances_src.py:172` на мост `kamap` устарела (теперь
  `_KAMAP_BRIDGE`, строка 160), статус строки по завершении фичи не обновлён.

### Подтверждено как уже отложенное в `docs/handoff/005-freeze.md` — повторно не заводится

`granularity_gate.py:502,509,514` (G1 через `set`) · `granularity_gate.py` + `tests/support/mutations.py`
(G5 без связываемых параметров; `apply_symmetric` не мутирует не-строковые копии) ·
`granularity_gate.py:381-393` (`_join_columns` берёт первое вхождение) ·
`granularity_gate.py:259-281` (`_RZM`/`_POP` не объявлены членами) ·
`tests/integration/test_reserve_acceptance.py` (6 независимых чтений B6 в фикстурах).

> Первые два из них `/speckit-verify` поднял до **must_fix** — он измерил их эффект на живом BI
> (+1 825 шт / +1 528 строк на публикуемом населении). Вердикт verify по ним и есть блокирующий.

## Что проверено и признано корректным

- **Р1 — тавтологии нет.** `balances_src._REZ` и `balance_terms._REZ` — два независимых строковых
  литерала; общей константы, функции или импорта одной копии из другой нет. Якорь симметрии —
  третье место, `granularity_gate.DECLARED_TERMS[...].required_shape`, сравниваемое с **исходными
  константами** через `importlib`, а не с разобранным текстом. Симметричная мутация обеих копий
  роняет гейт (`test_symmetric_min_in_both_copies_reddens_gate`,
  `test_symmetric_bridge_breaks_the_structural_gate`, `test_symmetric_join_key_change_reddens_gate`).
- **Р2 — гейт fail-closed** на всех заявленных путях: неизвестный `GROUP BY`, выражение вместо
  колонки, не-цепочка равенств, `HAVING` вне формы, двойное объявление CTE, ненайденная константа.
  Комментарии снимаются с сохранением раскладки. Ложных срабатываний нет на 12 конфигурациях.
  Пробел покрытия (`rzm`, население) объявлен вслух в докстринге — принцип V соблюдён.
- **Р3 — оснастка.** `apply_symmetric` проверяет изменение текста **каждой** копии и падает
  `MutationNotApplied` с именем незатронутой (FR-008); тождественная подстановка и необъявленная
  единица отвергаются. Перекрёстная сверка двух реестров закрыта тестами.
- **Р4 — ограждения FR-013** покрыты четырьмя тестами: через флаг, через `RESERVE_MATCH` в окружении,
  **до** `get_connection`, и контроль «штатный режим не отвергается».
- **Р5 — обычное ревью.** Секретов и ПДн в диффе нет. Код возврата 21 уникален (19 занят
  `PublishError`, 20 — `settings`), уникальность закреплена `tests/unit/test_exit_codes.py`.
  Число `?` совпадает с числом параметров в обоих режимах. Гейт стоит и в `build-report`, и в
  `capture`, до `build_tab`, безусловно — закреплено AST-проверками.
- **Р6 — границы.** `plan_balances_src.py` и `requests_src.py` в диффе отсутствуют (SC-007).
  Разрастание с 4 до 7 файлов `src/` оправдано: `cutoff_gate.py` — только комментарий,
  `resolved_params.py`/`settings.py` — реестр режима, `cli.py` — ограждение и A/B-команда.
  `specs/002-.../acceptance-launch-report.md` в коммит не входит.
- **Р7 — тесты.** Каждая текстовая мутация сопровождается `assert mutated != sql`; «громкий skip»
  реализован сообщениями, явно говорящими «НЕ УСПЕХ». Тесты
  `test_symmetric_*_is_invisible_to_the_sum_identity` зелёные намеренно и это задокументировано как
  фиксация причины, а не как проверка.
