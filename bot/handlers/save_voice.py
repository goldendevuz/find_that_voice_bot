from aiogram import Router, F, types
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from asgiref.sync import sync_to_async
from django.db import IntegrityError
from django.utils.translation import gettext
from django.core.cache import cache
from bot.utils.cache import invalidate_inline_cache
from voices.models import BotUser, Voice

router = Router()

class SaveVoiceStates(StatesGroup):
    waiting_for_description = State()

@router.message(Command("cancel"))
async def cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Cancelled\n❌ Bekor qilindi\n❌ Отменено")

@router.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Welcome to Find That Voice!\n\n"
        "📣 Xush kelibsiz! Botga ovoz yuboring, tavsifini kiriting.\n\n"
        "👋 Добро пожаловать! Отправьте голосовое сообщение, укажите описание.\n\n"
        "Send me any voice message, and I'll ask you for a description. \nLater, you can search for it in any chat by typing:\n"
        "`@FindThatVoiceBot <your description>`",
        parse_mode="Markdown",
    )

@router.message(F.voice | F.audio)
async def handle_voice(message: types.Message, state: FSMContext):
    telegram_file = message.voice or message.audio

    file_id = telegram_file.file_id
    file_unique_id = telegram_file.file_unique_id
    
    # Store the voice details in state
    await state.update_data(
        file_id=file_id,
        file_unique_id=file_unique_id
    )
    await state.set_state(SaveVoiceStates.waiting_for_description)
    await message.reply("🔊 Voice received! Now, send me a text description or keywords for this voice.\n🔊 Ovoz qabul qilindi! Endi tavsif yoki kalit so'z yuboring.\n🔊 Получено голосовое! Теперь отправьте описание.")

@router.message(SaveVoiceStates.waiting_for_description, F.text)
async def handle_description(message: types.Message, state: FSMContext, db_user: BotUser):
    data = await state.get_data()
    file_id = data.get("file_id")
    file_unique_id = data.get("file_unique_id")
    description = message.text

    if not file_id:
        await message.reply('❗ Something went wrong. Please send the voice message again.\n❗ Xatolik yuz berdi. Iltimos, ovozli xabarni yana yuboring.\n❗ Что-то пошло не так. Пожалуйста, отправьте голосовое сообщение еще раз.')
        await state.clear()
        return

    # Save to database
    try:
        await sync_to_async(Voice.objects.create)(
            owner=db_user,
            file_id=file_id,
            file_unique_id=file_unique_id,
            description=description
        )
        await message.reply("✅ Voice saved successfully! You can now search for it using inline mode.\n✅ Ovoz muvaffaqiyatli saqlandi! Endi inline rejimda qidirishingiz mumkin.\n✅ Голос успешно сохранён! Теперь можно искать в inline режиме.")
    except IntegrityError:
        # If the user already saved this exact voice, we could just update the description, but let's keep it simple.
        await message.reply("⚠️ You have already saved this voice message.\n⚠️ Siz bu ovozni oldin saqlagansiz.\n⚠️ Вы уже сохранили это голосовое сообщение.")
    except Exception as e:
        await message.reply("❗ An unexpected error occurred. Please try again later.\n❗ Kutilmaganda xatolik sodir bo'ldi. Keyinroq qayta urinib ko'ring.\n❗ Произошла неожиданная ошибка. Пожалуйста, попробуйте позже.")
    finally:
        await invalidate_inline_cache(db_user.telegram_id, description)
        await state.clear()

@router.message(SaveVoiceStates.waiting_for_description, ~F.text)
async def handle_invalid_description(message: types.Message):
    await message.reply(gettext("Please send text only for the description."))
