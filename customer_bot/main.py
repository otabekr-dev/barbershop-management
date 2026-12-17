import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp import web

from decouple import config

from customer_bot.api.notification import create_app
from customer_bot.handlers.start import router as start_router

logger = logging.getLogger(__name__)

CUSTOMERS_BOT_TOKEN = config('CUSTOMERS_BOT_TOKEN')
CUSTOMER_BOT_PORT = config('CUSTOMER_BOT_PORT', default=8081, cast=int)

TELEGRAM_TIMEOUT = 10

async def run_api(bot):
    app = create_app(bot)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(runner, host='127.0.0.1', port=CUSTOMER_BOT_PORT)
    await site.start()

    logger.info('Customer bot HTTP API started on port %s', CUSTOMER_BOT_PORT)

    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()

async def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s'
    )

    session = AiohttpSession(timeout=TELEGRAM_TIMEOUT)
    bot = Bot(CUSTOMERS_BOT_TOKEN, session=session)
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
        print('Customer bot stopped')