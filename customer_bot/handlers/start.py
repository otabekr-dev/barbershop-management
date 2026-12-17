import asyncio
import logging

import aiohttp
from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import Message
from decouple import config

logger = logging.getLogger(__name__)

router = Router()

BOT_SECRET = config('TELEGRAM_BOT_SECRET')
VERIFY_URL = config('DJANGO_CUSTOMER_VERIFY_URL')

def extract_error(data):

    if isinstance(data, dict):
        detail = data.get('detail')
        if detail:
            return str(detail)
        parts = []
        for value in data.values():
            parts.append(str(value))
        return '; '.join(parts)

    if isinstance(data, list):
        parts = []
        for item in data:
            parts.append(str(item))
        return '; '.join(parts)

    return 'Noma\'lum xatolik'

@router.message(CommandStart())
async def start_handler(message: Message, command: CommandObject):
    token = command.args

    if not token:
        await message.answer(
            'Assalomu alaykum! 👋\n'
            'Bron eslatmalarini olish uchun bron qilgandan keyin '
            'chiqqan havola orqali kiring.'
        )
        return

    headers = {'X-BOT-SECRET':BOT_SECRET}
    payload = {'token':token, 'telegram_id':message.from_user.id}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                VERIFY_URL,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10)
            ) as response:

                if response.status in (200, 201):
                    await message.answer(
                        '✅ Ulandi! Bronlaringiz haqida eslatma shu yerga keladi.'
                    )
                    return

                if response.status == 400:
                    try:
                        data = await response.json()
                    except (aiohttp.ContentTypeError, ValueError):
                        data = None
                    await message.answer(f'Ulab bo\'lmadi:{extract_error(data)}')
                    return

                if response.status == 401:
                    logger.error('Django bot secretni qabul qilmadi .env ni tekshir')
                    await message.answer(
                        'Botda sozlama xatosi bor. Barbershop administratoriga xabar bering.'
                    )
                    return

                logger.error('Verify kutilmagan status qaytardi: %s', response.status)
                await message.answer(
                    'Server vaqtincha ishlamayapti, keyinroq qayta urinib ko\'ring.'
                )

    except (aiohttp.ClientError, asyncio.TimeoutError):
        logger.exception('Django verify so\'rovi muvaffaqiyatsiz')
        await message.answer(
            'Server bilan bog\'lanib bo\'lmadi, keyinroq qayta urinib ko\'ring.'
        )