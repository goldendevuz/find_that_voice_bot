import uuid
from aiogram import Router, F
from aiogram.types import InlineQuery, InlineQueryResultCachedVoice, ChosenInlineResult, InlineKeyboardMarkup, InlineKeyboardButton
from asgiref.sync import sync_to_async
from django.db.models import F as DjangoF, Q
from django.core.cache import cache

from voices.models import Voice, BotUser
from bot.utils.cache import cache_key, invalidate_inline_cache

router = Router()

@router.inline_query()
async def inline_query_handler(query: InlineQuery, db_user: BotUser):
    text = query.query.strip()
    
    # We will search globally across all voices to support the "shared" aspect,
    # but could be filtered by db_user if we wanted it strictly personal.
    
    @sync_to_async
    def search_voices():
        qs = Voice.objects.filter(is_active=True, is_archived=False).filter(Q(is_public=True) | Q(owner__telegram_id=db_user.telegram_id))
        if text:
            qs = qs.filter(description__icontains=text)
        # Order by usage count, limit to 50
        return list(qs.order_by('-usage_count', '-created')[:50])
        
    # Check cache first
    # cache_key_str = cache_key(db_user.telegram_id, text)
    # cached = cache.get(cache_key_str)
    # if cached:
    #     await query.answer(cached, cache_time=600, is_personal=False)
    #     return

    # If the user didn't type a query and has no active audios, respond with a friendly notice
    if not text:
        # Check if the user has any active (non‑archived) voices
        @sync_to_async
        def has_active():
            return Voice.objects.filter(is_active=True, is_archived=False, owner__telegram_id=db_user.telegram_id).exists()
        has_active_voice = await has_active()
        if not has_active_voice:
            from aiogram.types import InlineQueryResultArticle, InputTextMessageContent
            notice = InlineQueryResultArticle(
                id='no_audios',
                title='📣 Siz hali audio qo\'shmagansiz\n📣 You have not added any audio yet\n📣 Вы ещё не добавили ни одного аудио',
                input_message_content=InputTextMessageContent(message_text='Siz hali audio qo\'shmagansiz\nYou have not added any audio yet\nВы ещё не добавили ни одного аудио'),
            )
            await query.answer([notice], cache_time=0, is_personal=False)
            return
    voices = await search_voices()

    results = []
    for voice in voices:
        result_id = str(voice.id)
        # Inline keyboard for edit actions (vertical layout)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Edit | ✏️ Tahrirlash | ✏️ Редактировать", callback_data=f"edit_desc:{voice.id}")],
            [InlineKeyboardButton(text="🔁 Replace | 🔁 O'zgartirish | 🔁 Заменить", callback_data=f"replace_audio:{voice.id}")],
            [InlineKeyboardButton(text="📦 Archive | 📦 Arxivga qo'shish | 📦 Архивировать", callback_data=f"archive:{voice.id}")],
            [InlineKeyboardButton(text="🗑️ Delete | 🗑️ O'chirish | 🗑️ Удалить", callback_data=f"delete:{voice.id}")],
            [InlineKeyboardButton(text="🌐 Public/Private | 🌐 Ommaviy/Privat | 🌐 Публичный/Приватный", callback_data=f"toggle_public:{voice.id}")],
        ])
        results.append(
            InlineQueryResultCachedVoice(
                id=result_id,
                voice_file_id=voice.file_id,
                title=voice.description[:100],
                reply_markup=keyboard,
            )
        )
    # Store in cache for 10 minutes
    # cache.set(cache_key_str, results, timeout=600)
    await query.answer(results, cache_time=0, is_personal=False)


@router.chosen_inline_result()
async def chosen_inline_result_handler(chosen_result: ChosenInlineResult):
    # The chosen_result.result_id is our voice.id
    try:
        voice_id = int(chosen_result.result_id)
        
        @sync_to_async
        def increment_usage():
            Voice.objects.filter(id=voice_id).update(usage_count=DjangoF('usage_count') + 1)
            
        await increment_usage()
    except (ValueError, TypeError):
        pass
