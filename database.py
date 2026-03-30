"""
Модуль для работы с базой данных (aiosqlite).
Таблицы:
  - posts: очередь публикаций
  - settings: шаблон подписи и кнопка
"""

from __future__ import annotations

import aiosqlite
from datetime import datetime
from typing import Optional

from config import DB_PATH

_db: Optional[aiosqlite.Connection] = None


async def init_db() -> None:
    """Инициализация подключения и создание таблиц."""
    global _db
    _db = await aiosqlite.connect(DB_PATH)
    _db.row_factory = aiosqlite.Row

    await _db.executescript(
        """
        CREATE TABLE IF NOT EXISTS posts (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id      TEXT    NOT NULL,
            media_type   TEXT    NOT NULL,
            caption      TEXT,
            scheduled_at TEXT    NOT NULL,
            status       TEXT    NOT NULL DEFAULT 'pending'
        );

        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    await _db.commit()

    # Миграция: если старая таблица имела CHECK constraint на media_type,
    # INSERT с media_type='media_group' упадёт — пересоздаём таблицу.
    try:
        await _db.execute(
            "INSERT INTO posts (file_id, media_type, caption, scheduled_at) "
            "VALUES ('__migration_test__', 'media_group', '', '2000-01-01 00:00:00')"
        )
        await _db.execute("DELETE FROM posts WHERE file_id = '__migration_test__'")
        await _db.commit()
    except Exception:
        await _db.executescript(
            """
            ALTER TABLE posts RENAME TO _posts_old;
            CREATE TABLE posts (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                file_id      TEXT    NOT NULL,
                media_type   TEXT    NOT NULL,
                caption      TEXT,
                scheduled_at TEXT    NOT NULL,
                status       TEXT    NOT NULL DEFAULT 'pending'
            );
            INSERT INTO posts SELECT * FROM _posts_old;
            DROP TABLE _posts_old;
            """
        )
        await _db.commit()


async def close_db() -> None:
    """Закрыть соединение."""
    global _db
    if _db:
        await _db.close()
        _db = None


# ──────────── Посты ────────────


async def add_post(
    file_id: str,
    media_type: str,
    caption: str,
    scheduled_at: datetime,
) -> int:
    """Добавить пост в очередь. Возвращает id записи."""
    assert _db is not None
    cursor = await _db.execute(
        """
        INSERT INTO posts (file_id, media_type, caption, scheduled_at, status)
        VALUES (?, ?, ?, ?, 'pending')
        """,
        (file_id, media_type, caption, scheduled_at.strftime("%Y-%m-%d %H:%M:%S")),
    )
    await _db.commit()
    return cursor.lastrowid  # type: ignore[return-value]


async def get_due_posts(now: datetime) -> list[aiosqlite.Row]:
    """Получить посты, время публикации которых уже наступило."""
    assert _db is not None
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    cursor = await _db.execute(
        """
        SELECT * FROM posts
        WHERE status = 'pending' AND scheduled_at <= ?
        ORDER BY scheduled_at ASC
        """,
        (now_str,),
    )
    return await cursor.fetchall()


async def mark_sent(post_id: int) -> None:
    """Пометить пост как отправленный."""
    assert _db is not None
    await _db.execute(
        "UPDATE posts SET status = 'sent' WHERE id = ?",
        (post_id,),
    )
    await _db.commit()


async def delete_post(post_id: int) -> bool:
    """Удалить пост из очереди. Возвращает True, если что-то удалено."""
    assert _db is not None
    cursor = await _db.execute(
        "DELETE FROM posts WHERE id = ? AND status = 'pending'",
        (post_id,),
    )
    await _db.commit()
    return cursor.rowcount > 0


async def get_queue(limit: int = 10) -> list[aiosqlite.Row]:
    """Получить ближайшие N ожидающих постов."""
    assert _db is not None
    cursor = await _db.execute(
        """
        SELECT * FROM posts
        WHERE status = 'pending'
        ORDER BY scheduled_at ASC
        LIMIT ?
        """,
        (limit,),
    )
    return await cursor.fetchall()


async def get_post_by_id(post_id: int) -> Optional[aiosqlite.Row]:
    """Получить один пост по id (только pending)."""
    assert _db is not None
    cursor = await _db.execute(
        "SELECT * FROM posts WHERE id = ? AND status = 'pending'",
        (post_id,),
    )
    return await cursor.fetchone()


async def pending_count() -> int:
    """Количество постов в очереди."""
    assert _db is not None
    cursor = await _db.execute(
        "SELECT COUNT(*) FROM posts WHERE status = 'pending'"
    )
    row = await cursor.fetchone()
    return row[0] if row else 0


async def last_scheduled_time() -> Optional[datetime]:
    """Время последнего запланированного поста (pending или sent)."""
    assert _db is not None
    cursor = await _db.execute(
        """
        SELECT scheduled_at FROM posts
        ORDER BY scheduled_at DESC
        LIMIT 1
        """
    )
    row = await cursor.fetchone()
    if row:
        return datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
    return None


# ──────────── Настройки ────────────


async def get_setting(key: str) -> Optional[str]:
    """Получить значение настройки."""
    assert _db is not None
    cursor = await _db.execute(
        "SELECT value FROM settings WHERE key = ?", (key,)
    )
    row = await cursor.fetchone()
    return row[0] if row else None


async def set_setting(key: str, value: str) -> None:
    """Установить / обновить настройку."""
    assert _db is not None
    await _db.execute(
        """
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )
    await _db.commit()
