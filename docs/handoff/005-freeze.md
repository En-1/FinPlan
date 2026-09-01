SHA: 9636c7a7a11e8eba88b9aacb53635119963722de
ТЕСТЫ: .venv/Scripts/python.exe -m pytest tests/ -q -> 561 passed / 4 failed / 29 errors (586.35s)
СОСТАВ КОММИТА: .specify/feature.json, src/cli.py, src/config/resolved_params.py, src/config/settings.py, src/extract/sources/balances_src.py, src/reconcile/balance_terms.py, src/reconcile/cutoff_gate.py, src/reconcile/granularity_gate.py, tests/support/, tests/unit/test_as_of_cutoff.py, tests/unit/test_dimension_joins.py, tests/unit/test_exit_codes.py, tests/unit/test_granularity_gate.py, tests/unit/test_mutation_harness.py, tests/unit/test_reserve_match_guard.py, tests/unit/test_reserve_match_key.py, tests/integration/test_invariant_mutations.py, tests/integration/test_reserve_acceptance.py, specs/005-sopostavlenie-rezerva-b6/
ОТЛОЖЕНО:
- src/reconcile/granularity_gate.py — G1 сравнивает МНОЖЕСТВА имён колонок в условии соединения, а не парность равенств; перепутанная парность (`rez.nom = o.ka AND rez.ka = o.nom`) даёт те же множества и проходит зелёным (найдено formula-verifier, не закрыто)
- src/reconcile/granularity_gate.py + tests/support/mutations.py — G5 сравнивает текст CTE, но не связываемые параметры; симметричная подмена `_EMPTY_SERIES` (значение `?` в `СерияНоменклатуры = ?`) меняет числа и остаётся зелёной; apply_symmetric не умеет мутировать не-строковые копии
- src/reconcile/granularity_gate.py:381-393 — G1 разбирает собранный текст условия соединения регулярками и берёт первое вхождение `JOIN rez … ON`; декой в многострочном строковом литерале перехватывает разбор, второй JOIN к тому же CTE не виден вовсе (тот же класс «перехват разбора», закрыт только для G5/CTE, не закрыт для условия соединения)
- src/reconcile/granularity_gate.py — размещение (_RZM_REG/_RZM) и население (_OST_ITOGI/_POP) не объявлены членами гейта; симметричные мутации там меняют публикуемые числа на тысячи штук — объявленный пробел покрытия, не закрыт в этой фиче
- tests/integration/test_reserve_acceptance.py — 6 независимых чтений B6 в фикстурах приёмки (should-fix code-reviewer, не рефакторено ради времени прогона)
- specs/002-otchet-po-zapusku/acceptance-launch-report.md — внутреннее противоречие в разделе «Часть B» (атрибуция резерву, опровергнутая фичей 005); файл не входит в этот коммит, передаётся владельцу отдельно
ОТКРЫТО: последний прогон formula-verifier (метод G5 на исходной константе) дал вердикт FAIL по двум блокирующим находкам выше (G1 множества/парность, G5 без параметров связывания). Смена метода закрыла классы «декой-CTE в комментарии» и «вложенный блочный комментарий с фальшивой скобкой» — эти два подтверждённо закрыты. Финальный контрольный /speckit-verify и /speckit-review после последней правки G5 не перезапускались в этом окне (заморозка). Полный прогон тестов этого окна показал 4 failed / 29 errors — конкретные имена тестов не сняты (заморозка запрещала дополнительный прогон для их извлечения); проверить перед снятием заморозки.
ГРАБЛИ:
- BI переписывает значения строк без изменения Adm*-полей — сравнение чисел между разными процессами/днями меряет дрейф данных, а не эффект правки; A/B обязано сниматься в одном процессе на одном as_of
- Мутационный гейт находил новую дыру на каждом независимом прогоне adversarial-проверки (5 подряд) — это свойство метода «разбор текста регулярками», а не исчерпанный список; при доработке ожидать шестую
- Реестр DECLARED_POPULATION_FILTERS в tests/unit/test_dimension_joins.py завязан на номера строк файлов — любая правка src/cli.py или balances_src.py требует сверки этих ключей вручную

---

# ОКНО ЗАКРЫТИЯ must-fix (2026-09-01), после FAIL обоих гейтов

БАЗА: 9636c7a (заморозка выше). ВХОД: docs/gates/005-verify.md, docs/gates/005-review.md.
ГЕЙТЫ В ЭТОМ ОКНЕ НЕ ЗАПУСКАЛИСЬ (мандат).

## ГЛАВНОЕ: закрыт ОДИН класс, а не три симптома

Три находки гейтов — перепутанная парность, соединение с чужим источником, подменённое значение
параметра — были одним классом: **гейт сравнивал ТЕНЬ предмета вместо предмета**. Множество имён
колонок — тень парности; имя алиаса — тень источника; текст `?` — тень значения. Все три
симметричны, поэтому инвариант сумм не видел их тоже. Закрыты одним правилом — сверяется предмет:

- `granularity_gate.DeclaredTerm.join_pairs` — условие соединения разбирается в ПАРЫ
  `(колонка члена, колонка населения)` и сравнивается с объявленными парами, а не двумя множествами
  имён (`_join_equalities` возвращает парность, а не два кортежа);
- `granularity_gate.DeclaredTerm.population_sources` — алиас правой части разрешается в ИМЯ
  ИСТОЧНИКА (`_alias_sources`: `FROM ost o` → `ost`), и оно обязано быть объявленным населением.
  Это и есть промотированная из deferred находка `granularity_gate.py:427-435`: прежняя проверка
  отвечала на «сколько источников», но не на «какой»;
- `granularity_gate.DeclaredParam` / `bound_params` + `_check_bound_params` — сверяются ЗНАЧЕНИЯ
  связываемых параметров с объявленными, по исходным константам, без разбора. Правило полноты:
  число `?` в `required_shape` обязано равняться числу объявленных параметров, иначе объявление
  отвергается на импорте (`__post_init__`), — поэтому НОВЫЙ `?` роняет гейт, а не проходит молча.

Контракт `specs/005-sopostavlenie-rezerva-b6/contracts/granularity-gate.md` приведён в соответствие:
переписан G1, добавлены раздел G5-param, обязательство S5, строки мутаций M-G1⁵/M-G1⁶/M-G1⁷/M-G5⁷,
поля `join_pairs` / `population_sources` / `bound_params` в таблице объявления члена.

## ОСНАСТКА (FR-015), выполнено ПЕРВЫМ

`tests/support/mutations.py` — `apply_symmetric` мутирует и не-текстовые копии (`_substitute`);
несовпадение типов и неподдерживаемый тип копии НАЗЫВАЮТСЯ через `MutationNotApplied`, а не роняют
`TypeError` из середины оснастки. Новая единица реестра `reserve-series-param`
(`balances_src._EMPTY_SERIES`, `balance_terms._EMPTY_SERIES`). Без этого дыру с параметром нечем
было покрыть тестом.

## ТЕСТ ОТСЕЧКИ (`tests/unit/test_as_of_cutoff.py`)

`test_b6_reserve_movements_are_cut` резал CTE по имени УДАЛЁННОГО соседа `kamap` и был зелёным по
построению (4 171 символ из 4 185). Срез переведён на разбор по балансу скобок
(`granularity_gate._extract_cte`). **После починки тест НЕ покраснел** — отсечка на месте, находки
в отсечке нет, останавливаться не потребовалось. Способность падать доказана: контроль
`test_b6_reserve_cut_check_can_fail` + ручная мутация `{cut}` в исходной константе роняет тест.

## МУТАЦИИ — все краснеют

Четыре объявленных класса (К1): `MIN` в пути сопоставления (`test_mg3_min_in_matching_path…`,
симметрично `test_symmetric_min_in_both_copies…`); `ka`/`MIN` вразнобой
(`test_asymmetric_matching_breaks_identity`, `test_symmetric_bridge_breaks_the_structural_gate`);
снятый `HAVING` (`test_mg2_prime_having_tampering_reddens_gate`, 4 параметризации);
подменённая `СерияНоменклатуры` (`test_symmetric_series_condition_breaks_the_structural_gate`).

Два симметричных варианта, ранее зелёных:
- перепутанная парность — `test_symmetric_swapped_join_pairing_reddens_gate` → G1;
- подмена `_EMPTY_SERIES` — `test_symmetric_series_parameter_substitution_reddens_gate` → G5.
Плюс промотированная находка: `test_symmetric_join_against_another_source_reddens_gate`,
`test_g1_rejects_join_against_the_wrong_source`, `test_g1_rejects_population_alias_pointing_at_another_source`.

## FR-009.2 — приёмочная база пересобрана, вырождения нет

`CASES_SECONDARY = ("0178825177", "0178825185", "0178825167")`. Правило отбора записано явно в
`tests/integration/test_reserve_acceptance.py`: знак Δ, `ka_rows <= bridge_rows`, обе стороны
остаются в публикуемом населении (`rows > 0` обоими путями), ранг `min(ka_pcs, bridge_pcs − ka_pcs)`.
Замер 2026-09-01, `as_of = 09:09:54`, `today = 2026-07-24`: 758 заявок / 8 154 строки под `bridge`,
752 / 8 077 под `ka`; правилу удовлетворяют 7 заявок, взяты три с наибольшим рангом
(0178825177: 52/57 → 21/22; 0178825185: 26/26 → 16/16; 0178825167: 10/16 → 5/5).
`test_secondary_case_bridge_loses_own_reserve` — **ЗЕЛЁНЫЙ, не skip**. Второй подбор не
потребовался.

## ПРОВЕРКИ ПЕРЕД КОММИТОМ

- приёмочный контрпример 0178822859 / ЦЯК20690025-01 — зелёный, `COUNT(*) = 0`
  (`test_misattributed_case_has_no_reserve_at_all`);
- `src/extract/sources/balances_src.py` и `src/reconcile/balance_terms.py` в диффе ОТСУТСТВУЮТ:
  идентичного кода сопоставления они не получили, независимость копий сохранена;
- расчёт B6 не трогался: изменений в формулах нет.

## ТЕСТЫ — один прогон, одно число

`.venv/Scripts/python.exe -m pytest tests/ -q` → **606 passed / 0 failed / 0 errors / 0 skipped**
(1 025,95 с, exit 0), 2026-09-01. `ruff check .` — чисто; `mypy src` — чисто (76 файлов).
То же число записано в `specs/005-sopostavlenie-rezerva-b6/tasks.md`, T037.
Состав: 594 теста коммита 9636c7a + 12 новых проверок этого окна = 606.

16 ошибок `INV-9` по источнику `ЗаяНеСогл` (`src/capture/validate.py:250`) на этом прогоне **не
воспроизвелись** — они обусловлены данными BI. Их не чинили, не маскировали и не помечали `xfail`
(долг Ш6, вне 005, решение владельца). Это ФАКТ прогона, а не закрытие долга: при других данных они
вернутся.

**Повторный прогон** (окно закрытия оставшихся must-fix, коммит `bbaa3f6349431ceb95999657f0fb114e40c4aa10`,
2026-09-01): та же команда → **606 passed / 0 failed / 0 errors / 0 skipped** (854,60 с, exit 0). Число
не изменилось — правка `:179,191` меняла способ разбора двух существующих тестов, новых не добавляла
(594 + 12 = 606, как и было). INV-9 снова не воспроизвелись.

## DEFERRED — найдено в этом окне СВЕРХ мандата, не чинилось

- ~~`tests/unit/test_as_of_cutoff.py:179,191` — срез CTE по имени соседа~~ — **ИСПРАВЛЕНО** в окне
  подготовки к гейтам (коммит `bbaa3f6`): оба теста переведены на `_extract_cte` (баланс скобок), как
  уже было сделано для `:193`. Зелёные в норме, краснеют при ручной инъекции отсечки в CTE `ost`/`rzm`.
- `src/reconcile/granularity_gate.py` — G5-param сверяет ЗНАЧЕНИЕ каждого объявленного параметра,
  но не ПОРЯДОК связывания: соответствие `?` ↔ значение задаёт `balances_params`, и гейт его не
  читает. При одном `?` разницы нет, при втором перестановка значений станет отдельным классом.
  Предел объявлен вслух в коде и в контракте (принцип V), не замолчан.
- `src/extract/sources/corrections_src.py:60` и `src/extract/sources/requests_src.py:35` — ещё две
  независимые копии `_EMPTY_SERIES` (блоки B2/B3). Ни одна не объявлена членом гейта; симметричная
  подмена там не покрыта ничем. Вне объёма 005.

Остальное из вердиктов (12 позиций verify + 12 review, кроме промотированной `427-435`) остаётся
в бэклоге нетронутым.

