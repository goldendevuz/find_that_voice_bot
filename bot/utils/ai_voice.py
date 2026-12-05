"""Synthetic voices: pick one that matches the speaker, make it, offer the choice."""

import io
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from django.utils.translation import gettext

from bot.utils import speech
from bot.utils.db import run_db
from voices import library
from voices.models import Voice

FEMALE, MALE = "f1", "m1"


class NoText(Exception):
    pass


async def download(bot: Bot, file_id: str) -> bytes:
    info = await bot.get_file(file_id)
    data: io.BytesIO = await bot.download_file(info.file_path)
    return data.read()


async def _judge(bot: Bot, file_id: str) -> str:
    """Gender of one recording; unknown rather than an error."""
    if not file_id:
        return ""
    try:
        return await speech.gender(await download(bot, file_id))
    except (TelegramAPIError, OSError, speech.BadAudio, speech.Unavailable):
        logging.warning("Could not judge the voice", exc_info=True)
        return ""


async def match_speaker(bot: Bot, voice: Voice) -> str:
    speaker = voice.speaker
    gender = speaker.gender if speaker else ""
    if not gender and voice.media_type == "voice" and not voice.needs_file:
        gender = await _judge(bot, voice.file_id)
        if gender and speaker:
            await run_db(library.set_speaker_gender, speaker.id, gender)
    return MALE if gender == "m" else FEMALE


async def match_owner(bot: Bot, owner_id: int) -> str:
    gender, sample = await run_db(library.self_gender, owner_id)
    gender = gender or await _judge(bot, sample)
    return MALE if gender == "m" else FEMALE


def other(code: str) -> str:
    return FEMALE if code == MALE else MALE


def voice_label(code: str) -> str:
    return gettext("👨 Male voice") if code == MALE else gettext("👩 Female voice")


def choice_keyboard(voice: Voice) -> InlineKeyboardMarkup:
    def pick(label: str, ai: bool):
        mark = "✅ " if voice.uses_ai == ai else ""
        return InlineKeyboardButton(text=mark + label, callback_data=f"ai:{voice.id}:{int(ai)}")

    swap = other(voice.ai_voice)
    return InlineKeyboardMarkup(inline_keyboard=[
        [pick(gettext("Original"), False), pick(gettext("AI voice"), True)],
        [InlineKeyboardButton(text=voice_label(swap), callback_data=f"mk:{voice.id}:{swap}")],
        [InlineKeyboardButton(text=gettext("🚩 Report a mistake"), callback_data=f"rep:tts:{voice.id}")],
    ])


async def create(bot: Bot, owner_id: int, voice: Voice, code: str = "") -> Voice:
    """Read the voice's text aloud and keep it beside the original.

    The owner hears it in their chat and decides which version to use; the choice
    they already made is left as it was.
    """
    text = voice.description.strip()
    if not text:
        raise NoText
    code = code or await match_speaker(bot, voice)
    audio, seconds = await speech.synthesize(text, code)
    voice.ai_voice = code
    sent = await bot.send_voice(
        owner_id, BufferedInputFile(audio, "ai.ogg"), duration=seconds,
        caption=gettext("🤖 AI voice. The original is untouched; choose which one to use."),
        reply_markup=choice_keyboard(voice),
    )
    return await run_db(library.set_ai, owner_id, voice.id, sent.voice.file_id, code, text)
