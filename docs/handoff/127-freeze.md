# Заморозка окна `127` — test.sh: набор CI = канон набора кода

Мандат: `docs/task-spec-ci-test-suite.md` (мини-задача Э1-А слой 6, маршрут task-spec). Гейт: `127-review`.

```text
БАЗА: 45c8712 (HEAD на старте; ожидаемый предок 3a66abb — предок подтверждён:
      45c8712 сам лежит на 3a66abb, это мандат-коммит 127 + маркер)
ФАЗА: реализация, завершена
SHA: 661b39a8c95edec8364104d8e9bc650ab076eeb3 (диапазон инкремента 45c8712..661b39a;
      заморозка — следующим коммитом)
ТЕСТЫ: набор станции не гонялся и не менялся (мандат: правка CI-обвязки, `.venv`-прогоны
       предмета не дают). Синтаксис: `bash -n scripts/ci/test.sh` → exit 0 (bash Git for
       Windows — системный bash станции нерабочий, WSL без дистрибутивов, как и в 125/126).
       Кодировка: файл без BOM (23 21 2F = `#!/`), UTF-8.
       Канон сверен цитатой с docs/process/testing-baseline.md (окно 119):
         pytest -m "not data_dependent" -n auto --durations=20   # набор КОДА, канон (xdist)
       форма взята по канону: `-v` в каноне НЕТ — убран; каталоги unit+contract+integration
       сохранены (мандат). xdist в зависимостях есть: requirements-dev.txt pytest-xdist==3.8.0.
       Post-push контроль: job `test` в CI зелёный; ожидание по составу — канонический набор
       (911 станции + WSL-тест, зелёный на Linux): 912 passed / 0 failed / 0 skipped,
       49 deselected; расхождение — разобрать, не глушить (мандат). Если xdist в CI возьмёт
       иное число воркеров — passed обязан совпасть, различие только во времени (мандат).
СОСТАВ КОММИТА: scripts/ci/test.sh — только
СДЕЛАНО:
  1. test.sh, команда: `pytest tests/unit tests/contract tests/integration -m "not
     data_dependent" -n auto --durations=20` вместо прежней greenfield-заглушки `… -v`
     (гонка всего подряд без марок, 54 мин; причина красного пайплайна 13465: 2 failed
     test_reserve_acceptance + 16 errors test_capture_live — все data_dependent).
  2. Комментарии скрипта переписаны: CI гонит набор КОДА (канон окна 119, ссылка на
     testing-baseline); набор ДАННЫХ (`pytest -m data_dependent`) в CI не идёт — станция
     по надобности, MR не гейтит; ссылка на окно 127 и мандат.
НЕ СДЕЛАНО (вне рамок окна):
  - Прогон job `test` — post-push контроль (мандат).
ОТКРЫТО: нет
ДАЛЬШЕ: гейт 127-review на SHA 661b39a (предмет — инкремент 45c8712..661b39a); push по
        слову владельца; post-push — `test` зелёный, сверка 912/0/0 + 49 deselected.
ГРАБЛИ:
  - `bash -n` системным bash станции невыполним (WSL без дистрибутивов) — синтаксис
    проверяется git-bash: `& 'C:\Program Files\Git\bin\bash.exe' -n scripts/ci/test.sh`.
  - Бриф задачи содержал `-v` в конце команды, канон testing-baseline — без него; по правилу
    «канон главнее» убран (вот почему в итоговой команде нет -v).
```
