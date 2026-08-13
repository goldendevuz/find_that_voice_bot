from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from django.utils.translation import activate

from bot.utils.cache import cache_delete, cache_get, cache_set
from bot.utils.db import run_db
from voices.models import BotUser

# Every update ran a get_or_create before this cache existed, including each
# keystroke of an inline query. The row almost never changes, so keep it warm.
USER_TTL = 300


def _user_key(telegram_id: int) -> str:
    return f"botuser:{telegram_id}"


def _load_or_create(telegram_id: int, username, first_name) -> BotUser:
    user, created = BotUser.objects.get_or_create(
        telegram_id=telegram_id,
        defaults={"username": username, "first_name": first_name or ""},
    )
    if not created:
        changed = []
        if user.username != username:
            user.username = username
            changed.append("username")
        if user.first_name != first_name:
            user.first_name = first_name
            changed.append("first_name")
        if changed:
            user.save(update_fields=changed)
    return user


async def invalidate_user(telegram_id: int) -> None:
    """Drop the cached row after a write the middleware cannot see."""
    await cache_delete(_user_key(telegram_id))


class DbUserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:

        user = data.get("event_from_user")
        if not user:
            return await handler(event, data)

        key = _user_key(user.id)
        db_user = await cache_get(key)

        # Only touch the database on a miss, or when Telegram reports a profile
        # change we still owe the database.
        if (
            db_user is None
            or db_user.username != user.username
            or db_user.first_name != user.first_name
        ):
            db_user = await run_db(
                _load_or_create, user.id, user.username, user.first_name
            )
            await cache_set(key, db_user, USER_TTL)

        # Activate user language for subsequent translations
        activate(db_user.language)

        data["db_user"] = db_user

        return await handler(event, data)
