# Specification Quality Checklist: Параллельность зерён поезда (М3)

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-12-15
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs) — формулировки описывают поведение
      поезда/зерён; единственные технические якоря (env-флаги, файл бандла, argv) — носители
      контракта, заданного мандатом и М2/М1б
- [x] Focused on user value and business needs — оператор поезда, полная загрузка, наблюдаемость
- [x] Written for non-technical stakeholders — сценарии на языке поезда/зерён/журналов
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain — открытых вопросов владельца в мандате нет
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (кроме именованных канонических команд канона
      юнит-набора — это контракт проекта, не деталь реализации)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified — перечислены по требованиям: параллельные POST, падение до
      вычитки, moment_signal при сбое другого зерна, совпадение recorded_at, дрейг A/B, отмена CI
- [x] Scope is clearly bounded — «Вне границы» в контексте
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- Критерии приёмки 1–5 мандата отражены в SC-001…SC-005 один к одному.
- FR-009 закрепляет правило «худшего» кода с детерминированным порядком (summary → balances →
  sales) — выбор правила (порядок поезда против числового максимума) обосновывается в plan.md.
- Дефолт режима (параллельный) и дефолт таймаута зерна — решения плана, зафиксированы в plan.md.
