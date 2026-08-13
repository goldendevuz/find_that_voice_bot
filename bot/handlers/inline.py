import uuid
from aiogram import Router, F
from aiogram.types import InlineQuery, InlineQueryResultCachedVoice, ChosenInlineResult, InlineKeyboardMarkup, InlineKeyboardButton, InlineQueryResultArticle, InputTextMessageContent
from asgiref.sync import sync_to_async
from django.db.models import F as DjangoF, Q
from django.core.cache import cache

from voices.models import Voice, BotUser
from bot.utils.cache import cache_key, invalidate_inline_cache

router = Router()


@router.inline_query()
async def inline_query_handler(query: InlineQuery, db_user: BotUser):
    text = query.query.strip()

    cache_key_str = cache_key(db_user.telegram_id, text)
    cached = await cache.aget(cache_key_str)
    if cached:
        await query.answer(cached, cache_time=300, is_personal=False)
        return

    if not text:
        has_active_voice = await sync_to_async(
            Voice.objects.filter(is_active=True, is_archived=False, owner__telegram_id=db_user.telegram_id).exists
        )()
        if not has_active_voice:
            notice = InlineQueryResultArticle(
                id='no_audios',
                title='📣 Siz hali audio qo\'shmagansiz',
                input_message_content=InputTextMessageContent(message_text='Siz hali audio qo\'shmagansiz'),
            )
            await query.answer([notice], cache_time=0, is_personal=False)
            return

    async def search_voices():
        qs = Voice.objects.filter(is_active=True, is_archived=False).filter(
            Q(is_public=True) | Q(owner__telegram_id=db_user.telegram_id)
        )
        if text:
            qs = qs.filter(description__icontains=text)
        return await sync_to_async(lambda: list(qs.order_by('-usage_count', '-created')[:50]))()

    voices = await search_voices()

    results = []
    for voice in voices:
        result_id = str(voice.id)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Edit / Tahrirlash / Редактировать", callback_data=f"edit_desc:{voice.id}")],
            [InlineKeyboardButton(text="🔁 Replace / O'zgartirish / Заменить", callback_data=f"replace_audio:{voice.id}")],
            [InlineKeyboardButton(text="📦 Archive / Arxivga / Архивировать", callback_data=f"archive:{voice.id}")],
            [InlineKeyboardButton(text="🗑️ Delete / O'chirish / Удалить", callback_data=f"delete:{voice.id}")],
            [InlineKeyboardButton(text="🌐 Public/Private", callback_data=f"toggle_public:{voice.id}")],
        ])
        results.append(
            InlineQueryResultCachedVoice(
                id=result_id,
                voice_file_id=voice.file_id,
                title=voice.description[:100],
                reply_markup=keyboard,
            )
        )

    await cache.aset(cache_key_str, results, timeout=300)
    await query.answer(results, cache_time=0, is_personal=False)


@router.chosen_inline_result()
async def chosen_inline_result_handler(chosen_result: ChosenInlineResult):
    try:
        voice_id = uuid.UUID(chosen_result.result_id)
        await sync_to_async(
            lambda: Voice.objects.filter(id=voice_id).update(usage_count=DjangoF('usage_count') + 1)
        )()
    except (ValueError, TypeError, AttributeError):
        pass
