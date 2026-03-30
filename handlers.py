"""
Обработчики команд и сообщений бота.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from html import escape as html_escape
from typing import List
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router, types
from aiogram.filters import BaseFilter, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

import database as db
from config import ADMIN_ID, TIMEZONE
from middleware import AlbumMiddleware
from scheduler_service import next_slot, publish_post

logger = logging.getLogger(__name__)
router = Router()
router.message.middleware(AlbumMiddleware())
_tz = ZoneInfo(TIMEZONE)


# ──────────── FSM-стейты ────────────


class SetCaption(StatesGroup):
    waiting = State()


class SetButton(StatesGroup):
    waiting = State()


# ──────────── Фильтр: только админ ────────────


class IsAdmin(BaseFilter):
    async def __call__(self, message: types.Message) -> bool:
        return message.from_user is not None and message.from_user.id == ADMIN_ID


# ──────────── /start ────────────


@router.message(Command("start"), IsAdmin())
async def cmd_start(message: types.Message) -> None:
    await message.answer(
        "👋 <b>Привет! Я бот‑автопостер.</b>\n\n"
        "📌 <b>Команды:</b>\n"
        "/set_caption — задать шаблон подписи\n"
        "/set_button — задать кнопку под постом\n"
        "/queue — очередь публикаций\n"
        "/stats — статистика\n"
        "/post_now — опубликовать сейчас\n\n"
        "📷 Отправь фото, видео, GIF или <b>альбом</b> — поставлю в очередь!",
        parse_mode="HTML",
    )


# ──────────── /set_caption ────────────


@router.message(Command("set_caption"), IsAdmin())
async def cmd_set_caption(message: types.Message, state: FSMContext) -> None:
    await state.set_state(SetCaption.waiting)
    await message.answer(
        "✏️ Отправьте шаблон подписи.\n"
        "Используйте <b>форматирование Telegram</b> "
        "(жирный, курсив, ссылки через меню).\n\n"
        "Отмена: /cancel",
        parse_mode="HTML",
    )


@router.message(SetCaption.waiting, F.text, IsAdmin())
async def process_set_caption(message: types.Message, state: FSMContext) -> None:
    caption_text = message.html_text or ""
    await db.set_setting("caption", caption_text)
    await state.clear()
    await message.answer(
        f"✅ Шаблон сохранён:\n\n{caption_text}",
        parse_mode="HTML",
    )


# ──────────── /set_button ────────────


@router.message(Command("set_button"), IsAdmin())
async def cmd_set_button(message: types.Message, state: FSMContext) -> None:
    await state.set_state(SetButton.waiting)
    await message.answer(
        "🔘 Отправьте текст кнопки и ссылку через пробел.\n"
        "Формат: <code>Текст кнопки https://example.com</code>\n\n"
        "Чтобы <b>удалить</b> кнопку, отправьте <code>-</code>\n"
        "Отмена: /cancel",
        parse_mode="HTML",
    )


@router.message(SetButton.waiting, F.text, IsAdmin())
async def process_set_button(message: types.Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()

    if raw == "-":
        await db.set_setting("button", "")
        await state.clear()
        await message.answer("🗑 Кнопка удалена.")
        return

    parts = raw.rsplit(maxsplit=1)
    if len(parts) < 2 or not parts[1].startswith("http"):
        await message.answer(
            "⚠️ Неверный формат. Пример:\n"
            "<code>Подписаться https://t.me/my_channel</code>",
            parse_mode="HTML",
        )
        return

    btn_text, btn_url = parts
    await db.set_setting("button", f"{btn_text}|{btn_url}")
    await state.clear()
    await message.answer(
        f"✅ Кнопка сохранена:\n"
        f"<b>{html_escape(btn_text)}</b> → <a href=\"{html_escape(btn_url)}\">{html_escape(btn_url)}</a>",
        parse_mode="HTML",
    )


# ──────────── /cancel ────────────


@router.message(Command("cancel"), IsAdmin())
async def cmd_cancel(message: types.Message, state: FSMContext) -> None:
    current = await state.get_state()
    if current is None:
        await message.answer("Нечего отменять.")
    else:
        await state.clear()
        await message.answer("❌ Действие отменено.")


# ──────────── /post_now ────────────


@router.message(Command("post_now"), IsAdmin())
async def cmd_post_now(message: types.Message, bot: Bot) -> None:
    """Немедленная публикация поста. /post_now или /post_now <id>"""
    args = (message.text or "").split(maxsplit=1)

    if len(args) > 1 and args[1].strip().isdigit():
        post_id = int(args[1].strip())
        post = await db.get_post_by_id(post_id)
        if not post:
            await message.answer(f"⚠️ Пост #{post_id} не найден или уже опубликован.")
            return
    else:
        posts = await db.get_queue(limit=1)
        if not posts:
            await message.answer("📭 Очередь пуста — нечего публиковать.")
            return
        post = posts[0]

    success = await publish_post(bot, post)
    if success:
        await message.answer(
            f"✅ Пост <b>#{post['id']}</b> опубликован в канал!",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            f"❌ Ошибка при публикации поста #{post['id']}. Проверьте логи.",
            parse_mode="HTML",
        )


# ──────────── /queue ────────────


@router.message(Command("queue"), IsAdmin())
async def cmd_queue(message: types.Message) -> None:
    posts = await db.get_queue(limit=10)
    if not posts:
        await message.answer("📭 Очередь пуста.")
        return

    for post in posts:
        sched = datetime.strptime(post["scheduled_at"], "%Y-%m-%d %H:%M:%S")
        sched = sched.replace(tzinfo=_tz)

        kb = types.InlineKeyboardMarkup(
            inline_keyboard=[
                [types.InlineKeyboardButton(text="🗑 Удалить", callback_data=f"del:{post['id']}")]
            ]
        )

        if post["media_type"] == "media_group":
            items = json.loads(post["file_id"])
            text = (
                f"🖼 <b>АЛЬБОМ ({len(items)} файлов)</b>\n"
                f"🕐 {sched.strftime('%d.%m.%Y %H:%M')}\n"
                f"🆔 <code>{post['id']}</code>"
            )
            await message.answer(text, parse_mode="HTML", reply_markup=kb)
        else:
            icon = {"photo": "🖼", "video": "🎬", "animation": "🎞"}.get(post["media_type"], "📎")
            text = (
                f"{icon} <b>{post['media_type'].upper()}</b>\n"
                f"🕐 {sched.strftime('%d.%m.%Y %H:%M')}\n"
                f"🆔 <code>{post['id']}</code>"
            )
            try:
                if post["media_type"] == "photo":
                    await message.answer_photo(photo=post["file_id"], caption=text, parse_mode="HTML", reply_markup=kb)
                elif post["media_type"] == "video":
                    await message.answer_video(video=post["file_id"], caption=text, parse_mode="HTML", reply_markup=kb)
                elif post["media_type"] == "animation":
                    await message.answer_animation(animation=post["file_id"], caption=text, parse_mode="HTML", reply_markup=kb)
            except Exception:
                await message.answer(text, parse_mode="HTML", reply_markup=kb)


# ──────────── Callback: удаление поста ────────────


@router.callback_query(F.data.startswith("del:"))
async def cb_delete_post(callback: types.CallbackQuery) -> None:
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔ Нет доступа", show_alert=True)
        return

    post_id = int(callback.data.split(":")[1])  # type: ignore[union-attr]
    deleted = await db.delete_post(post_id)
    if deleted:
        await callback.answer("✅ Пост удалён")
        try:
            await callback.message.delete()  # type: ignore[union-attr]
        except Exception:
            pass
    else:
        await callback.answer("⚠️ Пост не найден или уже опубликован", show_alert=True)


# ──────────── /stats ────────────


@router.message(Command("stats"), IsAdmin())
async def cmd_stats(message: types.Message) -> None:
    count = await db.pending_count()
    caption_tmpl = await db.get_setting("caption")
    button_raw = await db.get_setting("button")

    caption_info = (
        f"<code>{html_escape(caption_tmpl)}</code>" if caption_tmpl else "<i>не задан</i>"
    )
    button_info = (
        f"<code>{html_escape(button_raw)}</code>" if button_raw else "<i>не задана</i>"
    )

    nxt = await next_slot()
    next_info = nxt.strftime("%d.%m.%Y %H:%M")

    await message.answer(
        f"📊 <b>Статистика</b>\n\n"
        f"📬 Постов в очереди: <b>{count}</b>\n"
        f"🕐 Следующий слот: <b>{next_info}</b>\n\n"
        f"📝 Шаблон подписи: {caption_info}\n"
        f"🔘 Кнопка: {button_info}",
        parse_mode="HTML",
    )


# ──────────── Приём альбомов (медиагрупп) ────────────


@router.message(F.media_group_id, StateFilter(None), IsAdmin())
async def handle_album(message: types.Message, album: List[types.Message]) -> None:
    """Обработка сгруппированных фото/видео."""
    items = []
    for msg in album:
        if msg.photo:
            items.append({"file_id": msg.photo[-1].file_id, "type": "photo"})
        elif msg.video:
            items.append({"file_id": msg.video.file_id, "type": "video"})

    if not items:
        await message.answer("⚠️ Не удалось обработать медиагруппу.")
        return

    caption = await db.get_setting("caption") or ""
    slot = await next_slot()

    post_id = await db.add_post(
        file_id=json.dumps(items, ensure_ascii=False),
        media_type="media_group",
        caption=caption,
        scheduled_at=slot.replace(tzinfo=None),
    )

    slot_str = slot.strftime("%d.%m.%Y в %H:%M")
    await message.answer(
        f"✅ <b>Альбом ({len(items)} файлов) — пост #{post_id}</b>\n"
        f"📅 Публикация: <b>{slot_str}</b>",
        parse_mode="HTML",
    )


# ──────────── Приём одиночных медиа ────────────


@router.message(F.photo, ~F.media_group_id, StateFilter(None), IsAdmin())
async def handle_photo(message: types.Message) -> None:
    file_id = message.photo[-1].file_id  # type: ignore[index]
    await _enqueue(message, file_id, "photo")


@router.message(F.video, ~F.media_group_id, StateFilter(None), IsAdmin())
async def handle_video(message: types.Message) -> None:
    file_id = message.video.file_id  # type: ignore[union-attr]
    await _enqueue(message, file_id, "video")


@router.message(F.animation, ~F.media_group_id, StateFilter(None), IsAdmin())
async def handle_animation(message: types.Message) -> None:
    file_id = message.animation.file_id  # type: ignore[union-attr]
    await _enqueue(message, file_id, "animation")


async def _enqueue(message: types.Message, file_id: str, media_type: str) -> None:
    """Общая логика постановки одиночного медиа в очередь."""
    caption = await db.get_setting("caption") or ""
    slot = await next_slot()

    post_id = await db.add_post(
        file_id=file_id,
        media_type=media_type,
        caption=caption,
        scheduled_at=slot.replace(tzinfo=None),
    )

    slot_str = slot.strftime("%d.%m.%Y в %H:%M")
    await message.answer(
        f"✅ <b>Пост #{post_id}</b> поставлен в очередь.\n"
        f"📅 Публикация: <b>{slot_str}</b>",
        parse_mode="HTML",
    )
