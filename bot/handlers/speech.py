"""/say, choosing between the original and the AI voice, and mistake reports."""

import logging
import re
import uuid

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from django.utils.translation import gettext

from bot.utils import ai_voice, reports, speech
from bot.utils.cache import invalidate_inline_cache
from bot.utils.db import run_db
from voices import library
from voices.models import BotUser, Report

router = Router()

TAGGED = re.compile(rf"{reports.TAG}:([0-9a-f-]{{36}})")


class ReportStates(StatesGroup):
    waiting_for_comment = State()


def _uuid(raw: str):
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


async def _owned(callback: types.CallbackQuery, owner_id: int, raw: str):
    """The buttons travel with forwarded messages, so check who presses them."""
    voice_id = _uuid(raw)
    voice = voice_id and await run_db(library.owned_voice, owner_id, voice_id)
    if not voice:
        await callback.answer(gettext("⚠️ This voice is not yours."), show_alert=True)
    return voice


async def _speech_failed(send) -> None:
    await send(gettext("The speech service is busy or off. Try again a bit later."))


# ---------- text to speech ----------

def _say_keyboard(code: str) -> InlineKeyboardMarkup:
    swap = ai_voice.other(code)
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=ai_voice.voice_label(swap), callback_data=f"say:{swap}")],
        [InlineKeyboardButton(text=gettext("🚩 Report a mistake"), callback_data="rep:say")],
    ])


async def _speak(bot: Bot, source: types.Message, text: str, code: str) -> None:
    """Answer ``source`` with its text read aloud; replying keeps the text findable."""
    try:
        audio, seconds = await speech.synthesize(text, code)
    except speech.Unavailable:
        await _speech_failed(source.reply)
        return
    await bot.send_voice(
        source.chat.id, BufferedInputFile(audio, "ai.ogg"), duration=seconds,
        reply_to_message_id=source.message_id, reply_markup=_say_keyboard(code),
    )


def _said_text(message: types.Message) -> str:
    """The text a /say message asked for."""
    own = (message.text or "").partition(" ")[2].strip()
    if own:
        return own
    replied = message.reply_to_message
    return (replied.text or "").strip() if replied else ""


@router.message(Command("say"))
async def say(message: types.Message, command: CommandObject, state: FSMContext, db_user: BotUser):
    await state.clear()
    if not speech.enabled():
        await _speech_failed(message.reply)
        return
    replied = message.reply_to_message
    if replied and (replied.voice or replied.audio):
        if replied.from_user and replied.from_user.id == message.bot.id:
            # Our own message: it is not a recording by this user, so only look it up.
            media = replied.voice or replied.audio
            voice = await run_db(library.by_file, db_user.telegram_id, media.file_unique_id)
            if voice is None:
                await message.reply(gettext("Reply to your own audio, not to the AI voice."))
                return
        else:
            voice, _ = await run_db(
                library.save_incoming, db_user.telegram_id, library.incoming_of(replied), library.origin_of(replied)
            )
        if command.args:
            voice = await run_db(
                library.update_voice, db_user.telegram_id, voice.id, {"description": command.args}
            )
        voice = await run_db(library.owned_voice, db_user.telegram_id, voice.id)
        await message.bot.send_chat_action(message.chat.id, "record_voice")
        try:
            await ai_voice.create(message.bot, db_user.telegram_id, voice)
        except ai_voice.NoText:
            await message.reply(gettext("This audio has no text yet. Send: /say the text, as a reply to it."))
        except speech.Unavailable:
            await _speech_failed(message.reply)
        await invalidate_inline_cache(db_user.telegram_id)
        return
    text = _said_text(message)
    if not text or len(text) > library.MAX_DESCRIPTION:
        await message.reply(gettext("Send /say and the text (up to 1000 characters), or reply to a message with /say."))
        return
    await message.bot.send_chat_action(message.chat.id, "record_voice")
    await _speak(message.bot, message, text, await ai_voice.match_owner(message.bot, db_user.telegram_id))


@router.callback_query(F.data.in_({"say:f1", "say:m1"}))
async def say_again(callback: types.CallbackQuery):
    source = getattr(callback.message, "reply_to_message", None)
    text = _said_text(source) if source else ""
    await callback.answer()
    if text and source.from_user.id == callback.from_user.id:
        await _speak(callback.bot, source, text, callback.data.split(":")[1])


@router.callback_query(F.data.startswith("ai:"))
async def choose_version(callback: types.CallbackQuery, db_user: BotUser):
    _, raw, ai = callback.data.split(":")
    voice = await _owned(callback, db_user.telegram_id, raw)
    if not voice:
        return
    before = voice.uses_ai
    voice = await run_db(library.update_voice, db_user.telegram_id, voice.id, {"use_ai": ai == "1"})
    await invalidate_inline_cache(db_user.telegram_id)
    await callback.answer(gettext("The AI voice will be used.") if voice.uses_ai else gettext("The original will be used."))
    if callback.message and before != voice.uses_ai:
        await callback.message.edit_reply_markup(reply_markup=ai_voice.choice_keyboard(voice))


@router.callback_query(F.data.startswith("mk:"))
async def remake(callback: types.CallbackQuery, db_user: BotUser):
    _, raw, code = callback.data.split(":")
    voice = await _owned(callback, db_user.telegram_id, raw)
    if not voice or code not in (ai_voice.FEMALE, ai_voice.MALE):
        return
    await callback.answer(gettext("Making it…"))
    try:
        await ai_voice.create(callback.bot, db_user.telegram_id, voice, code)
    except ai_voice.NoText:
        await callback.bot.send_message(db_user.telegram_id, gettext("Add text to this audio first."))
    except speech.Unavailable:
        await callback.bot.send_message(db_user.telegram_id, gettext("The speech service is busy or off. Try again a bit later."))
    await invalidate_inline_cache(db_user.telegram_id)


# ---------- reports ----------

def _comment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=gettext("Send without a comment"), callback_data="repsend"),
        InlineKeyboardButton(text=gettext("Cancel"), callback_data="repcancel"),
    ]])


@router.callback_query(F.data.startswith("rep:"))
async def report_start(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    if callback.data == "rep:say":
        message = callback.message
        source = getattr(message, "reply_to_message", None)
        if not source or source.from_user.id != callback.from_user.id or not message.voice:
            await callback.answer()
            return
        details = {"kind": Report.TTS, "machine_text": _said_text(source), "ai_file_id": message.voice.file_id}
    else:
        _, kind, raw = callback.data.split(":")
        voice = await _owned(callback, db_user.telegram_id, raw)
        if not voice or kind not in (Report.STT, Report.TTS):
            return
        details = {"kind": kind, "voice_id": str(voice.id)}
    await state.set_state(ReportStates.waiting_for_comment)
    await state.set_data({"report": details})
    await callback.bot.send_message(
        callback.from_user.id,
        gettext("🚩 What is wrong? Describe it in one message.\nThe audio and its text will be sent to our team."),
        reply_markup=_comment_keyboard(),
    )
    await callback.answer()


async def _file_report(bot: Bot, owner_id: int, state: FSMContext, comment: str) -> str:
    details = (await state.get_data()).get("report")
    await state.clear()
    if not details:
        return gettext("Cancelled")
    try:
        report = await reports.submit(bot, owner_id, details.pop("kind"), comment, **details)
    except library.TooManyReports:
        return gettext("That is enough reports for today. Thank you.")
    return gettext("✅ Report sent. Our team will look at it.") if report else gettext("Cancelled")


@router.message(ReportStates.waiting_for_comment, F.text, ~F.text.startswith("/"))
async def report_comment(message: types.Message, state: FSMContext, db_user: BotUser):
    await message.reply(await _file_report(message.bot, db_user.telegram_id, state, message.text))


@router.callback_query(ReportStates.waiting_for_comment, F.data.in_({"repsend", "repcancel"}))
async def report_finish(callback: types.CallbackQuery, state: FSMContext, db_user: BotUser):
    if callback.data == "repcancel":
        await state.clear()
        text = gettext("Cancelled")
    else:
        text = await _file_report(callback.bot, db_user.telegram_id, state, "")
    await callback.answer()
    await callback.message.edit_text(text)


@router.callback_query(F.data.startswith("rpt:"))
async def report_decide(callback: types.CallbackQuery):
    _, raw, status = callback.data.split(":")
    report_id = _uuid(raw)
    if callback.from_user.id not in reports.admin_ids() or not report_id or status not in (Report.RESOLVED, Report.DECLINED):
        await callback.answer()
        return
    report = await run_db(library.answer_report, report_id, status)
    if report is None:
        await callback.answer()
        return
    try:
        await reports.tell_owner(callback.bot, report, status=status)
    except TelegramAPIError:
        logging.warning("Could not tell the owner about report %s", report_id, exc_info=True)
    await callback.answer(gettext("Saved"))
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)


def _from_admin_reply(message: types.Message):
    """Filter: an admin answering a report message from this bot."""
    replied = message.reply_to_message
    if not replied or not replied.text or message.from_user.id not in reports.admin_ids():
        return False
    if not replied.from_user or replied.from_user.id != message.bot.id:
        return False
    found = TAGGED.search(replied.text)
    return {"report_id": _uuid(found.group(1))} if found else False


@router.message(F.text, ~F.text.startswith("/"), _from_admin_reply)
async def report_reply(message: types.Message, report_id):
    report = report_id and await run_db(library.answer_report, report_id, "", message.text)
    if not report:
        return
    try:
        await reports.tell_owner(message.bot, report, reply=report.reply)
    except TelegramAPIError:
        await message.reply(gettext("Could not deliver the answer."))
        return
    await message.reply(gettext("Delivered to the owner."))
