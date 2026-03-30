"""
Middleware для сбора медиагрупп (альбомов) в один список.
"""

import asyncio
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message


class AlbumMiddleware(BaseMiddleware):
    """
    Собирает все сообщения одной медиагруппы.
    Первый message ждёт DELAY секунд, пока придут остальные,
    затем вызывает handler с data["album"] = [Message, ...].
    Остальные сообщения группы «проглатываются».
    """

    DELAY = 0.6  # секунд

    def __init__(self) -> None:
        super().__init__()
        self._albums: Dict[str, list[Message]] = {}

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if not event.media_group_id:
            return await handler(event, data)

        mg_id = event.media_group_id
        is_first = mg_id not in self._albums

        if is_first:
            self._albums[mg_id] = []
        self._albums[mg_id].append(event)

        if not is_first:
            return  # не вызываем handler — первый message обработает всю группу

        await asyncio.sleep(self.DELAY)

        album = self._albums.pop(mg_id, None)
        if album is None:
            return

        album.sort(key=lambda m: m.message_id)
        data["album"] = album
        return await handler(event, data)
