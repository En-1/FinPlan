# Каталог документов — ФинПлан

Главная точка входа — [README.md](../README.md). Быстрый контекст для агента — [CLAUDE.md](../CLAUDE.md).

## Профиль проекта

- [project-profile.md](project-profile.md) — назначение, тип (batch/ETL), стек, capabilities, критичные зоны.
- [deployment-profile.md](deployment-profile.md) — batch-профиль запуска: расписание, входы/выходы, CI variables, откат.
- [architecture-brief.md](architecture-brief.md) — карточка для архитектурного контроля: границы, интеграции, данные, риски.
- [service-catalog-entry.yml](service-catalog-entry.yml) — машинно-читаемая запись для Service Catalog MCP.
- [roadmap.md](roadmap.md) — эпик «Планирование запуска и остатков», этапы 1–8, риск/статус.

## Как вести задачу

- [task-spec](../templates/task-spec.md) — описание задачи (для точечных правок вне speckit).
- [implementation plan](../templates/implementation-plan.md) — план для среднего/высокого риска.
- [review checklist](../templates/review-checklist.md) — чек-лист проверки перед MR.
- [merge request template](../templates/merge-request-template.md) — шаблон MR.
- [project-readiness](../templates/project-readiness.md) / [release-readiness](../templates/release-readiness.md) — готовность.
- [agent-workflow](../templates/agent-workflow.template.md) — памятка по оркестрации агентов.

## Процесс (стандарт)

- [risk-classification.md](process/risk-classification.md) — как определять риск.
- [delivery-lifecycle.md](process/delivery-lifecycle.md) — маршрут по шагам.
- [quality-gates.md](process/quality-gates.md) — обязательные проверки.
- [testing-baseline.md](process/testing-baseline.md) — команды тестов/`typecheck:strict`, **golden-master**, покрытие по риску.
- [environments.md](process/environments.md) — среды dev/test/prod и Docker.
- [repository-standard.md](process/repository-standard.md) — стандарт структуры репозитория.
- [service-discovery.md](process/service-discovery.md) — дедупликация через Service Catalog / GitLab MCP.
- [security-baseline.md](process/security-baseline.md) — базовые правила безопасности.

## GitLab и выкладка

- [gitlab-repositories-and-deploy.md](process/gitlab-repositories-and-deploy.md) — два контура (форк + upstream).
- [gitlab-issues-milestones.md](process/gitlab-issues-milestones.md) — задачи и этапы.
- [gitlab-token-policy.md](process/gitlab-token-policy.md) — политика GitLab-токена для ИИ.
- [mcp-installation.md](process/mcp-installation.md) — установка MCP (GitLab, Service Catalog).
- [playbooks/release-flow.md](playbooks/release-flow.md) — ход релиза.

## Правила для ИИ

- [01-start-here.md](01-start-here.md) · [02-visual-map.md](02-visual-map.md) · [04-control-tips.md](04-control-tips.md)
- [constraints.md](../ai/constraints.md) · [allowed-tools.md](../ai/allowed-tools.md) · [self-checks.md](../ai/self-checks.md)
- [output-format.md](../ai/output-format.md) · [anti-patterns.md](../ai/anti-patterns.md) · [escalation-rules.md](../ai/escalation-rules.md)
- [language-policy.md](language-policy.md) · [00-glossary-ru.md](00-glossary-ru.md)
