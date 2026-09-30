# Вердикт гейта — фича `113` «масса в чистоте расходится с эталоном оператора»

## Круг `1` — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **PASS**
commit: `22c0280` (единственный коммит окна 113 с изменением кода)
base: `b53b369`
предыдущий круг: нет (первый прогон)
gate: `/speckit-review` → субагент `code-reviewer` (Sonnet 5), **один** прогон
run: 2026-09-24, область — `git show 22c0280` (7 файлов); остальные коммиты окна 113 — документные,
кода не меняют, вне предмета review
вне предмета: нет
suite: `tests/unit/test_fineness.py` + `test_fineness_mutations.py` → `26 passed` (точечный прогон
ревьюера; полный набор кода — предмет `verify`, прогнан отдельно на этом же SHA дважды, см.
`docs/gates/113-verify.md`)

### Ограничения утверждения

- Ревью — точечное чтение диффа `22c0280` плюс явная трассировка пути величины; не заменяет полный
  прогон тестов (это `verify`).
- Зависимость от внешних данных: нет (весь предмет ревью — чтение кода, без обращения к BI).

### Главный вопрос ревью (прецедент 110-review — «величина теряется между слоями»)

Проверено ЧТЕНИЕМ КОДА, не только заявлением заморозки: правка константы `FINENESS_LOWER_BOUND`
(`src/config/resolved_params.py`) реально ИМПОРТИРУЕТСЯ (не копируется) в `src/transform/fineness.py`,
и `fine_fraction()`/`resolve_row_fine_result()` — единственная точка расчёта на обоих путях:

- **Лист-источник**: `aggregate.py::_row_fine_mass` → `AggRow.qty_fine` → `operator_sheets.py`
  (суммирование по группам) → `excel/operator_sheets_writer.py` (запись в xlsx) — без потерь.
- **Payload капчура**: `capture/grains.py::to_capture_row` → `CaptureRow.mass_fine_g` →
  `capture/publisher.py` (payload `POST /capture/load`, контрольная сумма) — без потерь.
- **Свёртка `detail → summary`** (`report_from_capture.py::to_summary_rows`) — ИМЕННО здесь окно 110
  однажды нашло потерю величины. В этом коммите поле `mass_fine_g` явно переносится и суммируется
  при коллизии ключа — потери нет.
- Грепом всего `src/` по `Содержание|soderzhanie|Проба|proba` подтверждено: второй копии логики
  расчёта чистоты в проекте нет (омонимы — «проба» синхронизации в `readiness.py`/`freshness.py` —
  к делу не относятся).

## must_fix

Пусто.

## deferred

- **`test_class2_lower_bound_off_by_one_reddens` — «слабая форма» мутации** (подменяет функцию
  целиком, не продуктивную константу) — тот же класс, что уже отмечен в `docs/backlog.md` для
  `class2/3/5/6` окна 110. Не новая находка этого коммита, старый долг не расширен. Контраст:
  новый `test_class7_old_lower_bound_50_reddens_on_low_but_legitimate_proba` — «сильная форма»
  (патчит саму константу через `monkeypatch.setattr(fineness, "FINENESS_LOWER_BOUND", ...)`, реально
  идёт через продуктивный код).

## Правки после `PASS`

- 2026-09-29 (окно 114, сведение SHA `22c0280`→`ba3caaa` для кода 113): `git show ba3caaa -- src/ tests/` — одна строка комментария в `src/config/resolved_params.py:146` (`0,4691…0,5449` → `0,4689…0,5448`), поведение не затронуто; самотест `test_fineness.py` + `test_fineness_mutations.py` на `ba3caaa` — `26 passed`, как у ревьюера. `bc8eda3` окна 112 в предмет этого гейта не входит (свой `PASS`, `112-verify.md`).

## Критерии приёмки из спеки

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| Величина не теряется между слоями (прецедент 110-review) | PASS | прочитаны оба пути целиком (лист и payload), включая критичную свёртку `detail→summary`, конкретные `путь:строка` |
| Единственность точки расчёта | PASS | grep всего `src/` на предмет второй копии — не найдена |
| Мутационные тесты покрывают правку | PASS | `test_class7` — сильная форма, патчит константу |
| Секреты/чувствительные данные в диффе | PASS | не найдены |
| Документация (backlog, research.md, contract) непротиворечива коду | PASS | сверено построчно |

## Архив

(круг 1 — первый; архива нет)

- 2026-09-30 (окно 115, сведение SHA `ba3caaa`→`76fdb7f` для кода 113): `git diff ba3caaa HEAD` по файлам предмета (`src/cli.py`, `src/config/resolved_params.py`, `src/transform/fineness.py`, `tests/unit/test_fineness*.py`, `test_reporting_month_wiring.py`) — пусто; между ними только новые файлы окна 109 (`src/capture/scheduled.py` и тесты), предмета не касаются; самотест `test_fineness.py` + `test_fineness_mutations.py` — `26 passed`.
