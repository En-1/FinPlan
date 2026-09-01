# Specification Quality Checklist: Сопоставление резерва в B6

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-08-26
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

**Замечание по первому пункту.** Спецификация называет конкретные таблицы, колонки и два файла
(`balances_src.py`, `balance_terms.py`). Это **сознательное** отступление, согласованное со стилем
`specs/003-*`: предмет фичи — дефект сопоставления в конкретном месте, и «технологически нейтральная»
формулировка сделала бы требование непроверяемым. Языки/фреймворки/структура кода не предписаны;
**как** чинить (форма независимости члена, судьба моста) оставлено плану.

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain — закрыты в `/speckit-clarify` (сессия 2026-08-26,
      4 вопроса): Q1 критерий подтверждения семантики, Q2 форма независимости инварианта, Q3 судьба
      моста, Q4 форма проверки приёмочного случая.
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [ ] Success criteria are technology-agnostic — SC-001…SC-007 сформулированы в величинах отчёта
      (штуки, масса, доля строк, число ключей, PASS/FAIL гейта), но опираются на имена сущностей 1С/BI.
      Принято как соответствующее домену: отчёт **и есть** про эти сущности.
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification (в границах замечания выше)

## Трассируемость требований к историям

| Требование | История | Критерий |
|---|---|---|
| FR-001, FR-002 | US1 | SC-002 |
| FR-003 | предусловие всех | SC-006 |
| FR-004, FR-011 | US3 | SC-005 |
| FR-005, FR-006 | US2 | SC-003 |
| FR-007, FR-008 | US2 | SC-003 |
| FR-009 | US1 | SC-001 |
| FR-010 | US3 | SC-004 |
| FR-012 | границы | SC-007 |
| FR-013 | US3 | ограждения режима (не по умолчанию / не публикует / вне инварианта) |
| FR-014 | US3 | SC-005 |

## Notes

- Items marked incomplete require spec updates before `/speckit.clarify` or `/speckit.plan`.
- Единственный незакрытый пункт — доменные имена 1С/BI в критериях: принято как необходимое для
  проверяемости, «технологически нейтральные» SC были бы неизмеримы.
- **Два решения Q3/Q4 несут принятую цену**, и её нужно держать на виду у плана и ревью:
  (1) диагностический режим оставляет `MIN`-сопоставление в коде — ограждения FR-013 обязаны быть
  реализованы, иначе флаг со временем снова станет путём;
  (2) приёмочный случай не заморожен — он умрёт вместе с заявкой, поэтому постоянный гейт здесь
  только один: мутационные проверки FR-007 (и в первую очередь **симметричный** класс (а)).
- Риск фичи — **высокий** (меняются числа расчёта): обязательны `/speckit-verify`, `/speckit-review`
  и `formula-verifier` перед MR; по классификации `docs/process/risk-classification.md` — уровень как
  у расчётных этапов.
