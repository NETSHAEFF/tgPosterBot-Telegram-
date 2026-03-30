"""
Планировщик публикации постов.

• Вычисляет следующий свободный слот.
• Каждую минуту проверяет очередь и публикует посты, чей час пробил.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler

import database as db
from config import CHANNEL_ID, POST_SLOTS, TIMEZONE

logger = logging.getLogger(__name__)

_tz = ZoneInfo(TIMEZONE)


# ──────────── Вычисление следующего слота ────────────


async def next_slot() -> datetime:
    """
    Определяет ближайший свободный слот для нового поста.
    """
    now = datetime.now(tz=_tz).replace(second=0, microsecond=0)
    last = await db.last_scheduled_time()

    if last is None:
        reference = now
    else:
        last = last.replace(tzinfo=_tz)
        reference = max(now, last)

    day = reference.date()
    for hour, minute in POST_SLOTS:
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=_tz)
        if candidate > reference:
            return candidate

    tomorrow = day + timedelta(days=1)
    h, m = POST_SLOTS[0]
    return datetime(tomorrow.year, tomorrow.month, tomorrow.day, h, m, tzinfo=_tz)


# ──────────── Получение кнопки ────────────


async def _get_button_data() -> tuple[str, str] | None:
    """Получить (текст, url) кнопки из настроек."""
    btn_raw = await db.get_setting("button")
    if not btn_raw:
        return None
    parts = btn_raw.split("|", maxsplit=1)
    if len(parts) != 2:
        return None
    return parts[0].strip(), parts[1].strip()


async def publish_post(bot: Bot, post) -> bool:
    """Отправить один пост в канал. Возвращает True при успехе."""
    caption = post["caption"] or ""
    media_type = post["media_type"]
    btn = await _get_button_data()

    # Inline-кнопка (для одиночных медиа)
    reply_markup = None
    if btn:
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=btn[0], url=btn[1])]
            ]
        )

    # Для альбомов: встраиваем кнопку как ссылку в caption
    album_caption = caption
    if media_type == "media_group" and btn:
        link_line = f'\n\n<a href="{btn[1]}">{btn[0]}</a>'
        album_caption = caption + link_line

    try:
        if media_type == "media_group":
            await _send_media_group(bot, post["file_id"], album_caption)
        elif media_type == "photo":
            await bot.send_photo(
                chat_id=CHANNEL_ID, photo=post["file_id"],
                caption=caption, parse_mode="HTML", reply_markup=reply_markup,
            )
        elif media_type == "video":
            await bot.send_video(
                chat_id=CHANNEL_ID, video=post["file_id"],
                caption=caption, parse_mode="HTML", reply_markup=reply_markup,
            )
        elif media_type == "animation":
            await bot.send_animation(
                chat_id=CHANNEL_ID, animation=post["file_id"],
                caption=caption, parse_mode="HTML", reply_markup=reply_markup,
            )
        else:
            logger.warning("Неизвестный media_type=%s для поста id=%s", media_type, post["id"])
            return False

        await db.mark_sent(post["id"])
        logger.info("✅ Пост id=%s опубликован в канал", post["id"])
        return True

    except Exception:
        logger.exception("❌ Ошибка публикации поста id=%s", post["id"])
        return False


async def _send_media_group(
    bot: Bot,
    file_id_json: str,
    caption: str,
) -> None:
    """Отправить медиагруппу (альбом) в канал."""
    items = json.loads(file_id_json)
    media = []

    for i, item in enumerate(items):
        cls = InputMediaPhoto if item["type"] == "photo" else InputMediaVideo
        if i == 0 and caption:
            media.append(cls(media=item["file_id"], caption=caption, parse_mode="HTML"))
        else:
            media.append(cls(media=item["file_id"]))

    await bot.send_media_group(chat_id=CHANNEL_ID, media=media)


# ──────────── Тик планировщика ────────────


async def tick(bot: Bot) -> None:
    """Вызывается каждую минуту планировщиком."""
    now = datetime.now(tz=_tz)
    posts = await db.get_due_posts(now)
    for post in posts:
        await publish_post(bot, post)


# ──────────── Запуск APScheduler ────────────


def start_scheduler(bot: Bot) -> AsyncIOScheduler:
    """Создать и запустить планировщик."""
    scheduler = AsyncIOScheduler(timezone=TIMEZONE)
    scheduler.add_job(tick, "interval", seconds=60, args=[bot], id="publisher_tick")
    scheduler.start()
    logger.info("🕐 Планировщик запущен (интервал: 60 сек)")
    return scheduler
