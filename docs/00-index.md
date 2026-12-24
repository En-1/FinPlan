# Каталог документов — ФинПлан

Главная точка входа — [README.md](../README.md). Быстрый контекст для агента — [AGENTS.md](../AGENTS.md).

## Профиль проекта

- [project-profile.md](project-profile.md) — назначение, тип (batch/ETL), стек, capabilities, критичные зоны.
- [deployment-profile.md](deployment-profile.md) — batch-профиль запуска: расписание, входы/выходы, CI variables, откат.
- [architecture-brief.md](architecture-brief.md) — карточка для архитектурного контроля: границы, интеграции, данные, риски.
- [db-schema-dump.md](db-schema-dump.md) — механический снимок схемы БД (таблицы, колонки, без данных) для пакета внешней LLM.
- [service-catalog-entry.yml](service-catalog-entry.yml) — машинно-читаемая карточка сервиса (корпоративный реестр).
- [roadmap.md](roadmap.md) — эпик «Планирование запуска и остатков», этапы 1–8, риск/статус.
- [backlog.md](backlog.md) — хвосты гейтов с измеренным эффектом vs косметика; правило ротации записей.

## Как вести задачу

- [task-spec](../templates/task-spec.md) — описание задачи (для точечных правок вне speckit).
- [implementation plan](../templates/implementation-plan.md) — план для среднего/высокого риска.
- [review checklist](../templates/review-checklist.md) — чек-лист проверки перед MR.
- [merge request template](../templates/merge-request-template.md) — шаблон MR.
- [project-readiness](../templates/project-readiness.md) / [release-readiness](../templates/release-readiness.md) — готовность.
- [agent-workflow](../templates/agent-workflow.template.md) — памятка: оркестрация агентов, окна и пороги контекста, точки фиксации, закрытый мандат, гигиена контекста.
- [gate-verdict](../templates/gate-verdict-template.md) — формат вердикта гейта → `docs/gates/<NNN>-<gate>.md`.
- [handoff](../templates/handoff-template.md) — заморозка и передача состояния окна → `docs/handoff/<NNN>-freeze.md`.
- [phase-opening-prompt](../templates/phase-opening-prompt.md) — стартовый промпт фазы — вход следующего окна при плановом разрезе (`docs/handoff/<NNN>-opening.md`); пишется тем же коммитом, что и заморозка.
- [process/model-and-effort.md](process/model-and-effort.md) — почему модели такие, кто и когда переключает, цена переключения, что наследуют субагенты.
- [process/discrepancy-triage.md](process/discrepancy-triage.md) — разбор расхождения с владельцем, исправление в том же окне, реестр допущений расчёта ([шаблон реестра](../templates/calc-assumptions-template.md), [стартовый промпт](../templates/discrepancy-triage-prompt.md)).
- [calc-assumptions.md](calc-assumptions.md) — **реестр допущений расчёта**: пороги, fallback, умолчания, фильтры, округления с `файл:строка` и статусом; вход окна «разбор расхождения» и сверка `verify`. Сверху — 13 строк «владельцу посмотреть».
- [planning-chat-prompt](../templates/planning-chat-prompt.md) — стартовый промпт планирующего чата и правила его ротации.
- [planning-handoff-template](../templates/planning-handoff-template.md) — канон структуры записки передачи.

## Артефакты процесса

- `gates/` — вердикты гейтов по фичам: [005-verify.md](gates/005-verify.md), [005-review.md](gates/005-review.md). Вердикт = закоммиченный файл; отчёт в чате не считается.
- `handoff/` — заморозка состояния **окна**: [005-freeze.md](handoff/005-freeze.md). Вход гейт-прогона.
- [backlog.md](backlog.md) — отложенные находки; планирующий чат читает при декомпозиции.
- [process/planning-handoff.md](process/planning-handoff.md) — записка передачи планирующего контура; **ведётся непрерывно**, читается при ротации. Архив — [handover-2026-08-14.md](handover-2026-08-14.md) (устарел).
- `issues/` — черновики GitLab issue для чужих зон: [draft-zayanesogl-inv9-period.md](issues/draft-zayanesogl-inv9-period.md).

## Процесс (стандарт)

- [risk-classification.md](process/risk-classification.md) — как определять риск.
- [delivery-lifecycle.md](process/delivery-lifecycle.md) — маршрут по шагам.
- [quality-gates.md](process/quality-gates.md) — обязательные проверки (зеркало стандарта).
- [gate-lessons.md](gate-lessons.md) — уроки гейт-прогонов ФинПлана (вынесены из quality-gates 2026-09-17).
- [testing-baseline.md](process/testing-baseline.md) — команды тестов/`typecheck:strict`, **golden-master**, покрытие по риску.
- [environments.md](process/environments.md) — среды dev/test/prod и Docker.
- Hermes-слой (в каноне, в проекте — только скиллы гейтов в `.hermes/skills/`): [agent-platforms.md](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/docs/process/agent-platforms.md) — матрица платформ и делегирование, [workstation-rebuild-hermes.md](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/docs/process/workstation-rebuild-hermes.md) — станция Hermes, [.hermes/README.md](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/.hermes/README.md) — карта слоя (`speckit-verify` / `speckit-review` / `speckit-gate-loop`).
- [repository-standard.md](process/repository-standard.md) — стандарт структуры репозитория.
- [security-baseline.md](process/security-baseline.md) — базовые правила безопасности.

## GitLab и выкладка

- [gitlab-repositories-and-deploy.md](process/gitlab-repositories-and-deploy.md) — один контур: единственный репозиторий origin, пуш без доп. согласования (решение владельца 11.12; в копии стандарта — проектное исключение).
- [gitlab-issues-milestones.md](process/gitlab-issues-milestones.md) — задачи и этапы.
- [gitlab-token-policy.md](process/gitlab-token-policy.md) — политика GitLab-токена для ИИ.
- [playbooks/release-flow.md](playbooks/release-flow.md) — ход релиза.

## Правила для ИИ

- [01-start-here.md](01-start-here.md) · [02-visual-map.md](02-visual-map.md) · [04-control-tips.md](04-control-tips.md)
- [constraints.md](../ai/constraints.md) · [allowed-tools.md](../ai/allowed-tools.md) · [self-checks.md](../ai/self-checks.md)
- [output-format.md](../ai/output-format.md) · [anti-patterns.md](../ai/anti-patterns.md) · [escalation-rules.md](../ai/escalation-rules.md)
- [language-policy.md](language-policy.md) · [00-glossary-ru.md](00-glossary-ru.md)
