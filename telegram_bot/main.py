import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp import web
from decouple import config

from telegram_bot.api.notification import create_app
from telegram_bot.handlers.start import router as start_router

logger = logging.getLogger(__name__)

BOT_TOKEN = config('BOT_TOKEN')
BOT_TELEGRAM_TIMEOUT = config('BOT_TELEGRAM_TIMEOUT', cast=int)
BOT_API_PORT = config('BOT_API_PORT', cast=int)


async def run_api(bot):
    app = create_app(bot)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(
        runner,
        host='127.0.0.1',
        port=BOT_API_PORT
    )

    await site.start()

    logger.info('Bot HTTP API started on port %s', BOT_API_PORT)

    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )

    session = AiohttpSession(timeout=BOT_TELEGRAM_TIMEOUT)
    bot = Bot(BOT_TOKEN, session=session)
    dispatcher = Dispatcher()

    dispatcher.include_router(start_router)

    try:
        await asyncio.gather(
            dispatcher.start_polling(bot),
            run_api(bot)
        )
    finally:
        await bot.session.close()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info('Bot stopped')