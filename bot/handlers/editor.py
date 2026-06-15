from aiogram import Router, F, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from asgiref.sync import sync_to_async
from django.db.models import F as DjangoF
from django.core.cache import cache

from voices.models import Voice, BotUser
from bot.utils.cache import cache_key, invalidate_inline_cache

router = Router()

class EditVoiceStates(StatesGroup):
    waiting_for_new_description = State()
    waiting_for_new_audio = State()

# ---------- Edit description ----------
@router.callback_query(F.data.startswith('edit_desc:'))
async def edit_description_cb(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    await state.update_data(voice_id=voice_id, user_id=db_user.telegram_id)
    await state.set_state(EditVoiceStates.waiting_for_new_description)
    if callback.message:
        await callback.message.edit_text(gettext('✏️ Yangi tavsifni yuboring.'))
    else:
        await callback.answer(gettext('✏️ Yangi tavsifni yuboring.'))
    await callback.answer()

@router.message(EditVoiceStates.waiting_for_new_description, F.text)
async def set_new_description(message: types.Message, state: FSMContext):
    data = await state.get_data()
    voice_id = data.get('voice_id')
    user_id = data.get('user_id')
    new_desc = message.text
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(description=new_desc))()
    await invalidate_inline_cache(user_id)

    await message.answer(gettext('✅ Tavsif yangilandi.'))
    await state.clear()

# ---------- Replace audio ----------
@router.callback_query(F.data.startswith('replace_audio:'))
async def replace_audio_cb(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    await state.update_data(voice_id=voice_id, user_id=db_user.telegram_id)
    await state.set_state(EditVoiceStates.waiting_for_new_audio)
    if callback.message:
        await callback.message.edit_text(gettext('🔁 Yangi ovoz faylini yuboring.'))
    else:
        await callback.answer(gettext('🔁 Yangi ovoz faylini yuboring.'))

@router.message(EditVoiceStates.waiting_for_new_audio, F.voice)
async def set_new_audio(message: types.Message, state: FSMContext):
    data = await state.get_data()
    voice_id = data.get('voice_id')
    user_id = data.get('user_id')
    telegram_file = message.voice or message.audio

    file_id = telegram_file.file_id
    file_unique_id = telegram_file.file_unique_id
    
    # Check if the new audio is different from the existing one
    existing = await sync_to_async(lambda: Voice.objects.filter(id=voice_id).values_list('file_unique_id', flat=True).first())()
    if existing == file_unique_id:
        await message.answer(
        gettext(
            "👋 Welcome to Find That Voice!\n\n"
            "Send me any voice message, and I'll ask you for a description. "
            "Later, you can search for it in any chat by typing:\n"
            "`@FindThatVoiceBot <your description>`"
        ),
        parse_mode="Markdown",
    )
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(file_id=file_id, file_unique_id=file_unique_id))()
    await invalidate_inline_cache(user_id)

    await message.answer(gettext('✅ Ovoz fayli yangilandi.'))
    await state.clear()

# ---------- Archive (soft delete) ----------
@router.callback_query(F.data.startswith('archive:'))
async def archive_cb(callback: types.CallbackQuery, db_user: BotUser, state: FSMContext):
    await state.clear()
    voice_id = callback.data.split(':', 1)[1]
    user_id = db_user.telegram_id
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_active=False, is_archived=True))()
    await invalidate_inline_cache(user_id)
    await callback.message.edit_text(gettext('📦 Voice archived (soft deleted).'))
    await callback.answer()

# ---------- Delete (soft) ----------
@router.callback_query(F.data.startswith('delete:'))
async def delete_cb(callback: types.CallbackQuery, db_user: BotUser, state: FSMContext):
    voice_id = callback.data.split(':', 1)[1]
    user_id = db_user.telegram_id
    # Soft delete the voice (deactivate) and invalidate cache
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_active=False))()
    await invalidate_inline_cache(user_id)
    undo_button = types.InlineKeyboardMarkup(inline_keyboard=[[types.InlineKeyboardButton(text='↩️ Undo', callback_data=f'undo:{voice_id}')]])
    await callback.message.edit_text(gettext('🗑️ Voice removed (soft).'), reply_markup=undo_button)
    await callback.answer()
    await state.clear()

# ---------- Toggle public/private ----------
@router.callback_query(F.data.startswith('toggle_public:'))
async def toggle_public_cb(callback: types.CallbackQuery, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    # Toggle is_public flag
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_public=~DjangoF('is_public')) )()
    # Invalidate cache for user (may affect inline results)
    await invalidate_inline_cache(db_user.telegram_id)
    await callback.answer(gettext('✅ Visibility toggled.'))
    await callback.message.edit_text(gettext('✅ Visibility toggled.'))

# ---------- Undo ----------
@router.callback_query(F.data.startswith('undo:'))
async def undo_cb(callback: types.CallbackQuery, db_user: BotUser):
    voice_id = callback.data.split(':', 1)[1]
    user_id = db_user.telegram_id
    # Restore the voice and invalidate cache
    await sync_to_async(lambda: Voice.objects.filter(id=voice_id).update(is_active=True))()
    await invalidate_inline_cache(user_id)
    await callback.message.edit_text(gettext('↩️ Voice restored.'))
    await callback.answer()
