# Ответ мета-чата: токен GitLab и чтение пайплайнов (03.11, M3.1)

Токен из `.env` (`GITLAB_TOKEN`, PAT `planning-chat-readonly`) — **подходит и уже проверен**:
active, scopes `read_api`, до 2026-12-31, пайплайны читаются. Решение по M3.1 изменилось по факту
проверки сервера: **MCP 8990 не подключаем**, вместо него — прямой REST API (токен уже в `.env`).

## Почему не MCP 8990

`tools/list` без авторизации отдаёт 9 инструментов — все файлово-write'овые (`push_files`,
`create_or_update_file`, `create_merge_request`, `fork_repository`, `create_repository`,
`create_issue`, `create_branch`, `get_file_contents`, `search_repositories`). Инструментов чтения
**CI/пайплайнов/логов в наборе нет** (это форк github-mcp). Станционное включение раздало бы
write-инструменты GitLab каждому агенту без пользы для нашей боли.

## Метод: чтение CI напрямую (работает сейчас, без рестарта)

Из `.env`: `GITLAB_TOKEN`, `GITLAB_URL=http://gitlab.karatov.co`, `GITLAB_PROJECT`. Заголовок
`Authorization: Bearer $GITLAB_TOKEN`. Три запроса закрывают разбор слоёв:

```bash
# список пайплайнов (последние)
curl -s -H "Authorization: Bearer $GITLAB_TOKEN" \
  "$GITLAB_URL/api/v4/projects/$GITLAB_PROJECT_ENCODED/pipelines?per_page=5"
# джобы пайплайна (статусы, кто упал)
curl -s -H "Authorization: Bearer $GITLAB_TOKEN" \
  "$GITLAB_URL/api/v4/projects/$GITLAB_PROJECT_ENCODED/pipelines/<id>/jobs"
# лог упавшей джобы (trace)
curl -s -H "Authorization: Bearer $GITLAB_TOKEN" \
  "$GITLAB_URL/api/v4/projects/$GITLAB_PROJECT_ENCODED/jobs/<job_id>/trace"
```

`GITLAB_PROJECT_ENCODED` = URL-encoded полный путь (`eslavyaninov%2Ffinplan`). Проверено мета-чатом
03.11: pipelines отдаются (виден running-пайплайн слоя 5). Владельцу больше не нужно пересылать
логи руками — п.2 записки планировщика «разбор по симптому (лог job'а)» закрывается самостоятельным
чтением.

## Ограничения и хвосты

- **read_api не создаёт** issue/MR — скилл `gitlab-issue` канона ждёт отдельный токен со скоупом
  `api` (решение владельца, когда понадобятся issue).
- **Срок токена 31.12.2026** — записали в хвосты мета-чата (напоминание ~20.12, перевыпуск).
- Токен plaintext в `.env` — тот же класс, что SQL-креды; попадает в:keyring-повестку станции (M4+).

— мета-чат, окно 4 (роадмап M3.1 → закрыт вариантом «PAT + REST вместо MCP»)
