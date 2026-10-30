# Политика GitLab-токена для ИИ-агента

> **КОПИЯ СТАНДАРТА.** Канон — `standarts/docs/process/gitlab-token-policy.md`; при расхождении
> главнее канон. Обновляет мета-чат при раскатке, руками этот файл не правим.

Документ фиксирует, как ИИ-агент получает и использует GitLab personal access token (PAT) или сервисный токен — для скиллов вроде `gitlab-issue`, для GitLab MCP, для CI-job, который читает/пишет в GitLab API.

## Главные принципы

1. **Токен никогда не вставляется в prompt и не передаётся ИИ открытым текстом.** Агент читает токен сам из защищённого источника по имени переменной.
2. **Токен никогда не коммитится в репозиторий** — ни в `.env`, ни в шаблоны, ни в код.
3. **Минимальные права.** Под каждый класс задач — отдельный токен.
4. **Ротация — раз в 90 дней.** Просроченный токен агент не должен пытаться обходить — эскалирует пользователю.

## Какие нужны токены

| Назначение | Скоупы | Кому выдаётся | Где хранится |
|---|---|---|---|
| Discovery (агент ищет в GitLab) | `read_api`, `read_repository` | Сервисному аккаунту GitLab MCP | На сервере MCP, в Docker secret |
| Создание issues / MR из локальной машины разработчика | `api` (только нужные группы) | Personal access token конкретного разработчика | OS-keychain → env-переменная (см. ниже) |
| CI-job, создающий issues / комментарии | `api` под отдельный сервисный аккаунт | Сервисному аккаунту проекта/группы | GitLab CI variable (masked + protected) |

## Где хранить локально

**Оптимальный вариант — OS-keychain плюс short-lived env-переменная для текущей сессии.**

### Linux (libsecret) и macOS (Keychain)

```bash
# Записать (один раз)
secret-tool store --label='gitlab-pat' service gitlab account ai-agent
# или на macOS:
security add-generic-password -s gitlab-pat -a ai-agent -w '<token>'

# Прочитать в текущую сессию
export GITLAB_TOKEN="$(secret-tool lookup service gitlab account ai-agent)"
# или на macOS:
export GITLAB_TOKEN="$(security find-generic-password -s gitlab-pat -a ai-agent -w)"
```

### Windows (Credential Manager)

```powershell
# Записать (один раз)
cmdkey /generic:gitlab-pat /user:ai-agent /pass:<token>

# Прочитать через PowerShell
$cred = Get-StoredCredential -Target gitlab-pat   # модуль CredentialManager
$env:GITLAB_TOKEN = $cred.GetNetworkCredential().Password
```

### Минимально допустимый fallback: локальный файл

Если keychain недоступен (CI-runner без UI, минималистичный контейнер, временная отладка), допустимо хранить токен в файле **вне репозитория** с правами `600`:

```bash
mkdir -p ~/.config/gitlab && chmod 700 ~/.config/gitlab
printf '%s' '<token>' > ~/.config/gitlab/token
chmod 600 ~/.config/gitlab/token

export GITLAB_TOKEN="$(cat ~/.config/gitlab/token)"
```

`.gitignore` репозитория **MUST** содержать `.env` и любые файлы с расширением `.token`/`.pat`.

## Что разрешено агенту

- Читать значение из переменной окружения `GITLAB_TOKEN` или другой явно согласованной переменной (`GITLAB_PAT`, `CI_JOB_TOKEN`).
- Передавать токен в HTTP-заголовке `PRIVATE-TOKEN` или `Authorization: Bearer …` при запросах к GitLab API.
- Использовать `CI_JOB_TOKEN` внутри CI-pipeline для запросов к API текущего проекта.

## Что запрещено агенту

- Просить токен у пользователя в чате открытым текстом (правильно — попросить установить переменную окружения).
- Печатать токен в логи, в ответы, в файлы артефактов.
- Записывать токен в репозиторий (включая `.env`, `secrets.yml`, конфиги CLI инструментов).
- Использовать токен с правами шире необходимых (`maintainer`/`owner` для discovery — нет).

## Проверка перед использованием

Перед первым запросом агент проверяет:

1. Переменная `GITLAB_TOKEN` (или согласованная) задана.
2. Токен не пустой.
3. Простой проверочный запрос: `GET /api/v4/user` → 200. Если 401/403 — токен недействителен или не имеет нужных прав; эскалировать пользователю.

## Если токен нужен, но не задан

Агент **не выдумывает** токен и **не запрашивает** его в открытой форме. Правильное поведение:

1. Сообщить, что для шага N нужен токен и его нужно положить в env-переменную (с конкретными командами для ОС пользователя).
2. Остановить выполнение шага, для которого нужен токен.
3. Подготовить всё, что можно сделать без токена (черновик issue, текст MR, план тасок), и отдать пользователю.
4. Продолжить, когда переменная появится.

## Связь с другими документами

- Общая политика секретов — [security-baseline.md](security-baseline.md).
- Что ИИ может/не может — [ai/constraints.md](../../ai/constraints.md), [ai/gitlab-work-items.md](../../ai/gitlab-work-items.md).
- Конфигурация MCP — [mcp-installation.md](mcp-installation.md).
