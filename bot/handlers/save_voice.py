import asyncio
import logging
from collections import Counter

from aiogram import Router, F, types
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, default_state
from django.utils import translation
from django.utils.translation import gettext

from bot.handlers.editor import EditVoiceStates
from bot.utils import speech, transcriber
from bot.utils.cache import invalidate_inline_cache
from bot.utils.db import run_db
from bot.utils.profile import fetch_profile
from bot.utils.webapp import library_keyboard
from voices import library
from voices.models import BotUser, Voice

router = Router()

# Forwarding many audios arrives as separate updates; wait this long for the
# next one before answering, so the user gets one summary instead of fifty.
BATCH_QUIET_SECONDS = 1.5


class SaveVoiceStates(StatesGroup):
    waiting_for_description = State()


@router.message(Command("cancel"))
async def cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(gettext("Cancelled"))


@router.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        gettext(
            "👋 Welcome to Find That Voice!\n\n"
            "Send or forward me voice messages, as many at once as you like. "
            "Add text now or later: reply to an audio with its description. "
            "Then find it in any chat by typing:\n"
            "`@FindThatVoiceBot <text or name>`"
        ),
        parse_mode="Markdown",
        reply_markup=library_keyboard(),
    )


@router.message(Command("app"))
async def cmd_app(message: types.Message):
    keyboard = library_keyboard()
    await message.answer(
        gettext("Your voice library:") if keyboard else gettext("The library app is not available yet."),
        reply_markup=keyboard,
    )


_batches: dict[int, dict] = {}


def summary_text(results: list) -> str:
    """One message describing everything received in a burst."""
    counts = Counter(status for _, status, _ in results)
    lines = []
    if counts[library.NEW]:
        lines.append(gettext("✅ Saved: %(count)s") % {"count": counts[library.NEW]})
    if counts[library.REVIVED]:
        lines.append(gettext("♻️ Restored with their text: %(count)s") % {"count": counts[library.REVIVED]})
    if counts[library.EXISTS]:
        lines.append(gettext("ℹ️ Already in your library: %(count)s") % {"count": counts[library.EXISTS]})
    if counts["failed"]:
        lines.append(gettext("❌ Failed: %(count)s") % {"count": counts["failed"]})
    names = Counter(name for _, status, name in results if status != "failed" and name)
    if names:
        shown = ", ".join(f"{name} ({n})" for name, n in names.most_common(8))
        lines.append(gettext("👤 From: %(names)s") % {"names": shown})
    untitled = sum(1 for voice, _, _ in results if voice is not None and not voice.description)
    if untitled:
        template = (
            gettext("📝 Without text: %(count)s. I will write it down; you can correct it later.")
            if speech.enabled()
            else gettext("✏️ Without text: %(count)s. Reply to any audio with text, or add it in the library.")
        )
        lines.append(template % {"count": untitled})
    return "\n".join(lines)


async def _flush(bot, user_id: int, language: str) -> None:
    await asyncio.sleep(BATCH_QUIET_SECONDS)
    batch = _batches.pop(user_id)
    results, message, state = batch["results"], batch["last"], batch["state"]
    await invalidate_inline_cache(user_id)
    with translation.override(language):
        only = results[0] if len(results) == 1 else None
        if only and only[1] == library.NEW and not only[0].description:
            await state.set_state(SaveVoiceStates.waiting_for_description)
            await state.update_data(voice_id=str(only[0].id))
            template = (
                gettext("✅ Saved from %(name)s. I will write down its text; you can also send your own now.")
                if speech.enabled()
                else gettext("✅ Saved from %(name)s. Send its text now, or add it later.")
            )
            text = template % {"name": only[2]}
        else:
            await state.clear()
            text = summary_text(results)
        try:
            await message.reply(text, reply_markup=library_keyboard())
        except Exception:
            logging.exception("Could not send the save summary to %s", user_id)
    for voice, _, _ in results:
        if voice is not None and not voice.description and not voice.stt_done \
                and voice.duration <= library.STT_MAX_SECONDS:
            transcriber.enqueue(voice.id, user_id)
    for speaker_id in {voice.speaker_id for voice, _, _ in results if voice is not None}:
        await fetch_profile(bot, speaker_id)


@router.message(F.reply_to_message.voice | F.reply_to_message.audio, F.text, ~F.text.startswith("/"))
async def describe_by_reply(message: types.Message, state: FSMContext, db_user: BotUser):
    target = message.reply_to_message
    if target.from_user and message.bot and target.from_user.id == message.bot.id:
        # Our own message: it is not a recording by this user, so only look it up.
        media = target.voice or target.audio
        voice = await run_db(library.by_file, db_user.telegram_id, media.file_unique_id)
        if voice is None:
            await message.reply(gettext("Reply to your own audio, not to the AI voice."))
            return
        voice = await run_db(
            library.update_voice, db_user.telegram_id, voice.id, {"description": message.text}
        )
    else:
        voice = await run_db(
            library.set_description_by_file,
            db_user.telegram_id,
            library.incoming_of(target),
            library.origin_of(target),
            message.text,
        )
    await state.clear()
    await invalidate_inline_cache(db_user.telegram_id)
    await message.reply(gettext("✅ Description updated."))
    await fetch_profile(message.bot, voice.speaker_id)


# via_bot: a search result being sent here is not a new recording by this user.
@router.message(~StateFilter(EditVoiceStates.waiting_for_new_audio), F.voice | F.audio, ~F.via_bot)
async def handle_voice(message: types.Message, state: FSMContext, db_user: BotUser):
    origin = library.origin_of(message)
    try:
        voice, status = await run_db(
            library.save_incoming, db_user.telegram_id, library.incoming_of(message), origin
        )
    except Exception:
        logging.exception("Failed to save audio for %s", db_user.telegram_id)
        voice, status = None, "failed"

    user_id = db_user.telegram_id
    batch = _batches.get(user_id)
    if batch is None:
        batch = _batches[user_id] = {"results": [], "task": None}
    else:
        batch["task"].cancel()
    batch["results"].append((voice, status, origin.name))
    batch["last"], batch["state"] = message, state
    batch["task"] = asyncio.create_task(_flush(message.bot, user_id, db_user.language))


@router.message(SaveVoiceStates.waiting_for_description, F.text, ~F.text.startswith("/"))
async def handle_description(message: types.Message, state: FSMContext, db_user: BotUser):
    data = await state.get_data()
    voice_id = data.get("voice_id")
    changed = voice_id and await run_db(
        library.update_voice, db_user.telegram_id, voice_id, {"description": message.text}
    )
    await state.clear()
    if not changed:
        await message.reply(gettext("❗ Something went wrong. Please send the voice message again."))
        return
    await invalidate_inline_cache(db_user.telegram_id)
    await message.reply(gettext("✅ Description updated."))


@router.message(SaveVoiceStates.waiting_for_description, ~F.text)
async def handle_invalid_description(message: types.Message):
    await message.reply(gettext("Please send text only for the description."))


@router.message(StateFilter(default_state), F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def handle_stray_text(message: types.Message):
    await message.reply(
        gettext("Send me audio to save it. To add text, reply to that audio with it."),
        reply_markup=library_keyboard(),
    )
