# Визуальная карта процесса

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/02-visual-map.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Три схемы, которые отвечают на разные вопросы: какой маршрут, где я сейчас, какой файл/скилл вызывать, и где физически живёт ПО проекта.

## Бизнес-схема разработки сервиса

Схема для обсуждения с бизнес-пользователями: показывает путь от настройки ПК и создания репозитория до production-домена и вспомогательных сервисов для ИИ-агента.

![Как создаётся и запускается новый сервис](assets/service-development-infographic.svg)

## Архитектура production-деплоя

Техническая схема для архитектора, разработчика и DevOps: GitLab CI собирает образ, production-сервер подтягивает его из registry, Traefik маршрутизирует HTTPS-трафик по hostname.

![Архитектура развёртывания сервисов](assets/service-deployment-architecture.svg)

Вспомогательные сервисы наблюдаемости, GitLab и каталога сервисов не встраиваются в каждый проект. Их конфигурация находится в зоне ответственности корпоративного архитектора ПО. Сервис отдаёт стандартные сигналы (`/healthz`, `/readyz`, `/metrics`, stdout-логи), а утверждённый MCP-контур предоставляет агенту и архитектору человекочитаемый доступ к статусам, логам, метрикам и карточкам сервисов.

## Маршрут от идеи до релиза

```mermaid
flowchart TD
    Start(["Идея или баг"]) --> S1["1. Task spec<br/><i>templates/task-spec.md</i><br/><i>speckit-specify → speckit-clarify</i>"]
    S1 --> S2{"2. Риск?"}
    S2 -->|Низкий| Short["Короткий маршрут"]
    S2 -->|Средний или высокий| Full["Полный маршрут"]

    Short --> S3a["3. Промпт для ИИ<br/><i>templates/llm-task-prompt.md</i>"]
    Full --> S3b["3. Implementation plan<br/><i>speckit-plan → speckit-tasks</i><br/><i>templates/implementation-plan.md</i>"]
    S3b --> S3a
    S3a --> S4["4. Изменение с ИИ<br/><i>speckit-implement + стек-скиллы</i>"]
    S4 --> S5["5. Самопроверка<br/><i>speckit-analyze</i><br/><i>ai/self-checks.md</i>"]
    S5 --> S6["6. Push в origin/main после гейтов PASS<br/><i>согласование не нужно (решение 11.12)</i>"]
    S6 --> S7["7. Тестовый стенд<br/><i>автодеплой из MR-пайплайна</i>"]
    S7 --> S8{"Готовы к проду?"}
    S8 -->|Низкий риск| Prod["8. Прод-прогон: job из origin main<br/>запуск — владелец"]
    S8 -->|Средний или высокий| RR["Release readiness<br/><i>templates/release-readiness.md</i>"]
    RR --> Prod
    Prod --> S9["9. Проверка после релиза"]
```

Полная таблица «когда вызывать какой скилл» — в [process/skills-map.md](process/skills-map.md).

## Быстрый выбор по риску

| Риск | Артефакты | Контроль | Кто выпускает |
|---|---|---|---|
| Низкий | task-spec + самопроверка | автоматические проверки CI | один человек |
| Средний | + план + чек-лист + готовность | ручная проверка перед продом | один человек |
| Высокий | + план отката + второй взгляд | поэтапная или ручная выкладка | двое |

## ПО по месту разворачивания

Где физически живёт каждая часть стека. Полное описание — в [process/environments.md](process/environments.md).

```mermaid
flowchart LR
    subgraph PC["Рабочая станция сотрудника"]
        IDE["IDE"]
        GitCli["Git"]
        DockerPC["Docker или корпоративная<br/>контейнерная среда"]
        AgentPC["Агент ИИ (goose / Hermes)<br/>ядровые + стек-скиллы"]
        SpecKit["spec-kit CLI"]
        subgraph DevStack["docker compose dev"]
            AppDev["app:dev"]
            DevDeps["БД и др. зависимости — опционально,<br/>по profile проекта"]
        end
    end

    subgraph S1["Сервер1 — GitLab + CI"]
        GitLab["GitLab (web, API, storage)"]
        Runners["CI runners"]
        Registry["Container Registry"]
        Vars["Masked / protected variables"]
    end

    subgraph Test["СерверТест"]
        DockerTest["Docker Engine"]
        AppTest["app:test"]
        TestDeps["БД и др. зависимости — опционально"]
    end

    subgraph Prod["ПродСреда"]
        AppProd["app:prod (Docker или K8s)"]
        DBProd["БД — индивидуально<br/>(managed PG / CH / другое)"]
        Secrets["Secret manager"]
        Monitor["Monitoring + Alerts"]
        Backups["Backups"]
    end

    PC -->|git push| S1
    S1 -->|автодеплой из MR-пайплайна| Test
    S1 -->|ручной job из origin main| Prod
```

## Кто что делает

```mermaid
flowchart LR
    H["Человек"] --> D["Ставит задачу, принимает<br/>решения, выпускает в прод"]
    L["ИИ-агент"] --> A["Готовит документы,<br/>код, проверки"]
    G["GitLab"] --> R["Хранит код, задачи, MR,<br/>запускает CI/CD"]
```

## Точки контроля

Контроль — это не бюрократия, а моменты, где ошибка ещё дешёвая:

1. Перед стартом — понятен ли `task-spec`.
2. Перед кодом — соответствует ли риск выбранному маршруту.
3. После кода — прошла ли самопроверка ИИ и `speckit-analyze`.
4. Перед прод-выкладкой — заполнена ли готовность к релизу.
5. После релиза — метрики, ошибки, ключевые сценарии.

Полные правила — в [process/quality-gates.md](process/quality-gates.md).
