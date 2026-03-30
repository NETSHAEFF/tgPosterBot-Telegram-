"""
Конфигурация бота.
Загружает настройки из .env файла.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Загрузка .env из корня проекта
_env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(_env_path)


def _require_env(key: str) -> str:
    """Получить обязательную переменную окружения или поднять ошибку."""
    value = os.getenv(key)
    if not value:
        raise RuntimeError(
            f"Переменная окружения '{key}' не задана. "
            f"Укажите её в файле .env"
        )
    return value


BOT_TOKEN: str = _require_env("BOT_TOKEN")
ADMIN_ID: int = int(_require_env("ADMIN_ID"))
_channel_raw = _require_env("CHANNEL_ID")
CHANNEL_ID: int | str = int(_channel_raw) if _channel_raw.lstrip("-").isdigit() else _channel_raw
TIMEZONE: str = os.getenv("TIMEZONE", "Europe/Moscow")

# Фиксированные слоты публикации (часы : минуты)
POST_SLOTS: list[tuple[int, int]] = [
    (10, 0),
    (13, 0),
    (16, 0),
    (19, 0),
    (22, 0),
]

# Путь к БД
DB_PATH: str = str(Path(__file__).resolve().parent / "bot_data.db")
