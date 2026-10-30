---
name: gitlab-issue
description: >-
  Создаёт GitLab issue по стандартному шаблону (фаза / сервис / тип / трек / приоритет /
  оценка) через GitLab REST API. Вызывать после /speckit-tasks для экспорта задач в GitLab
  или когда пользователь просит завести issue / тикет / задачу.
metadata:
  author: karatov-internal
  source: gitlab-bridge
---

# Skill: gitlab-issue

Создаёт GitLab issue для новой задачи по стандартному шаблону LoyaltyHub.

## Триггеры

Используй этот skill когда пользователь говорит:
- "создай issue для ...", "добавь задачу в GitLab ..."
- "заведи тикет на ...", "создай задачу ..."
- "нужно issue для сервиса/фичи/бага ..."

## Что делает skill

1. Собирает информацию о задаче (фаза, сервис, тип, описание)
2. Формирует title, description, labels, milestone по шаблону LoyaltyHub
3. Создаёт issue через GitLab API используя `GITLAB_TOKEN` и `PROJECT_ID` из окружения
4. Выводит номер и ссылку на созданный issue

## Переменные окружения

```bash
GITLAB_TOKEN=<personal access token или project token>
PROJECT_ID=<числовой ID проекта в GitLab>
GITLAB_URL=https://gitlab.com  # или self-hosted URL
```

## Инструкции для выполнения

### Шаг 1 — Уточни задачу

Если пользователь не указал — спроси (одним сообщением, не по очереди):
- **Фаза**: 1-8 (или вне фаз, тогда "backlog")
- **Сервис**: gateway / profile / loyalty / order / communication / scenario / segmentation / integration / catalog / campaign / notification / recommendation / web / pkg / infra
- **Тип**: backend / frontend / proto / infra / pkg / test / spec
- **Трек**: A (backend) или B (frontend/infra)
- **Приоритет**: P0-critical / P1-high / P2-normal / P3-low
- **Краткое описание**: что нужно сделать (1-2 предложения)
- **Оценка**: сколько дней AI-агенту на реализацию

### Шаг 2 — Определи milestone

| Milestone | Когда использовать |
|-----------|-------------------|
| M1: Dev Stack Up | Фаза 1 задачи |
| M2: Order MVP | Фаза 2 задачи |
| M3: Communications | Фаза 3 задачи |
| M4: Segments | Фаза 4 задачи |
| M5: Automation | Фаза 5 задачи |
| M6: Full Launch | Фазы 6-8, или не определено |

### Шаг 3 — Сформируй description по шаблону

```markdown
## Бизнес-ценность

<Что это даёт бизнесу / маркетологу / оператору — без технических деталей>

## Техническое задание

<Что конкретно нужно реализовать: файлы, методы, интеграции>

## Чеклист разработки (Spec-First)

- [ ] Создать `specs/` описание задачи (30 мин)
- [ ] AI-агент генерирует полную реализацию
- [ ] Code review разработчиком
- [ ] Unit-тесты (coverage ≥ 80%)
- [ ] Integration тест (если применимо)
- [ ] Merge Request утверждён и слит в `main`

## Критерии готовности (Definition of Done)

- [ ] <конкретный критерий 1>
- [ ] <конкретный критерий 2>
- [ ] <конкретный критерий 3>

---
**Трек**: Трек <A|B> | **Оценка (AI)**: <N> дней
```

### Шаг 4 — Сформируй labels

Всегда добавляй следующие labels (одна из каждой группы):

```
phase::<N>-<name>      # phase::1-foundation, phase::2-commerce, ...
priority::P<N>-<level> # priority::P0-critical, priority::P1-high, ...
type::<type>           # type::backend, type::frontend, type::infra, ...
svc::<service>         # svc::loyalty, svc::web, svc::pkg, ...
track::<A|B>           # track::A или track::B
status::backlog        # всегда backlog при создании
```

### Шаг 5 — Создай issue через GitLab API

Выполни следующий Python-код через Bash инструмент:

```python
import os, json, requests

GITLAB_URL = os.getenv("GITLAB_URL", "https://gitlab.com")
TOKEN = os.getenv("GITLAB_TOKEN")
PROJECT_ID = os.getenv("PROJECT_ID")

# Получить milestone_id по названию
milestones = requests.get(
    f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/milestones",
    headers={"PRIVATE-TOKEN": TOKEN},
    params={"per_page": 100}
).json()
milestone_id = next((m["id"] for m in milestones if m["title"] == "<MILESTONE_TITLE>"), None)

# Создать issue
payload = {
    "title": "<TITLE>",
    "description": "<DESCRIPTION>",
    "labels": "<COMMA_SEPARATED_LABELS>",
    "milestone_id": milestone_id,
}
result = requests.post(
    f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/issues",
    headers={"PRIVATE-TOKEN": TOKEN, "Content-Type": "application/json"},
    json=payload
).json()

print(f"Created issue #{result['iid']}: {result['web_url']}")
```

### Шаг 6 — Сообщи пользователю результат

Выведи:
```
✓ Issue создан: #<iid> — <title>
  Ссылка: <web_url>
  Labels: <labels>
  Milestone: <milestone>
```

## Правила именования title

Формат: `[P<phase>.<n>] <Сервис/Область> — <Краткое описание>`

Примеры:
- `[P1.1] Loyalty Service — Event Sourcing движок баллов`
- `[P3.7] Frontend: Template Editor — редактор Email/SMS шаблонов`
- `[P8.3] Load тесты — k6 200 RPS sustained`
- `[BUG] Profile Service — дедупликация по телефону не работает`
- `[TECH] pkg/redis — обновить до go-redis v9`

## Доступные labels (справочник)

### Phases
- `phase::1-foundation` — Фундамент
- `phase::2-commerce` — Коммерческое ядро
- `phase::3-communication` — Коммуникации
- `phase::4-segmentation` — Сегментация
- `phase::5-automation` — Автоматизация
- `phase::6-integration` — Интеграция
- `phase::7-recommendation` — Рекомендации
- `phase::8-launch` — Запуск

### Services
gateway, profile, loyalty, order, communication, scenario, segmentation,
integration, catalog, campaign, notification, recommendation, user, web, pkg

### Priority
- `priority::P0-critical` — блокирует фазу
- `priority::P1-high` — нужно в фазе
- `priority::P2-normal` — желательно
- `priority::P3-low` — после запуска

### Types
backend, frontend, proto, infra, pkg, test, spec

### Track
- `track::A` — Backend разработчик
- `track::B` — Frontend / Infra разработчик

## Ошибки и диагностика

| Ошибка | Причина | Решение |
|--------|---------|---------|
| 401 Unauthorized | Неверный GITLAB_TOKEN | Проверить токен в env |
| 404 Not Found | Неверный PROJECT_ID | Найти ID в Settings → General |
| 422 Unprocessable | Несуществующий label или milestone | Сначала запустить `bash scripts/gitlab-setup.sh` |
| ConnectionError | Нет доступа к GITLAB_URL | Проверить URL и сеть |

Если `GITLAB_TOKEN` или `PROJECT_ID` не заданы — сообщи пользователю:
> Для создания issue нужно задать переменные окружения:
> `export GITLAB_TOKEN=<token>`
> `export PROJECT_ID=<id>`
> Токен создаётся в GitLab: Profile → Access Tokens → Scopes: api
