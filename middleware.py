from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from analytics import classify_callback, classify_message, track_interaction


class AnalyticsMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        # Only count direct interactions, not group members or bot accounts.
        if isinstance(event, Message) and event.chat.type == "private":
            label, source = classify_message(event.text)
            if event.from_user and label:
                await track_interaction(event.from_user, label, source)
        elif isinstance(event, CallbackQuery) and event.message and event.message.chat.type == "private":
            await track_interaction(event.from_user, classify_callback(event.data))
        return await handler(event, data)
