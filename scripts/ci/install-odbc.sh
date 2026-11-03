#!/usr/bin/env bash
# Окно 125 (docs/task-spec-ci-odbc.md): в python:3.13-slim нет ни unixODBC, ни MS-драйвера —
# `import pyodbc` падает `ImportError: libodbc.so.2` (job 105699, пайплайн 13452). Ставит
# unixodbc + msodbcsql18 из репозитория Microsoft (debian). Идемпотентен: повторный запуск
# безопасен (apt переустановку не делает, ключ и лист перезаписываются тем же содержимым).
# Вызывается из before_script job'ов test/run_batch/watchdog (.gitlab-ci.yml).
set -euo pipefail

# Версию debian берём из самого образа (/etc/os-release), а не хардкодим «12»: тег
# python:3.13-slim перебазируется на новую debian без смены тега job'ов. Кодовое имя → номер
# в путях packages.microsoft.com/config/debian/<N>/; незнакомое имя — стоп, не угадываем
# (мандат 125: недоступное/неизвестное — эскалация владельцу, не самовольная замена).
codename="$(. /etc/os-release && printf '%s' "$VERSION_CODENAME")"
case "$codename" in
  bullseye) ver=11 ;;
  bookworm) ver=12 ;;
  trixie)   ver=13 ;;
  *)
    echo "install-odbc: неизвестная VERSION_CODENAME='$codename' — нет известного пути" \
         "config/debian/<N> в packages.microsoft.com (окно 125)." >&2
    exit 1
    ;;
esac

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends curl ca-certificates gnupg unixodbc

# Ключ Microsoft (dearmor) кладём в оба стандартных места: официальный prod.list ссылается
# signed-by=/usr/share/keyrings/microsoft-prod.gpg (проверено 03.11), но Microsoft менял
# расположение в листах — ключ в /etc/apt/keyrings/microsoft.gpg покрывает оба варианта.
install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
  | gpg --dearmor --yes -o /usr/share/keyrings/microsoft-prod.gpg
chmod 0644 /usr/share/keyrings/microsoft-prod.gpg
cp /usr/share/keyrings/microsoft-prod.gpg /etc/apt/keyrings/microsoft.gpg

# Лист качаем официальный (config/debian/<N>/prod.list): адрес репозитория и signed-by внутри
# него авторитетны — мы не дублируем их вручную.
curl -fsSL "https://packages.microsoft.com/config/debian/${ver}/prod.list" \
  -o /etc/apt/sources.list.d/microsoft-prod.list

apt-get update
ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18
