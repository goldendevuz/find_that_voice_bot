"""Mini App: static files plus a small JSON API, served from the bot process."""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import web
from django.utils import translation

from bot.middlewares.db_user import _load_or_create, invalidate_user
from bot.utils import ai_voice, reports, speech
from bot.utils.cache import invalidate_inline_cache
from bot.utils.db import run_db
from voices import library
from voices.models import Report, Speaker

STATIC = Path(__file__).resolve().parent.parent / "webapp"
PAGE_SIZE = 40
# initData is a bearer credential; Telegram issues a fresh one on every launch.
INIT_DATA_TTL = timedelta(hours=24)
LANGUAGES = {"uz", "ru", "en"}
CONTENT_TYPES = {".oga": "audio/ogg", ".ogg": "audio/ogg", ".opus": "audio/ogg",
                 ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav"}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' https://telegram.org; "
        "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "img-src 'self' blob: data:; media-src blob:; connect-src 'self' blob:; "
        "base-uri 'none'; object-src 'none'; frame-ancestors https://web.telegram.org"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

BOT = web.AppKey("bot", Bot)


def error(status: int, code: str) -> web.Response:
    return web.json_response({"error": code}, status=status)


@web.middleware
async def headers(request, handler):
    response = await handler(request)
    response.headers.update(SECURITY_HEADERS)
    response.headers.setdefault("Cache-Control", "no-store" if request.path.startswith("/api/") else "no-cache")
    return response


@web.middleware
async def auth(request, handler):
    if not request.path.startswith("/api/"):
        return await handler(request)
    scheme, _, init_data = request.headers.get("Authorization", "").partition(" ")
    if scheme != "tma" or not init_data:
        return error(401, "unauthorized")
    try:
        data = safe_parse_webapp_init_data(request.app[BOT].token, init_data)
    except ValueError:
        return error(401, "unauthorized")
    if data.user is None or datetime.now(timezone.utc) - data.auth_date > INIT_DATA_TTL:
        return error(401, "expired")
    request["user"] = await run_db(_load_or_create, data.user.id, data.user.username, data.user.first_name)
    return await handler(request)


def speaker_json(speaker: Speaker | None) -> dict | None:
    if speaker is None:
        return None
    return {
        "id": str(speaker.id), "name": speaker.name, "username": speaker.username,
        "kind": speaker.kind, "bio": speaker.bio, "premium": speaker.is_premium,
        "lang": speaker.language_code,
        "tg_id": speaker.tg_id if speaker.tg_id and speaker.tg_id > 0 else None,
        "has_photo": bool(speaker.photo_file_id),
    }


def voice_json(voice) -> dict:
    return {
        "id": str(voice.id), "description": voice.description, "duration": voice.duration,
        "date": (voice.sent_at or voice.created).isoformat(), "media_type": voice.media_type,
        "is_public": voice.is_public, "is_archived": voice.is_archived,
        "needs_file": voice.needs_file, "uses": voice.usage_count,
        "use_ai": voice.uses_ai,
        "ai": {"voice": voice.ai_voice, "stale": voice.ai_text != voice.description.strip()}
        if voice.ai_file_id else None,
        "auto_text": bool(voice.stt_text),
        "speaker": speaker_json(voice.speaker),
    }


def _uuid(raw) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError, AttributeError):
        raise web.HTTPNotFound(text='{"error":"not_found"}', content_type="application/json")


async def _voice(request):
    voice = await run_db(library.owned_voice, request["user"].telegram_id, _uuid(request.match_info["id"]))
    if voice is None:
        raise web.HTTPNotFound(text='{"error":"not_found"}', content_type="application/json")
    return voice


async def me(request):
    user = request["user"]
    counts = await run_db(library.library_counts, user.telegram_id)
    speakers = await run_db(library.speakers_of, user.telegram_id)
    bot_user = await request.app[BOT].me()
    return web.json_response({
        "language": user.language, "counts": counts, "bot": bot_user.username,
        "speech": speech.enabled(),
        "speakers": [{**speaker_json(s), "total": s.total} for s in speakers],
    })


async def set_me(request):
    body = await _body(request)
    if body.get("language") not in LANGUAGES:
        return error(400, "invalid")
    user_id = request["user"].telegram_id
    await run_db(library.user_language, user_id, body["language"])
    await invalidate_user(user_id)
    return web.json_response({"ok": True})


async def _body(request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='{"error":"invalid"}', content_type="application/json")
    return body


async def voices(request):
    query = request.query
    which = query.get("filter", "all")
    offset = query.get("offset", "0")
    if which not in library.FILTERS or not offset.isdigit():
        return error(400, "invalid")
    speaker = _uuid(query["speaker"]) if query.get("speaker") else None
    items, total = await run_db(
        library.library_page, request["user"].telegram_id, which,
        query.get("q", "").strip()[:100], speaker, int(offset), PAGE_SIZE,
    )
    return web.json_response({"items": [voice_json(v) for v in items], "total": total})


async def _change(request, changes: dict):
    user_id = request["user"].telegram_id
    voice = await run_db(library.update_voice, user_id, _uuid(request.match_info["id"]), changes)
    if voice is None:
        return error(404, "not_found")
    await invalidate_inline_cache(user_id)
    return web.json_response(voice_json(voice))


async def patch_voice(request):
    body = await _body(request)
    types = {"description": str, "is_public": bool, "is_archived": bool, "speaker_name": str, "use_ai": bool}
    if not body or any(k not in types or type(v) is not types[k] for k, v in body.items()):
        return error(400, "invalid")
    if len(body.get("description", "")) > library.MAX_DESCRIPTION:
        return error(400, "too_long")
    if body.get("use_ai") and not (await _voice(request)).ai_file_id:
        return error(400, "no_ai")
    return await _change(request, body)


async def make_ai(request):
    body = await _body(request)
    code = body.get("voice", "")
    if code not in ("", ai_voice.FEMALE, ai_voice.MALE):
        return error(400, "invalid")
    voice = await _voice(request)
    user = request["user"]
    try:
        # The preview and its buttons go to the chat in the owner's language.
        with translation.override(user.language):
            voice = await ai_voice.create(request.app[BOT], user.telegram_id, voice, code)
    except ai_voice.NoText:
        return error(400, "no_text")
    except speech.Unavailable:
        return error(503, "speech_off")
    except TelegramAPIError:
        logging.warning("Could not deliver the AI voice to %s", user.telegram_id, exc_info=True)
        return error(502, "send_failed")
    await invalidate_inline_cache(user.telegram_id)
    return web.json_response(voice_json(voice))


async def report(request):
    body = await _body(request)
    kind, comment = body.get("kind"), body.get("comment", "")
    if kind not in (Report.STT, Report.TTS) or type(comment) is not str or len(comment) > library.MAX_COMMENT:
        return error(400, "invalid")
    voice = await _voice(request)
    try:
        await reports.submit(request.app[BOT], request["user"].telegram_id, kind, comment, voice_id=voice.id)
    except library.TooManyReports:
        return error(429, "too_many")
    return web.json_response({"ok": True})


async def delete_voice(request):
    return await _change(request, {"is_active": False})


async def restore_voice(request):
    return await _change(request, {"is_active": True})


async def _download(bot: Bot, file_id: str):
    try:
        info = await bot.get_file(file_id)
        data = await bot.download_file(info.file_path)
    except TelegramBadRequest as exc:
        return None, error(413 if "too big" in str(exc).lower() else 502, "file_unavailable")
    except (TelegramAPIError, OSError, TimeoutError):
        logging.warning("Telegram file download failed", exc_info=True)
        return None, error(502, "file_unavailable")
    suffix = Path(info.file_path).suffix.lower()
    return web.Response(
        body=data.read(), content_type=CONTENT_TYPES.get(suffix, "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=86400"},
    ), None


async def audio(request):
    voice = await _voice(request)
    which = request.query.get("variant", "")
    if which == "ai" and not voice.ai_file_id:
        return error(404, "not_found")
    file_id = {"ai": voice.ai_file_id, "original": voice.file_id}.get(which) or voice.chosen()[0]
    if voice.needs_file and file_id == voice.file_id:
        return error(409, "needs_file")
    response, failure = await _download(request.app[BOT], file_id)
    # ``is None``, never truthiness: this aiohttp treats an empty-state Response as false.
    return failure if response is None else response


async def photo(request):
    speaker_id = _uuid(request.match_info["id"])
    file_id = await run_db(
        lambda: Speaker.objects.filter(owner_id=request["user"].telegram_id, id=speaker_id)
        .values_list("photo_file_id", flat=True).first()
    )
    if not file_id:
        return error(404, "not_found")
    response, failure = await _download(request.app[BOT], file_id)
    if response is None:
        return failure
    response.content_type = "image/jpeg"
    return response


async def send_to_chat(request):
    voice = await _voice(request)
    if not voice.sendable:
        return error(409, "needs_file")
    bot, user_id = request.app[BOT], request["user"].telegram_id
    file_id, media_type = voice.chosen()
    send = bot.send_voice if media_type == "voice" else bot.send_audio
    try:
        await send(user_id, file_id, caption=voice.description or None)
    except TelegramAPIError:
        logging.warning("Could not send audio to %s", user_id, exc_info=True)
        return error(502, "send_failed")
    return web.json_response({"ok": True})


def make_app(bot: Bot) -> web.Application:
    app = web.Application(middlewares=[headers, auth], client_max_size=64 * 1024)
    app[BOT] = bot

    async def index(_request):
        return web.FileResponse(STATIC / "index.html")

    app.router.add_get("/", index)
    app.router.add_static("/static", STATIC / "static")
    app.router.add_get("/api/me", me)
    app.router.add_patch("/api/me", set_me)
    app.router.add_get("/api/voices", voices)
    app.router.add_patch("/api/voices/{id}", patch_voice)
    app.router.add_delete("/api/voices/{id}", delete_voice)
    app.router.add_post("/api/voices/{id}/restore", restore_voice)
    app.router.add_get("/api/voices/{id}/audio", audio)
    app.router.add_post("/api/voices/{id}/send", send_to_chat)
    app.router.add_post("/api/voices/{id}/ai", make_ai)
    app.router.add_post("/api/voices/{id}/report", report)
    app.router.add_get("/api/speakers/{id}/photo", photo)
    return app


async def start_web(bot: Bot, port: int) -> web.AppRunner:
    runner = web.AppRunner(make_app(bot), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logging.info("Mini App listening on :%s", port)
    return runner
