from aiogram import Router, F, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from asgiref.sync import sync_to_async
from django.db.models import F as DjangoF
from django.utils.translation import gettext

from voices.models import Voice, BotUser
from bot.utils.cache import invalidate_inline_cache

router = Router()


class EditVoiceStates(StatesGroup):
    waiting_for_new_description = State()
    waiting_for_new_audio = State()


@router.callback_query(F.data.startswith('edit_desc:'))
async def edit_description_cb(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    await state.update_data(voice_id=voice_id, user_id=db_user.telegram_id)
    await state.set_state(EditVoiceStates.waiting_for_new_description)
    await callback.message.edit_text(gettext('✏️ Send new description.'))
    await callback.answer()


@router.message(EditVoiceStates.waiting_for_new_description, F.text)
async def set_new_description(message: types.Message, state: FSMContext):
    data = await state.get_data()
    voice_id = data.get('voice_id')
    user_id = data.get('user_id')
    new_desc = message.text
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(description=new_desc))()
    await invalidate_inline_cache(user_id)
    await message.answer(gettext('✅ Description updated.'))
    await state.clear()


@router.callback_query(F.data.startswith('replace_audio:'))
async def replace_audio_cb(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    await state.update_data(voice_id=voice_id, user_id=db_user.telegram_id)
    await state.set_state(EditVoiceStates.waiting_for_new_audio)
    await callback.message.edit_text(gettext('🔁 Send new voice file.'))
    await callback.answer()


@router.message(EditVoiceStates.waiting_for_new_audio, F.voice | F.audio)
async def set_new_audio(message: types.Message, state: FSMContext):
    data = await state.get_data()
    voice_id = data.get('voice_id')
    user_id = data.get('user_id')
    telegram_file = message.voice or message.audio

    file_id = telegram_file.file_id
    file_unique_id = telegram_file.file_unique_id

    existing = await sync_to_async(
        lambda: Voice.objects.filter(id=voice_id).values_list('file_unique_id', flat=True).first()
    )()
    if existing == file_unique_id:
        await message.answer(gettext('⚠️ This is the same voice. No changes made.'))
        await state.clear()
        return

    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(
        file_id=file_id, file_unique_id=file_unique_id
    ))()
    await invalidate_inline_cache(user_id)
    await message.answer(gettext('✅ Voice file replaced.'))
    await state.clear()


@router.message(EditVoiceStates.waiting_for_new_audio, ~(F.voice | F.audio))
async def invalid_replace_audio(message: types.Message):
    await message.answer(gettext('Please send a voice message only.'))


@router.callback_query(F.data.startswith('archive:'))
async def archive_cb(callback: types.CallbackQuery, db_user: BotUser, state: FSMContext):
    await state.clear()
    voice_id = callback.data.split(':', 1)[1]
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_active=False, is_archived=True))()
    await invalidate_inline_cache(db_user.telegram_id)
    await callback.message.edit_text(gettext('📦 Voice archived.'))
    await callback.answer()


@router.callback_query(F.data.startswith('delete:'))
async def delete_cb(callback: types.CallbackQuery, db_user: BotUser, state: FSMContext):
    voice_id = callback.data.split(':', 1)[1]
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_active=False))()
    await invalidate_inline_cache(db_user.telegram_id)
    undo_button = types.InlineKeyboardMarkup(
        inline_keyboard=[[types.InlineKeyboardButton(text='↩️ Undo', callback_data=f'undo:{voice_id}')]]
    )
    await callback.message.edit_text(gettext('🗑️ Voice removed.'), reply_markup=undo_button)
    await callback.answer()
    await state.clear()


@router.callback_query(F.data.startswith('toggle_public:'))
async def toggle_public_cb(callback: types.CallbackQuery, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_public=~DjangoF('is_public')))()
    await invalidate_inline_cache(db_user.telegram_id)
    await callback.answer(gettext('✅ Visibility toggled.'))
    await callback.message.edit_text(gettext('✅ Visibility toggled.'))


@router.callback_query(F.data.startswith('undo:'))
async def undo_cb(callback: types.CallbackQuery, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_active=True))()
    await invalidate_inline_cache(db_user.telegram_id)
    await callback.message.edit_text(gettext('↩️ Voice restored.'))
    await callback.answer()
