from aiogram import Router, F, types
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, default_state
from django.db import IntegrityError
from django.utils.translation import gettext
from bot.utils.cache import invalidate_inline_cache
from bot.utils.db import run_db
from voices.models import BotUser, Voice

router = Router()


class SaveVoiceStates(StatesGroup):
    waiting_for_description = State()


@router.message(Command("cancel"))
async def cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(gettext("Cancelled"))


@router.message(StateFilter(default_state), CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        gettext(
            "👋 Welcome to Find That Voice!\n\n"
            "Send me any voice message, and I'll ask you for a description. "
            "Later, you can search for it in any chat by typing:\n"
            "`@FindThatVoiceBot <your description>`"
        ),
        parse_mode="Markdown",
    )


@router.message(StateFilter(default_state), F.voice | F.audio)
async def handle_voice(message: types.Message, state: FSMContext):
    telegram_file = message.voice or message.audio

    file_id = telegram_file.file_id
    file_unique_id = telegram_file.file_unique_id

    await state.update_data(
        file_id=file_id,
        file_unique_id=file_unique_id
    )
    await state.set_state(SaveVoiceStates.waiting_for_description)
    await message.reply(
        gettext("🎙️ Voice received! Now, send me a text description or keywords for this voice.")
    )


@router.message(SaveVoiceStates.waiting_for_description, F.text)
async def handle_description(message: types.Message, state: FSMContext, db_user: BotUser):
    data = await state.get_data()
    file_id = data.get("file_id")
    file_unique_id = data.get("file_unique_id")
    description = message.text

    if not file_id:
        await message.reply(
            gettext("❗ Something went wrong. Please send the voice message again.")
        )
        await state.clear()
        return

    try:
        await run_db(
            Voice.objects.create,
            owner_id=db_user.telegram_id,
            file_id=file_id,
            file_unique_id=file_unique_id,
            description=description,
        )
        await message.reply(
            gettext("✅ Voice saved successfully! You can now search for it using inline mode.")
        )
    except IntegrityError:
        await message.reply(
            gettext("⚠️ You have already saved this voice message.")
        )
    except Exception:
        await message.reply(
            gettext("❌ Failed to save voice. Please try again.")
        )
    finally:
        await invalidate_inline_cache(db_user.telegram_id, description)
        await state.clear()


@router.message(SaveVoiceStates.waiting_for_description, ~F.text)
async def handle_invalid_description(message: types.Message):
    await message.reply(gettext("Please send text only for the description."))
