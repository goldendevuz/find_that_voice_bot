import asyncio
import logging
import os
import django

# Setup Django environment before importing models
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import MenuButtonWebApp, WebAppInfo

from bot.handlers import save_voice, inline, lang, editor, speech
from bot.middlewares.db_user import DbUserMiddleware
from bot.utils import transcriber
from bot.utils.webapp import WEBAPP_URL
from bot.web import start_web

# aiogram waits 60s per request by default. An inline query is dead long before
# that, so a stalled answerInlineQuery just holds the slot; fail fast instead.
REQUEST_TIMEOUT = float(os.getenv("TELEGRAM_REQUEST_TIMEOUT", "20"))
# Longer long-poll means far fewer getUpdates round trips. aiogram allows the
# request itself session.timeout + this, so polling is unaffected by the above.
POLLING_TIMEOUT = int(os.getenv("TELEGRAM_POLLING_TIMEOUT", "30"))

async def main():
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    )
    
    bot_token = os.getenv("BOT_TOKEN")
    if not bot_token or bot_token == "your_bot_token_here":
        logging.error("BOT_TOKEN is not set!")
        return

    bot = Bot(token=bot_token, session=AiohttpSession(timeout=REQUEST_TIMEOUT))
    dp = Dispatcher(storage=MemoryStorage())

    # Middlewares
    dp.update.middleware(DbUserMiddleware())

    # Routers
    # First, so /say and report replies are not taken as a new description.
    dp.include_router(speech.router)
    dp.include_router(save_voice.router)
    dp.include_router(inline.router)
    dp.include_router(lang.router)
    dp.include_router(editor.router)

    web_runner = await start_web(bot, int(os.getenv("WEB_PORT", "8080")))
    if WEBAPP_URL.startswith("https://"):
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Kutubxona", web_app=WebAppInfo(url=WEBAPP_URL))
            )
        except Exception:
            # Cosmetic; a flaky Telegram call must not stop the bot from polling.
            logging.warning("Could not set the menu button", exc_info=True)

    worker = await transcriber.start(bot)

    logging.info("Starting bot...")
    try:
        await dp.start_polling(bot, polling_timeout=POLLING_TIMEOUT)
    finally:
        if worker:
            worker.cancel()
        await web_runner.cleanup()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Bot stopped.")
