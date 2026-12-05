import os
import uuid

from aiogram import Router
from aiogram.types import (
    ChosenInlineResult,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedVoice,
    InputTextMessageContent,
)
from django.db.models import F as DjangoF

from voices.models import Voice, BotUser
from bot.utils.cache import cache_get, cache_key, cache_set, get_version
from bot.utils.db import run_db
from voices.library import inline_search

router = Router()

# Telegram allows 50 results per answer, but every result carries a file id, a
# title and (for the owner) a five-button keyboard. Sending 50 of those builds a
# payload large enough to time out on a slow uplink, which is what produced the
# 27s and 60s answerInlineQuery failures. Page instead.
PAGE_SIZE = 20

# Telegram caches an answer for this long and serves repeat queries itself,
# without waking the bot. The cost is that edits can take this long to show up.
ANSWER_CACHE_TIME = int(os.getenv("INLINE_CACHE_TIME", "30"))


def _title(voice: Voice) -> str:
    """Telegram rejects the whole answer if any title is empty."""
    if voice.description:
        return voice.description[:100]
    who = voice.speaker.name if voice.speaker else "🎙"
    return f"{who} · {(voice.sent_at or voice.created):%d.%m.%Y}"[:100]


def _build_result(voice: Voice, telegram_id: int):
    keyboard = None
    # Only the owner gets the edit controls. Other users cannot act on the voice
    # anyway, and dropping the markup shrinks the answer we have to upload.
    if voice.owner_id == telegram_id:
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✏️ Edit / Tahrirlash / Редактировать",
                        callback_data=f"edit_desc:{voice.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🔁 Replace / O'zgartirish / Заменить",
                        callback_data=f"replace_audio:{voice.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="📦 Archive / Arxivga / Архивировать",
                        callback_data=f"archive:{voice.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🗑️ Delete / O'chirish / Удалить",
                        callback_data=f"delete:{voice.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🌐 Public/Private",
                        callback_data=f"toggle_public:{voice.id}",
                    )
                ],
            ]
        )
    file_id, media_type = voice.chosen()
    if media_type == "audio":
        return InlineQueryResultCachedAudio(
            id=str(voice.id), audio_file_id=file_id, reply_markup=keyboard
        )
    return InlineQueryResultCachedVoice(
        id=str(voice.id),
        voice_file_id=file_id,
        title=_title(voice),
        reply_markup=keyboard,
    )


def _empty_notice() -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id="no_audios",
        title="📣 Siz hali audio qo'shmagansiz",
        input_message_content=InputTextMessageContent(
            message_text="Siz hali audio qo'shmagansiz"
        ),
    )


@router.inline_query()
async def inline_query_handler(query: InlineQuery, db_user: BotUser):
    text = query.query.strip()
    offset = int(query.offset) if query.offset and query.offset.isdigit() else 0

    version = await get_version(db_user.telegram_id)
    key = cache_key(db_user.telegram_id, version, text, offset)

    cached = await cache_get(key)
    if cached is not None:
        results, next_offset = cached
    else:
        voices = await run_db(inline_search, db_user.telegram_id, text, offset, PAGE_SIZE)
        results = [_build_result(voice, db_user.telegram_id) for voice in voices]
        next_offset = str(offset + PAGE_SIZE) if len(voices) == PAGE_SIZE else ""
        await cache_set(key, (results, next_offset))

    # Nothing at all to show on an unfiltered query means the user has no
    # voices yet. A filtered query with no hits just returns nothing.
    if not results and not text and not offset:
        results = [_empty_notice()]

    await query.answer(
        results,
        cache_time=ANSWER_CACHE_TIME,
        is_personal=True,
        next_offset=next_offset,
    )


@router.chosen_inline_result()
async def chosen_inline_result_handler(chosen_result: ChosenInlineResult):
    try:
        voice_id = uuid.UUID(chosen_result.result_id)
    except (ValueError, TypeError, AttributeError):
        return
    await run_db(
        lambda: Voice.objects.filter(id=voice_id).update(
            usage_count=DjangoF("usage_count") + 1
        )
    )
