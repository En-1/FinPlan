# Specification Quality Checklist: Выгрузка факта продаж в базу захвата (домен 2, grain sales)

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-11-26
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs) — термины T-SQL/BI-реплика/поезд CI —
      предметная область конвейера данных (по образцу домена 1, specs/007), не стек-решение
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders (доменных: владелец, оператор сверки, контур соседей)
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain — 0 маркеров: все пункты брифа закрыты живыми замерами
      (tmp/sales_dom2e/f/g, 26.11) либо решениями владельца 26.11; два вопроса усиления уходят в
      /speckit-clarify (не блокеры)
- [x] Requirements are testable and unambiguous (FR-001..FR-013 привязаны к запросу, замерам, контракту)
- [x] Success criteria are measurable (SC-001..SC-006)
- [x] Success criteria are technology-agnostic
- [x] All acceptance scenarios are defined (US1..US4)
- [x] Edge cases are identified — перечислены явно (сентинелы, NULL-маска, нетто-строки, будущие даты,
      Кратность NULL, идемпотентность, ЧИСЛО(10,2), Серия.Вес)
- [x] Scope is clearly bounded (вне границы: 0_other-продажи, Э1/Э2/Э3, ЗЗ-выходы)
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows (слепок, сверка, ТЗ соседям + тест-публикация, наблюдаемость)
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- Спецификация следует образцу домена 1 (`specs/007-balances-capture/spec.md`) — тот же класс фичи
  (новый grain через fin-plan), расхождений по структуре нет.
- Вопросы /speckit-clarify (усиление, не блокеры): (1) политика NULL-меры СтоимостьРуб в захвате;
  (2) аналитическая группа в зерне ТЗ соседям (потребитель Э2 без доступа к BI).
- Числа замеров (510 765/246 256/491 356 и пр.) — замер 26.11, окно 01.10–30.11.2026; перенесены в
  spec.md Clarifications и Assumptions.
