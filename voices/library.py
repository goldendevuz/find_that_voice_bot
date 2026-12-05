"""Library rules shared by the bot handlers and the Mini App API (blocking ORM)."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from voices.models import BotUser, Report, Speaker, Voice

MAX_DESCRIPTION = 1000
MAX_NAME = 120
MAX_COMMENT = 1000
# Longer recordings would hold the shared machine for minutes.
STT_MAX_SECONDS = 600
REPORTS_PER_DAY = 20

NEW, REVIVED, EXISTS = "new", "revived", "exists"


@dataclass
class Origin:
    """Who an audio came from, read off the Telegram message."""

    key: str
    kind: str
    name: str
    tg_id: int | None = None
    username: str = ""
    language_code: str = ""
    is_premium: bool = False


@dataclass
class Incoming:
    file_id: str
    file_unique_id: str
    media_type: str
    duration: int
    sent_at: datetime | None
    caption: str = ""


def _full_name(*parts) -> str:
    return " ".join(p for p in parts if p)[:255]


def _user_origin(user, owner_id: int) -> Origin:
    own = user.id == owner_id
    return Origin(
        key=f"u:{user.id}",
        kind=Speaker.SELF if own else Speaker.USER,
        name=_full_name(user.first_name, user.last_name) or str(user.id),
        tg_id=user.id,
        username=user.username or "",
        language_code=user.language_code or "",
        is_premium=bool(user.is_premium),
    )


def origin_of(message) -> Origin:
    forward = message.forward_origin
    if forward is None:
        return _user_origin(message.from_user, message.from_user.id)
    if forward.type == "user":
        return _user_origin(forward.sender_user, message.from_user.id)
    if forward.type == "hidden_user":
        name = forward.sender_user_name[:255]
        return Origin(key=f"h:{name.casefold()}", kind=Speaker.HIDDEN, name=name)
    chat = forward.chat if forward.type == "channel" else forward.sender_chat
    signature = getattr(forward, "author_signature", None) or ""
    title = chat.title or str(chat.id)
    return Origin(
        key=f"c:{chat.id}:{signature.casefold()}"[:300],
        kind=Speaker.CHAT,
        name=_full_name(signature, f"({title})") if signature else title[:255],
        tg_id=chat.id,
        username=chat.username or "",
    )


def incoming_of(message) -> Incoming:
    media = message.voice or message.audio
    forward = message.forward_origin
    return Incoming(
        file_id=media.file_id,
        file_unique_id=media.file_unique_id,
        media_type="voice" if message.voice else "audio",
        duration=media.duration or 0,
        sent_at=forward.date if forward else message.date,
        caption=(message.caption or "").strip()[:MAX_DESCRIPTION],
    )


def upsert_speaker(owner_id: int, origin: Origin) -> Speaker:
    fields = {"kind": origin.kind, "name": origin.name, "tg_id": origin.tg_id,
              "username": origin.username}
    # Telegram omits these on some forwards; never blank out what we already know.
    if origin.language_code:
        fields["language_code"] = origin.language_code
    if origin.is_premium:
        fields["is_premium"] = True
    speaker, _ = Speaker.objects.update_or_create(
        owner_id=owner_id, key=origin.key, defaults=fields
    )
    return speaker


def save_incoming(owner_id: int, item: Incoming, origin: Origin) -> tuple[Voice, str]:
    """Store one received audio. Re-sending a removed or lost one brings it back."""
    speaker = upsert_speaker(owner_id, origin)
    fresh = {"file_id": item.file_id, "media_type": item.media_type,
             "duration": item.duration, "sent_at": item.sent_at, "speaker": speaker}
    try:
        with transaction.atomic():
            voice = Voice.objects.create(
                owner_id=owner_id, file_unique_id=item.file_unique_id,
                description=item.caption, **fresh,
            )
        return voice, NEW
    except IntegrityError:
        voice = Voice.objects.get(owner_id=owner_id, file_unique_id=item.file_unique_id)

    status = EXISTS
    if voice.needs_file or not voice.is_active:
        status = REVIVED
        for name, value in fresh.items():
            setattr(voice, name, value)
        voice.needs_file = False
        voice.is_active = True
        voice.is_archived = False
    elif voice.speaker_id is None:
        voice.speaker = speaker
    if item.caption and not voice.description:
        voice.description = item.caption
    voice.save()
    return voice, status


def set_description_by_file(owner_id: int, item: Incoming, origin: Origin, text: str) -> Voice:
    """The owner replied to an audio with text; save the audio first if needed."""
    voice, _ = save_incoming(owner_id, item, origin)
    voice.description = text.strip()[:MAX_DESCRIPTION]
    voice.save(update_fields=["description", "modified"])
    return voice


def match_text(text: str) -> Q:
    return (
        Q(description__icontains=text)
        | Q(speaker__name__icontains=text)
        | Q(speaker__username__icontains=text.lstrip("@") or text)
    )


def inline_search(telegram_id: int, text: str, offset: int, limit: int) -> list[Voice]:
    usable = Q(needs_file=False) | (Q(use_ai=True) & ~Q(ai_file_id=""))
    qs = Voice.objects.filter(usable, is_active=True, is_archived=False).filter(
        # owner_id is the telegram id itself, so this avoids joining BotUser.
        Q(is_public=True) | Q(owner_id=telegram_id)
    )
    # Other people's undescribed audio is noise nobody can identify.
    qs = qs.exclude(Q(description="") & ~Q(owner_id=telegram_id))
    if text.startswith("#"):
        # "#<id>" is how the Mini App shares one particular audio.
        try:
            qs = qs.filter(id=uuid.UUID(text[1:]))
        except ValueError:
            qs = qs.filter(match_text(text))
    elif text:
        qs = qs.filter(match_text(text))
    return list(
        qs.select_related("speaker").order_by("-usage_count", "-created")[offset : offset + limit]
    )


FILTERS = {
    "all": Q(is_active=True, is_archived=False, needs_file=False),
    "untitled": Q(is_active=True, is_archived=False, needs_file=False, description=""),
    "archived": Q(is_archived=True, needs_file=False),
    "lost": Q(needs_file=True, is_active=True),
}


def library_page(owner_id: int, which: str, text: str, speaker_id, offset: int, limit: int):
    qs = Voice.objects.filter(owner_id=owner_id).filter(FILTERS[which])
    if speaker_id:
        qs = qs.filter(speaker_id=speaker_id)
    if text:
        qs = qs.filter(match_text(text))
    order = ("created",) if which == "untitled" else ("-created",)
    items = list(qs.select_related("speaker").order_by(*order)[offset : offset + limit])
    return items, qs.count()


def library_counts(owner_id: int) -> dict:
    mine = Voice.objects.filter(owner_id=owner_id)
    return mine.aggregate(**{name: Count("id", filter=q) for name, q in FILTERS.items()})


def speakers_of(owner_id: int) -> list[Speaker]:
    return list(
        Speaker.objects.filter(owner_id=owner_id)
        .annotate(total=Count("voices", filter=Q(voices__is_active=True, voices__is_archived=False)))
        .filter(total__gt=0)
        .order_by("-total", "name")[:100]
    )


def owned_voice(owner_id: int, voice_id) -> Voice | None:
    return Voice.objects.select_related("speaker").filter(owner_id=owner_id, id=voice_id).first()


def update_voice(owner_id: int, voice_id, changes: dict) -> Voice | None:
    voice = owned_voice(owner_id, voice_id)
    if voice is None:
        return None
    if "description" in changes:
        voice.description = changes["description"].strip()[:MAX_DESCRIPTION]
    if "is_public" in changes:
        voice.is_public = changes["is_public"]
    if "use_ai" in changes:
        voice.use_ai = changes["use_ai"] and bool(voice.ai_file_id)
    if "is_archived" in changes:
        voice.is_archived = changes["is_archived"]
        voice.is_active = not changes["is_archived"]
    if "is_active" in changes:
        # Both ways leave the archive: removed is gone, restored is back in the list.
        voice.is_active = changes["is_active"]
        voice.is_archived = False
    if "speaker_name" in changes:
        name = " ".join(changes["speaker_name"].split())[:MAX_NAME]
        if not name:
            voice.speaker = None
        else:
            existing = Speaker.objects.filter(owner_id=owner_id, name__iexact=name).first()
            voice.speaker = existing or upsert_speaker(
                owner_id, Origin(key=f"m:{name.casefold()}", kind=Speaker.MANUAL, name=name)
            )
    voice.save()
    return voice


def user_language(owner_id: int, language: str) -> None:
    BotUser.objects.filter(telegram_id=owner_id).update(language=language)


# ---------- speech ----------

def untranscribed():
    return Voice.objects.filter(
        stt_done=False, description="", needs_file=False, is_active=True,
        duration__lte=STT_MAX_SECONDS,
    ).order_by("created")


def apply_transcript(voice_id, text: str, gender: str) -> bool:
    """Record what was heard. Fills the description only if the owner has not."""
    text = text.strip()[:MAX_DESCRIPTION]
    voice = Voice.objects.filter(id=voice_id).first()
    if voice is None:
        return False
    Voice.objects.filter(id=voice_id).update(stt_done=True, stt_text=text, modified=timezone.now())
    # Songs and other uploaded files say nothing about who forwarded them.
    if gender and voice.speaker_id and voice.media_type == "voice":
        set_speaker_gender(voice.speaker_id, gender)
    return bool(text) and bool(Voice.objects.filter(id=voice_id, description="").update(description=text))


def mark_transcribed(voice_id) -> None:
    Voice.objects.filter(id=voice_id).update(stt_done=True)


def set_speaker_gender(speaker_id, gender: str) -> None:
    Speaker.objects.filter(id=speaker_id).update(gender=gender)


def by_file(owner_id: int, file_unique_id: str) -> Voice | None:
    return Voice.objects.select_related("speaker").filter(owner_id=owner_id, file_unique_id=file_unique_id).first()


def self_gender(owner_id: int) -> tuple[str, str]:
    """The owner's own gender if known, else a file id of their voice to judge by."""
    mine = Speaker.objects.filter(owner_id=owner_id, key=f"u:{owner_id}").first()
    if mine is None:
        return "", ""
    if mine.gender:
        return mine.gender, ""
    sample = mine.voices.filter(needs_file=False, media_type="voice").order_by("-created").first()
    return "", sample.file_id if sample else ""


def set_ai(owner_id: int, voice_id, file_id: str, voice_code: str, text: str) -> Voice | None:
    voice = owned_voice(owner_id, voice_id)
    if voice is None:
        return None
    voice.ai_file_id, voice.ai_voice, voice.ai_text = file_id, voice_code, text
    voice.save(update_fields=["ai_file_id", "ai_voice", "ai_text", "modified"])
    return voice


# ---------- reports ----------

class TooManyReports(Exception):
    pass


def create_report(owner_id: int, kind: str, comment: str, voice_id=None,
                  machine_text: str = "", ai_file_id: str = "") -> Report | None:
    """Snapshot what went wrong. With a voice id the details come from the owner's row."""
    since = timezone.now() - timedelta(days=1)
    if Report.objects.filter(owner_id=owner_id, created__gte=since).count() >= REPORTS_PER_DAY:
        raise TooManyReports
    fields = {"machine_text": machine_text, "ai_file_id": ai_file_id}
    if voice_id is not None:
        voice = owned_voice(owner_id, voice_id)
        if voice is None:
            return None
        fields = {
            "voice": voice, "owner_text": voice.description,
            "machine_text": voice.stt_text if kind == Report.STT else voice.ai_text,
            "file_id": "" if voice.needs_file else voice.file_id, "media_type": voice.media_type,
            "ai_file_id": voice.ai_file_id if kind == Report.TTS else "",
        }
    return Report.objects.create(owner_id=owner_id, kind=kind, comment=comment.strip()[:MAX_COMMENT], **fields)


def answer_report(report_id, status: str = "", reply: str = "") -> Report | None:
    report = Report.objects.select_related("owner").filter(id=report_id).first()
    if report is None:
        return None
    if status:
        report.status = status
    if reply:
        report.reply = reply.strip()[:MAX_COMMENT]
    report.save(update_fields=["status", "reply", "modified"])
    return report
