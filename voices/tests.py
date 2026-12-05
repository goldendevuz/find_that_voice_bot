import asyncio
import hashlib
import hmac
import io
import json
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest import mock
from urllib.parse import urlencode

from aiogram.types import InlineQueryResultCachedAudio, InlineQueryResultCachedVoice
from aiohttp.test_utils import TestClient, TestServer
from asgiref.sync import async_to_sync, sync_to_async
from django.test import TransactionTestCase, override_settings

from bot import web
from bot.handlers import inline, save_voice
from bot.handlers import speech as speech_handlers
from bot.utils import ai_voice, reports, speech
from voices import library
from voices.models import BotUser, Report, Speaker, Voice

TOKEN = "123456:TEST-token"
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


async def same_thread_db(func, *args, **kwargs):
    # Keep ORM work on the test's own connection so the test database can be dropped.
    return await sync_to_async(func)(*args, **kwargs)


def person(i, first="Ali", last=None, username=None):
    return NS(id=i, first_name=first, last_name=last, username=username, language_code=None, is_premium=None)


def message(sender, forward=None, uid="u1", kind="voice", caption=None):
    media = NS(file_id=f"file-{uid}", file_unique_id=uid, duration=7)
    return NS(from_user=sender, forward_origin=forward, caption=caption, date=NOW,
              voice=media if kind == "voice" else None, audio=media if kind == "audio" else None)


def from_user(who):
    return NS(type="user", sender_user=who, date=NOW)


def init_data(user_id, age=0):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": user_id, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"Authorization": f"tma {urlencode(fields)}"}


@override_settings(CACHES=LOCMEM)
class LibraryTests(TransactionTestCase):
    def setUp(self):
        self.me = BotUser.objects.create(telegram_id=1, first_name="Me")
        self.other = BotUser.objects.create(telegram_id=2, first_name="Other")

    def save(self, msg, owner=1):
        return library.save_incoming(owner, library.incoming_of(msg), library.origin_of(msg))

    def test_forwarded_sender_profile_is_recorded(self):
        voice, status = self.save(message(person(1), from_user(person(9, "Vali", "Karimov", "vali"))))
        self.assertEqual((status, voice.description), (library.NEW, ""))
        self.assertEqual((voice.speaker.name, voice.speaker.username, voice.speaker.tg_id),
                         ("Vali Karimov", "vali", 9))
        hidden, _ = self.save(message(person(1), NS(type="hidden_user", sender_user_name="Sir", date=NOW), "u2"))
        self.assertEqual((hidden.speaker.kind, hidden.speaker.tg_id), (Speaker.HIDDEN, None))
        channel = NS(type="channel", chat=NS(id=-100, title="News", username=None), author_signature=None, date=NOW)
        self.assertEqual(self.save(message(person(1), channel, "u3"))[0].speaker.name, "News")
        mine, _ = self.save(message(person(1, "Me"), None, "u4"))
        self.assertEqual(mine.speaker.kind, Speaker.SELF)

    def test_resending_keeps_text_and_revives_lost(self):
        self.save(message(person(1), caption="salom"))
        self.assertEqual(self.save(message(person(1)))[1], library.EXISTS)
        Voice.objects.update(needs_file=True, file_id="dead")
        voice, status = self.save(message(person(1)))
        self.assertEqual((status, voice.description, voice.file_id, voice.needs_file),
                         (library.REVIVED, "salom", "file-u1", False))

    def test_inline_search_and_results(self):
        mine, _ = self.save(message(person(1), from_user(person(9, "Vali", username="vk")), kind="audio"))
        theirs, _ = self.save(message(person(2), uid="u2"), owner=2)
        Voice.objects.filter(id=theirs.id).update(is_public=True)
        self.assertEqual(library.inline_search(1, "", 0, 20), [mine])  # others' untitled stay hidden
        self.assertEqual(library.inline_search(1, "@vk", 0, 20), [mine])
        self.assertEqual(library.inline_search(1, f"#{mine.id}", 0, 20), [mine])
        self.assertEqual(library.inline_search(2, f"#{mine.id}", 0, 20), [])
        self.assertIsInstance(inline._build_result(mine, 1), InlineQueryResultCachedAudio)
        result = inline._build_result(Voice.objects.get(id=theirs.id), 2)
        self.assertIsInstance(result, InlineQueryResultCachedVoice)
        self.assertTrue(result.title)

    def test_burst_gets_one_summary(self):
        replies = []

        async def reply(text, **kwargs):
            replies.append(text)

        class State:
            async def clear(self): pass

        async def run():
            for uid in ("a", "b", "c"):
                msg = message(person(1), from_user(person(9, "Vali")), uid)
                msg.reply, msg.bot = reply, None
                await save_voice.handle_voice(msg, State(), self.me)
            await asyncio.sleep(0.3)

        with mock.patch.object(save_voice, "BATCH_QUIET_SECONDS", 0.05), \
             mock.patch.object(save_voice, "run_db", same_thread_db), \
             mock.patch.object(save_voice, "fetch_profile", mock.AsyncMock()):
            async_to_sync(run)()
        self.assertEqual((len(replies), Voice.objects.count()), (1, 3))
        self.assertIn("Vali (3)", replies[0])

    async def test_api_serves_audio_and_photo(self):
        voice, _ = await sync_to_async(self.save)(message(person(1)))
        await sync_to_async(Speaker.objects.filter(id=voice.speaker_id).update)(photo_file_id="p1")
        bot = mock.Mock(token=TOKEN)
        bot.get_file = mock.AsyncMock(return_value=NS(file_path="voice/a.oga"))
        bot.download_file = mock.AsyncMock(side_effect=lambda path: io.BytesIO(b"OggS"))
        with mock.patch.object(web, "run_db", same_thread_db):
            async with TestClient(TestServer(web.make_app(bot))) as client:
                for path, kind in ((f"/api/voices/{voice.id}/audio", "audio/ogg"),
                                   (f"/api/speakers/{voice.speaker_id}/photo", "image/jpeg")):
                    got = await client.get(path, headers=init_data(1))
                    self.assertEqual((got.status, got.content_type, await got.read()), (200, kind, b"OggS"))
                bot.get_file.side_effect = OSError()
                self.assertEqual((await client.get(f"/api/voices/{voice.id}/audio", headers=init_data(1))).status, 502)

    async def test_api_auth_and_isolation(self):
        voice, _ = await sync_to_async(self.save)(message(person(1)))
        bot = mock.Mock(token=TOKEN)
        bot.me = mock.AsyncMock(return_value=NS(username="bot"))
        with mock.patch.object(web, "run_db", same_thread_db):
            async with TestClient(TestServer(web.make_app(bot))) as client:
                self.assertEqual((await client.get("/api/me")).status, 401)
                self.assertEqual((await client.get("/api/me", headers={"Authorization": "tma hash=0"})).status, 401)
                self.assertEqual((await client.get("/api/me", headers=init_data(1, age=90000))).status, 401)
                listed = await (await client.get("/api/voices?filter=untitled", headers=init_data(1))).json()
                self.assertEqual(listed["total"], 1)
                self.assertNotIn("file_id", listed["items"][0])
                url = f"/api/voices/{voice.id}"
                self.assertEqual((await client.patch(url, json={"description": "x"}, headers=init_data(2))).status, 404)
                self.assertEqual((await client.get(f"{url}/audio", headers=init_data(2))).status, 404)
                self.assertEqual((await client.patch(url, json={"owner_id": 2}, headers=init_data(1))).status, 400)
                done = await client.patch(url, json={"description": "salom", "speaker_name": "Bobur"}, headers=init_data(1))
                self.assertEqual((await done.json())["speaker"]["name"], "Bobur")
                await client.delete(url, headers=init_data(1))
                me = await (await client.get("/api/me", headers=init_data(1))).json()
                self.assertEqual(me["counts"]["all"], 0)
                await client.post(f"{url}/restore", headers=init_data(1))
                me = await (await client.get("/api/me", headers=init_data(1))).json()
                self.assertEqual(me["counts"]["all"], 1)
                self.assertEqual((await client.get("/")).status, 200)


@override_settings(CACHES=LOCMEM)
class SpeechTests(TransactionTestCase):
    def setUp(self):
        self.me = BotUser.objects.create(telegram_id=1, first_name="Me")
        BotUser.objects.create(telegram_id=2, first_name="Other")

    def save(self, uid="u1", owner=1):
        msg = message(person(owner), from_user(person(9, "Vali")), uid)
        return library.save_incoming(owner, library.incoming_of(msg), library.origin_of(msg))[0]

    def test_transcript_never_overwrites_the_owners_text(self):
        empty, typed = self.save("a"), self.save("b")
        library.update_voice(1, typed.id, {"description": "my words"})
        self.assertEqual([v.id for v in library.untranscribed()], [empty.id])
        self.assertTrue(library.apply_transcript(empty.id, "heard", "m"))
        self.assertFalse(library.apply_transcript(typed.id, "heard", ""))
        empty.refresh_from_db()
        typed.refresh_from_db()
        self.assertEqual((empty.description, empty.stt_text, empty.speaker.gender), ("heard", "heard", "m"))
        self.assertEqual((typed.description, typed.stt_text), ("my words", "heard"))
        self.assertFalse(library.untranscribed().exists())

    def test_ai_voice_waits_for_the_owner(self):
        voice = self.save()
        library.update_voice(1, voice.id, {"description": "salom"})
        library.set_speaker_gender(voice.speaker_id, "m")
        self.assertFalse(library.update_voice(1, voice.id, {"use_ai": True}).uses_ai)  # nothing made yet
        bot = mock.Mock()
        bot.send_voice = mock.AsyncMock(return_value=NS(voice=NS(file_id="AI")))
        synthesize = mock.AsyncMock(return_value=(b"OggS", 2))

        def make():
            owned = library.owned_voice(1, voice.id)
            with mock.patch.object(ai_voice, "run_db", same_thread_db), \
                 mock.patch.object(speech, "synthesize", synthesize):
                return async_to_sync(ai_voice.create)(bot, 1, owned)

        made = make()
        synthesize.assert_awaited_with("salom", "m1")
        self.assertEqual((made.ai_file_id, made.use_ai, made.chosen()), ("AI", False, ("file-u1", "voice")))
        self.assertEqual(library.update_voice(1, voice.id, {"use_ai": True}).chosen(), ("AI", "voice"))
        self.assertTrue(make().use_ai)  # a remake keeps the choice
        self.assertFalse(library.update_voice(1, voice.id, {"use_ai": False}).uses_ai)
        # A lost original stays findable only through an AI voice the owner picked.
        Voice.objects.filter(id=voice.id).update(needs_file=True)
        self.assertEqual(library.inline_search(1, "salom", 0, 10), [])
        library.update_voice(1, voice.id, {"use_ai": True})
        self.assertEqual([v.id for v in library.inline_search(1, "salom", 0, 10)], [voice.id])

    async def test_reports_reach_admins_and_stay_private(self):
        voice = await sync_to_async(self.save)()
        bot = mock.Mock(token=TOKEN)
        bot.send_message, bot.send_voice = mock.AsyncMock(), mock.AsyncMock()
        url = f"/api/voices/{voice.id}"
        with mock.patch.object(web, "run_db", same_thread_db), \
             mock.patch.object(reports, "run_db", same_thread_db), \
             mock.patch.object(library, "REPORTS_PER_DAY", 1), \
             mock.patch.dict(os.environ, {"ADMINS": "77"}):
            async with TestClient(TestServer(web.make_app(bot))) as client:
                for path in ("/report", "/ai"):
                    stranger = await client.post(url + path, json={"kind": "stt"}, headers=init_data(2))
                    self.assertEqual(stranger.status, 404, path)
                early = await client.patch(url, json={"use_ai": True}, headers=init_data(1))
                self.assertEqual((early.status, (await early.json())["error"]), (400, "no_ai"))
                body = {"kind": "stt", "comment": "<b>wrong</b>"}
                self.assertEqual((await client.post(url + "/report", json=body, headers=init_data(1))).status, 200)
                self.assertEqual((await client.post(url + "/report", json=body, headers=init_data(1))).status, 429)
            self.assertEqual(bot.send_message.await_args.args[0], 77)
            self.assertIn("&lt;b&gt;wrong", bot.send_message.await_args.args[1])
            saved = await sync_to_async(Report.objects.get)()
            self.assertEqual((saved.status, saved.file_id), (Report.OPEN, "file-u1"))
            press = NS(data=f"rpt:{saved.id}:resolved", from_user=NS(id=1), answer=mock.AsyncMock(),
                       bot=bot, message=None)
            with mock.patch.object(speech_handlers, "run_db", same_thread_db):
                await speech_handlers.report_decide(press)  # not an admin
                await sync_to_async(saved.refresh_from_db)()
                self.assertEqual(saved.status, Report.OPEN)
                press.from_user = NS(id=77)
                await speech_handlers.report_decide(press)
            await sync_to_async(saved.refresh_from_db)()
            self.assertEqual((saved.status, bot.send_message.await_args.args[0]), (Report.RESOLVED, 1))
