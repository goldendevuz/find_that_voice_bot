"""Writes down the text of untitled audio in the background, one at a time."""

import asyncio
import logging
from collections import defaultdict

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.utils import translation
from django.utils.translation import gettext

from bot.utils import speech
from bot.utils.ai_voice import download
from bot.utils.cache import invalidate_inline_cache
from bot.utils.db import run_db
from bot.utils.webapp import library_keyboard
from voices import library
from voices.models import BotUser, Voice

_queue: asyncio.Queue | None = None
_queued: set = set()
_pending: dict[int, int] = defaultdict(int)
_written: dict[int, list] = defaultdict(list)


def enqueue(voice_id, owner_id: int) -> None:
    if _queue is None or voice_id in _queued:
        return
    _queued.add(voice_id)
    _pending[owner_id] += 1
    _queue.put_nowait((voice_id, owner_id))


async def transcribe(bot: Bot, voice_id) -> str:
    """Text written into the voice, or "" when nothing changed."""
    voice = await run_db(lambda: library.untranscribed().filter(id=voice_id).first())
    if voice is None:
        return ""
    try:
        heard = await speech.transcribe(await download(bot, voice.file_id))
    except (TelegramBadRequest, speech.BadAudio):
        logging.warning("Cannot transcribe voice %s", voice_id, exc_info=True)
        await run_db(library.mark_transcribed, voice_id)
        return ""
    except (TelegramAPIError, OSError, speech.Unavailable):
        # Left unmarked, so the next start picks it up again.
        logging.warning("Transcription postponed for voice %s", voice_id, exc_info=True)
        return ""
    if not await run_db(library.apply_transcript, voice_id, heard["text"], heard["gender"]):
        return ""
    await invalidate_inline_cache(voice.owner_id)
    return heard["text"]


async def _tell(bot: Bot, owner_id: int, written: list) -> None:
    language = await run_db(
        lambda: BotUser.objects.filter(telegram_id=owner_id).values_list("language", flat=True).first()
    )
    with translation.override(language or "uz"):
        if len(written) > 1:
            await bot.send_message(
                owner_id,
                gettext("📝 I wrote down the text of %(count)s audios. Check them in your library.")
                % {"count": len(written)},
                reply_markup=library_keyboard(),
            )
            return
        voice_id, text = written[0]
        voice = await run_db(lambda: Voice.objects.get(id=voice_id))
        caption = gettext("📝 I wrote this down:\n%(text)s\n\nIf it is wrong, reply to this audio with the right text.") % {
            "text": text[:700]
        }
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=gettext("🚩 Report a mistake"), callback_data=f"rep:stt:{voice_id}")
        ]])
        send = bot.send_voice if voice.media_type == "voice" else bot.send_audio
        await send(owner_id, voice.file_id, caption=caption, reply_markup=keyboard)


async def _work(bot: Bot) -> None:
    while True:
        voice_id, owner_id = await _queue.get()
        try:
            text = await transcribe(bot, voice_id)
            if text:
                _written[owner_id].append((voice_id, text))
        except Exception:
            logging.exception("Transcription failed for voice %s", voice_id)
        _queued.discard(voice_id)
        _pending[owner_id] -= 1
        if _pending[owner_id] <= 0:
            _pending.pop(owner_id)
            written = _written.pop(owner_id, [])
            if written:
                try:
                    await _tell(bot, owner_id, written)
                except Exception:
                    logging.warning("Could not tell %s about new text", owner_id, exc_info=True)


async def start(bot: Bot) -> asyncio.Task | None:
    """Start the worker and pick up whatever has no text yet."""
    global _queue
    if not speech.enabled():
        return None
    _queue = asyncio.Queue()
    task = asyncio.create_task(_work(bot))
    for voice_id, owner_id in await run_db(lambda: list(library.untranscribed().values_list("id", "owner_id"))):
        enqueue(voice_id, owner_id)
    return task
