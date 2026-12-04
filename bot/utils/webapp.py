import os

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from django.utils.translation import gettext

# Telegram only opens Mini Apps over HTTPS; unset means the feature is hidden.
WEBAPP_URL = os.getenv("WEBAPP_URL", "")


def library_keyboard() -> InlineKeyboardMarkup | None:
    if not WEBAPP_URL.startswith("https://"):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=gettext("📚 Open my library"), web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
