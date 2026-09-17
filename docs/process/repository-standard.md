# Стандарт продуктового репозитория

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/process/repository-standard.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Этот каркас нужен, чтобы и человек, и LLM одинаково понимали, где что лежит.

## Базовая структура

```text
README.md
docs/
  00-index.md
  project-profile.md
  deployment-profile.md
  service-catalog-entry.yml
  roadmap.md         # эпик -> фичи: риск, статус, порядок, маршрут, окна, модель
  backlog.md         # отложенные находки: с измеренным эффектом / косметика
  gates/             # вердикты гейтов: <NNN>-verify.md, <NNN>-review.md
  handoff/           # артефакты заморозки и передачи между окнами
  runbooks/
ai/
  constraints.md
  allowed-tools.md
  self-checks.md
  output-format.md
  anti-patterns.md
  escalation-rules.md
src/                # весь прикладной исходный код
tests/              # модульные и интеграционные тесты, отдельно от src/
specs/
templates/
Dockerfile
docker-compose.dev.yml
.gitlab-ci.yml
CODEOWNERS
```

`roadmap.md`, `backlog.md`, `gates/` и `handoff/` появляются по ходу работы, а не при инициализации, но
место у них фиксированное: на них ссылаются правила процесса, и искать их в другом месте никто не будет.
Смысл каждого — [quality-gates.md](quality-gates.md) и
[../../templates/agent-workflow.template.md](../../templates/agent-workflow.template.md).

## Раскладка исходного кода

Правило едино для любого типа проекта:

- весь прикладной исходный код **должен** лежать под каталогом `src/`. Для монорепо это распространяется на каждый под-проект: `apps/<имя>/src/`, `services/<имя>/src/`, `packages/<имя>/src/`.
- в корне репозитория не должно быть `.py`/`.ts`/`.tsx`/`.js`/`.jsx`/`.go` и других исходных файлов кроме конфигурационных (`pyproject.toml`, `package.json`, `tsconfig.json`, `go.mod` и т.п.).
- тесты — в отдельном каталоге `tests/` (или `<под-проект>/tests/` для монорепо), а не вперемешку с исходниками.
- `Dockerfile` собирает образ из `src/` (например, `COPY src/ ./src/`).

## Для web + backend проекта

Рекомендуемая структура:

```text
apps/
  web/
    src/
    tests/
services/
  api/
    src/
    tests/
packages/
  ui/
    src/
  shared/
    src/
tests/
  e2e/
  integration/
docs/
```

## Для backend-only проекта

```text
src/
  api/
  domain/
contracts/
migrations/
tests/
docs/
```

## Что должно быть обязательно

- `README.md`
- `docs/project-profile.md`
- `docs/deployment-profile.md`
- `docs/service-catalog-entry.yml`
- `docs/architecture-brief.md` — короткий обзорный документ для архитектурного контроля и надзора (см. [templates/architecture-brief-template.md](http://gitlab.karatov.co/eslavyaninov/standarts/-/blob/main/templates/architecture-brief-template.md)).
- `src/` (или `<под-проект>/src/` для монорепо)
- `tests/`

`docs/service-catalog-entry.yml` обязателен для любого проекта. Он должен быть заполнен как карточка сервиса для человека и агента: технические capabilities, dependencies, endpoints и tags дополняются бизнес-целями, ценностью, аудиторией, сценариями использования, функциональным охватом и явными границами ответственности.
- `ai/*`
- `templates/*`
- `.gitlab-ci.yml`
- `CODEOWNERS`

Для React SPA и Python API, которые разворачиваются на production Docker host через Traefik, дополнительно применяйте [service-deployment-standard.md](service-deployment-standard.md) и эталонные шаблоны:

- `templates/service-react/`
- `templates/service-python/`

## Что не стоит делать

- смешивать документы процесса и случайные заметки в корне;
- держать правила для ИИ только в чате;
- хранить токены и пароли в репозитории;
- делать такую структуру, которую нельзя объяснить новому человеку за 5 минут.
