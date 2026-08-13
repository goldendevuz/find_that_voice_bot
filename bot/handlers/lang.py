from aiogram import Router, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.fsm.context import FSMContext
from django.utils import translation
from django.utils.translation import gettext

from bot.middlewares.db_user import invalidate_user
from bot.utils.db import run_db
from voices.models import BotUser

router = Router()

SUPPORTED_LANGUAGES = {"en", "ru", "uz"}


# /lang command: show current language and offer inline buttons
@router.message(Command(commands=["lang"]))
async def lang_command(message: types.Message, state: FSMContext, db_user: BotUser):
    await state.clear()
    text = gettext("Current language:") + f" {db_user.language}"
    # Inline buttons for language selection
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=gettext("🇺🇸 English"), callback_data="set_lang:en")],
        [InlineKeyboardButton(text=gettext("🇷🇺 Русский"), callback_data="set_lang:ru")],
        [InlineKeyboardButton(text=gettext("🇺🇿 O'zbek"), callback_data="set_lang:uz")],
    ])
    await message.answer(text, reply_markup=keyboard)


# Callback handler to change language
@router.callback_query(lambda c: c.data.startswith("set_lang:"))
async def set_language(callback: types.CallbackQuery, db_user: BotUser):
    _, lang_code = callback.data.split(":", 1)
    if lang_code not in SUPPORTED_LANGUAGES:
        await callback.answer()
        return

    await run_db(
        lambda: BotUser.objects.filter(telegram_id=db_user.telegram_id).update(
            language=lang_code
        )
    )
    # The middleware serves this row from cache, so retire it after the write.
    await invalidate_user(db_user.telegram_id)

    # Activate language for response
    translation.activate(lang_code)
    # Localized confirmation message
    msg = gettext("Language changed to") + f" {lang_code}"
    await callback.message.edit_text(msg)
    await callback.answer()
