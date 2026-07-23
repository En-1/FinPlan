"""Логирование прогона: batch/ETL-наблюдаемость без HTTP-эндпоинтов (принцип VI конституции).

Логи идут в stdout (структурированный текстовый формат) — раннер CI сохраняет их как часть job-лога;
отдельный HTTP health-эндпоинт не нужен (docs/deployment-profile.md, раздел «Наблюдаемость»).
"""

from __future__ import annotations

import logging
import sys


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger("finplan")
    if logger.handlers:
        return logger  # уже настроен (повторный вызов в рамках одного прогона)

    logger.setLevel(level)
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    return logger
