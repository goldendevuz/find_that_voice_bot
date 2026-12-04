import uuid

from aiogram import Router, F, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from django.db import IntegrityError
from django.db.models import F as DjangoF
from django.utils.translation import gettext

from voices.models import Voice, BotUser
from bot.utils.cache import invalidate_inline_cache
from bot.utils.db import run_db

router = Router()


class EditVoiceStates(StatesGroup):
    waiting_for_new_description = State()
    waiting_for_new_audio = State()


def _voice_id(raw: str):
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError, AttributeError):
        return None


def _owned(voice_id, owner_id):
    """Scope a write to the caller's own rows.

    These buttons travel with the voice message into shared chats, so whoever
    presses them is not necessarily the owner.
    """
    return Voice.objects.filter(id=voice_id, owner_id=owner_id)


async def _say(callback: types.CallbackQuery, text: str, reply_markup=None) -> None:
    """Buttons on an inline-sent audio carry no message to edit, so DM the owner."""
    if callback.message is None:
        await callback.bot.send_message(callback.from_user.id, text, reply_markup=reply_markup)
    elif callback.message.text is None:
        await callback.message.answer(text, reply_markup=reply_markup)
    else:
        await callback.message.edit_text(text, reply_markup=reply_markup)


async def _apply(callback: types.CallbackQuery, owner_id: int, **updates) -> bool:
    voice_id = _voice_id(callback.data.split(':', 1)[1])
    if voice_id is None:
        await callback.answer()
        return False
    changed = await run_db(lambda: _owned(voice_id, owner_id).update(**updates))
    if not changed:
        await callback.answer(gettext('⚠️ This voice is not yours.'), show_alert=True)
        return False
    await invalidate_inline_cache(owner_id)
    return True


@router.callback_query(F.data.startswith('edit_desc:'))
async def edit_description_cb(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    voice_id = _voice_id(callback.data.split(':', 1)[1])
    if voice_id is None:
        await callback.answer()
        return
    owns = await run_db(lambda: _owned(voice_id, db_user.telegram_id).exists())
    if not owns:
        await callback.answer(gettext('⚠️ This voice is not yours.'), show_alert=True)
        return
    await state.update_data(voice_id=str(voice_id), user_id=db_user.telegram_id)
    await state.set_state(EditVoiceStates.waiting_for_new_description)
    await _say(callback, gettext('✏️ Send new description.'))
    await callback.answer()


@router.message(EditVoiceStates.waiting_for_new_description, F.text)
async def set_new_description(message: types.Message, state: FSMContext):
    data = await state.get_data()
    voice_id = _voice_id(data.get('voice_id'))
    user_id = data.get('user_id')
    new_desc = message.text
    if voice_id is None or user_id is None:
        await state.clear()
        return
    await run_db(lambda: _owned(voice_id, user_id).update(description=new_desc))
    await invalidate_inline_cache(user_id)
    await message.answer(gettext('✅ Description updated.'))
    await state.clear()


@router.callback_query(F.data.startswith('replace_audio:'))
async def replace_audio_cb(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    voice_id = _voice_id(callback.data.split(':', 1)[1])
    if voice_id is None:
        await callback.answer()
        return
    owns = await run_db(lambda: _owned(voice_id, db_user.telegram_id).exists())
    if not owns:
        await callback.answer(gettext('⚠️ This voice is not yours.'), show_alert=True)
        return
    await state.update_data(voice_id=str(voice_id), user_id=db_user.telegram_id)
    await state.set_state(EditVoiceStates.waiting_for_new_audio)
    await _say(callback, gettext('🔁 Send new voice file.'))
    await callback.answer()


@router.message(EditVoiceStates.waiting_for_new_audio, F.voice | F.audio)
async def set_new_audio(message: types.Message, state: FSMContext):
    data = await state.get_data()
    voice_id = _voice_id(data.get('voice_id'))
    user_id = data.get('user_id')
    if voice_id is None or user_id is None:
        await state.clear()
        return

    telegram_file = message.voice or message.audio
    file_id = telegram_file.file_id
    file_unique_id = telegram_file.file_unique_id

    existing = await run_db(
        lambda: _owned(voice_id, user_id).values_list('file_unique_id', flat=True).first()
    )
    if existing == file_unique_id:
        await message.answer(gettext('⚠️ This is the same voice. No changes made.'))
        await state.clear()
        return

    try:
        await run_db(lambda: _owned(voice_id, user_id).update(
            file_id=file_id, file_unique_id=file_unique_id, needs_file=False,
            media_type='voice' if message.voice else 'audio', duration=telegram_file.duration or 0,
        ))
    except IntegrityError:
        await message.answer(gettext('⚠️ You have already saved this voice message.'))
        await state.clear()
        return
    await invalidate_inline_cache(user_id)
    await message.answer(gettext('✅ Voice file replaced.'))
    await state.clear()


@router.message(EditVoiceStates.waiting_for_new_audio, ~(F.voice | F.audio))
async def invalid_replace_audio(message: types.Message):
    await message.answer(gettext('Please send a voice message only.'))


@router.callback_query(F.data.startswith('archive:'))
async def archive_cb(callback: types.CallbackQuery, db_user: BotUser, state: FSMContext):
    await state.clear()
    if await _apply(callback, db_user.telegram_id, is_active=False, is_archived=True):
        await _say(callback, gettext('📦 Voice archived.'))
        await callback.answer()


@router.callback_query(F.data.startswith('delete:'))
async def delete_cb(callback: types.CallbackQuery, db_user: BotUser, state: FSMContext):
    await state.clear()
    voice_id = callback.data.split(':', 1)[1]
    if await _apply(callback, db_user.telegram_id, is_active=False):
        undo_button = types.InlineKeyboardMarkup(
            inline_keyboard=[[types.InlineKeyboardButton(text='↩️ Undo', callback_data=f'undo:{voice_id}')]]
        )
        await _say(callback, gettext('🗑️ Voice removed.'), undo_button)
        await callback.answer()


@router.callback_query(F.data.startswith('toggle_public:'))
async def toggle_public_cb(callback: types.CallbackQuery, db_user: BotUser):
    if await _apply(callback, db_user.telegram_id, is_public=~DjangoF('is_public')):
        await callback.answer(gettext('✅ Visibility toggled.'))
        await _say(callback, gettext('✅ Visibility toggled.'))


@router.callback_query(F.data.startswith('undo:'))
async def undo_cb(callback: types.CallbackQuery, db_user: BotUser):
    if await _apply(callback, db_user.telegram_id, is_active=True):
        await _say(callback, gettext('↩️ Voice restored.'))
        await callback.answer()
