"""Fill in a speaker's public profile (photo, bio) from the Bot API."""

import logging
from datetime import timedelta

from aiogram.exceptions import TelegramAPIError
from django.utils import timezone

from bot.utils.db import run_db
from voices.models import Speaker

REFRESH_AFTER = timedelta(days=7)


async def fetch_profile(bot, speaker_id) -> None:
    speaker = await run_db(lambda: Speaker.objects.filter(id=speaker_id).first())
    if speaker is None or speaker.tg_id is None:
        return
    if speaker.profile_checked_at and timezone.now() - speaker.profile_checked_at < REFRESH_AFTER:
        return
    found = {"profile_checked_at": timezone.now()}
    # Both calls are refused for people whose privacy settings hide them from the bot.
    try:
        chat = await bot.get_chat(speaker.tg_id)
        found["bio"] = (chat.bio or chat.description or "")[:1000]
        if chat.photo:
            found["photo_file_id"] = chat.photo.small_file_id
    except TelegramAPIError as exc:
        logging.debug("get_chat refused for speaker %s: %s", speaker_id, exc)
    except Exception:
        logging.warning("get_chat failed for speaker %s", speaker_id, exc_info=True)
    if "photo_file_id" not in found and speaker.tg_id > 0:
        try:
            photos = await bot.get_user_profile_photos(speaker.tg_id, limit=1)
            if photos.photos:
                found["photo_file_id"] = photos.photos[0][0].file_id
        except TelegramAPIError as exc:
            logging.debug("profile photo refused for speaker %s: %s", speaker_id, exc)
        except Exception:
            logging.warning("profile photo failed for speaker %s", speaker_id, exc_info=True)
    await run_db(lambda: Speaker.objects.filter(id=speaker_id).update(**found))
