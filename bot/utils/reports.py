"""Mistake reports: from an owner to the admins, and the answer back."""

import html
import logging
import os

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.utils import translation
from django.utils.translation import gettext

from bot.utils.db import run_db
from voices import library
from voices.models import BotUser, Report

# Marks the admin message a reply belongs to.
TAG = "#R"


def admin_ids() -> set[int]:
    return {int(p) for p in os.getenv("ADMINS", "").replace(" ", "").split(",") if p.isdigit()}


def _admin_text(report: Report, owner: BotUser) -> str:
    who = f"@{owner.username}" if owner.username else owner.first_name or "?"
    kind = gettext("Speech to text") if report.kind == Report.STT else gettext("Text to speech")
    lines = [f"🚩 <b>{kind}</b>", f"👤 {html.escape(who)} (<code>{owner.telegram_id}</code>)"]
    for label, value in ((gettext("Comment"), report.comment),
                         (gettext("The machine produced"), report.machine_text),
                         (gettext("Owner's text"), report.owner_text)):
        if value:
            lines.append(f"\n<b>{label}:</b>\n{html.escape(value[:900])}")
    lines.append("\n" + gettext("Reply to this message to answer the owner."))
    lines.append(f"{TAG}:{report.id}")
    return "\n".join(lines)


async def notify_admins(bot: Bot, report: Report) -> None:
    owner = await run_db(lambda: BotUser.objects.get(telegram_id=report.owner_id))
    for admin in admin_ids():
        language = await run_db(
            lambda: BotUser.objects.filter(telegram_id=admin).values_list("language", flat=True).first()
        )
        with translation.override(language or "uz"):
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=gettext("✅ Resolved"), callback_data=f"rpt:{report.id}:resolved"),
                InlineKeyboardButton(text=gettext("✖️ Declined"), callback_data=f"rpt:{report.id}:declined"),
            ]])
            try:
                await bot.send_message(admin, _admin_text(report, owner), parse_mode="HTML", reply_markup=keyboard)
                if report.file_id:
                    send = bot.send_voice if report.media_type == "voice" else bot.send_audio
                    await send(admin, report.file_id, caption=gettext("Original"))
                if report.ai_file_id:
                    await bot.send_voice(admin, report.ai_file_id, caption=gettext("AI voice"))
            except TelegramAPIError:
                # The report is stored either way and shows up in the Django admin.
                logging.warning("Could not deliver report %s to admin %s", report.id, admin, exc_info=True)


async def submit(bot: Bot, owner_id: int, kind: str, comment: str, **details) -> Report | None:
    report = await run_db(library.create_report, owner_id, kind, comment, **details)
    if report is not None:
        await notify_admins(bot, report)
    return report


async def tell_owner(bot: Bot, report: Report, status: str = "", reply: str = "") -> None:
    with translation.override(report.owner.language):
        if reply:
            text = gettext("💬 About your report, our team says:\n%(reply)s") % {"reply": reply}
        elif status == Report.RESOLVED:
            text = gettext("✅ Your report has been resolved. Thank you.")
        else:
            text = gettext("We looked into your report and will not change anything this time. Thank you.")
        await bot.send_message(report.owner.telegram_id, text)
