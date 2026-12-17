import secrets
import logging

from aiohttp import web
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from decouple import config

logger = logging.getLogger(__name__)

BOT_SECRET = config('TELEGRAM_BOT_SECRET')
MAX_MESSAGE_LENGTH = config('MAX_MESSAGE_LENGTH', cast=int)

def is_secret_valid(received):
    if not BOT_SECRET:
        return False
    return secrets.compare_digest(
        BOT_SECRET.encode('utf-8'),
        received.encode('utf-8')
    )

async def parse_payload(request):
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='Invalid JSON')

    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text='JSON object expected')

    telegram_id = data.get('telegram_id')
    message = data.get('message')

    if not isinstance(telegram_id, int) or isinstance(telegram_id, bool):
        raise web.HTTPBadRequest(text='telegram_id must be an integer')

    if not isinstance(message, str) or not message.strip():
        raise web.HTTPBadRequest(text='message must be a non-empty string')

    if len(message) > MAX_MESSAGE_LENGTH:
        raise web.HTTPBadRequest(text='message is too long')

    return telegram_id, message

async def send_notification_handler(request):
    bot: Bot = request.app['bot']

    if not is_secret_valid(request.headers.get('X-BOT-SECRET', '')):
        logger.warning('Noto\'g\'ri bot secret bilan so\'rov keldi')
        raise web.HTTPUnauthorized(text='Invalid bot secret')

    telegram_id, message = await parse_payload(request)

    try:
        await bot.send_message(chat_id=telegram_id, text=message)

    except TelegramForbiddenError:
        logger.warning('telegram_id=%s botni block qilgan', telegram_id)
        return web.json_response({'ok':False, 'detail':'Bot blocked by user'}, status=403)

    except TelegramBadRequest as error:
        logger.warning('telegram_id=%s uchun BadRequest: %s', telegram_id, error)
        return web.json_response({'ok':False, 'detail':'Telegram rejected the message'}, status=400)

    except TelegramAPIError:
        logger.exception('telegram_id=%s uchun Telegram xatosi', telegram_id)
        return web.json_response({'ok':False, 'detail':'Telegram message could not be sent'}, status=502)

    return web.json_response({'ok':True})

def create_app(bot: Bot):
    app = web.Application()
    app['bot'] = bot
    app.router.add_post('/notifications/send/', send_notification_handler)
    return app

    