import secrets
import hashlib
import requests
import logging

from datetime import timedelta
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.db import transaction, models
from decouple import config
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import TelegramLinkToken, Notification

User = get_user_model()

TELEGRAM_BOT_USERNAME = config('TELEGRAM_BOT_USERNAME')
TELEGRAM_BOT_SECRET = config('TELEGRAM_BOT_SECRET')
BOT_API_URL = config('BOT_API_URL')
WORKER_CONNECT_TIMEOUT=config('WORKER_CONNECT_TIMEOUT', cast=int)
WORKER_READ_TIMEOUT=config('WORKER_READ_TIMEOUT', cast=int)
MAX_TEXT_LENGTH = 300

logger = logging.getLogger(__name__)

class SendResult(models.TextChoices):
    OK = 'OK', 'Ok'
    RETRY = 'RETRY', 'Retry'
    FAIL = 'FAIL', 'Fail'

@transaction.atomic
def create_telegram_link_token(user):
    if user.role not in [
        User.Roles.ADMIN,
        User.Roles.BARBER,
        User.Roles.MANAGER
    ]:
        raise PermissionDenied(
            'Telegram akkauntini faqat administrator, filial menejeri va sartaroshlar bog\'lashi mumkin.'
        )

    if user.telegram_id:
        raise ValidationError(
            'Telegram akkauntingiz allaqachon bog\'langan.'
        )

    TelegramLinkToken.objects.filter(
        user=user,
        used_at__isnull=True
    ).delete()

    raw_token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        raw_token.encode('utf-8')
    ).hexdigest()

    expires_at = timezone.now() + timedelta(minutes=5)

    TelegramLinkToken.objects.create(
        user=user,
        token_hash=token_hash,
        expires_at=expires_at
    )

    bot_link = (
        f'https://t.me/{TELEGRAM_BOT_USERNAME}?start={raw_token}'
    )

    return {
        'token': raw_token,
        'bot_link': bot_link,
        'expires_at': expires_at
    }


@transaction.atomic
def verify_telegram_link_token(raw_token, telegram_id):
    token_hash = hashlib.sha256(
        raw_token.encode('utf-8')
    ).hexdigest()

    link_token = (
        TelegramLinkToken.objects
        .select_for_update()
        .select_related('user')
        .filter(token_hash=token_hash)
        .first()
    )

    if not link_token:
        raise ValidationError('Token noto\'g\'ri yoki mavjud emas.')

    if link_token.used_at is not None:
        raise ValidationError('Bu token allaqachon ishlatilgan.')

    if link_token.expires_at <= timezone.now():
        raise ValidationError('Tokenning amal qilish muddati tugagan.')

    user = link_token.user

    if user.role not in [
        User.Roles.ADMIN,
        User.Roles.MANAGER,
        User.Roles.BARBER
    ]:
        raise PermissionDenied(
            'Bu akkauntni Telegram bilan bog\'lashga ruxsat yo\'q.'
        )

    if user.telegram_id is not None:
        raise ValidationError(
            'Telegram akkauntingiz allaqachon bog\'langan.'
        )

    if User.objects.filter(telegram_id=telegram_id).exists():
        raise ValidationError(
            'Bu Telegram akkaunti boshqa foydalanuvchiga bog\'langan.'
        )

    user.telegram_id = telegram_id
    user.save(update_fields=['telegram_id', 'updated_at'])

    link_token.used_at = timezone.now()
    link_token.save(update_fields=['used_at'])

    return user

def create_notification(booking, notification_type, recipient):
    notification = Notification.objects.create(
        recipient=recipient,
        booking=booking,
        notification_type=notification_type,
        scheduled_for=timezone.now()
    )

    return notification

def get_canceller_label(booking):
    user = booking.cancelled_by

    if user is None:
        return 'Tizim'

    roles = User.Roles

    role_names = {
        roles.CUSTOMER: 'Mijoz',
        roles.MANAGER: 'Manager',
        roles.ADMIN: 'Admin',
        roles.BARBER: 'Barber',
    }

    role_name = role_names.get(user.role, str(user.role))

    if user.role == roles.CUSTOMER:
        return role_name

    full_name = f'{user.first_name} {getattr(user, "last_name", "")}'.strip()

    if full_name:
        return f'{role_name} ({full_name})'
    return role_name

def build_booking_message(notification):
    booking = notification.booking

    if booking.customer:
        customer = booking.customer.first_name
        phone_number = booking.customer.phone_number
    else:
        customer = booking.guest_name
        phone_number = booking.guest_phone

    service = booking.service.name
    time = timezone.localtime(booking.start_at).strftime('%Y-%m-%d %H:%M')

    if notification.notification_type == Notification.NotificationType.BOOKING_CREATED:
        message = (
            '🆕 Yangi bron\n'
            f'Mijoz: {customer}\n'
            f'Telefon: {phone_number}\n'
            f'Xizmat: {service}\n'
            f'Vaqt: {time}'
        )

    elif notification.notification_type == Notification.NotificationType.BOOKING_CANCELLED:
        reason = (booking.cancelled_reason or '')[:MAX_TEXT_LENGTH] or "Ko'rsatilmagan"
        canceller = get_canceller_label(booking)

        message = (
            '❌ Bron bekor qilindi!\n'
            f'Mijoz: {customer}\n'
            f'Telefon: {phone_number}\n'
            f'Xizmat: {service}\n'
            f'Vaqt: {time}\n'
            f'Bekor qilgan: {canceller}\n'
            f'Sabab: {reason}'
        )

    else:
        message = (
            f'Mijoz: {customer}\n'
            f'Telefon: {phone_number}\n'
            f'Xizmat: {service}\n'
            f'Vaqt: {time}'
        )

    if booking.note:
        message += f'\nIzoh: {booking.note[:MAX_TEXT_LENGTH]}'

    return message

def send_notification(notification):
    if notification.booking is None:
        logger.warning('Notification %s: booking yo\'q', notification.pk)
        return SendResult.FAIL

    telegram_id = notification.recipient.telegram_id
    if not telegram_id:
        logger.warning(
            'Notification %s: recipient %s da telegram_id mavjud emas',
            notification.pk, notification.recipient_id
        )
        return SendResult.FAIL

    message = build_booking_message(notification)
    secret = TELEGRAM_BOT_SECRET

    try:
        response = requests.post(
            BOT_API_URL,
            json={'telegram_id':telegram_id, 'message':message},
            headers={'X-BOT-SECRET': secret},
            timeout=(WORKER_CONNECT_TIMEOUT, WORKER_READ_TIMEOUT)
        )
    except requests.ConnectTimeout:
        logger.warning('Notification %s: botga ulanib bo\'lmadi (connect timeout)', notification.pk)
        return SendResult.RETRY
    except requests.ReadTimeout:
        logger.warning(
            'Notification %s: bot javobi kelmadi (read timeout), xabar yetib borgan bo\'lishi mumkin',
            notification.pk
        )
        return SendResult.RETRY
    except requests.RequestException as error:
        logger.warning('Notification %s: tarmoq xatosi: %s', notification.pk, error)
        return SendResult.RETRY

    if response.status_code == 200:
        return SendResult.OK

    body = response.text[:200]

    if response.status_code == 401:
        logger.warning(
            'Notification %s: bot secret kaliti mos emas. .env ni tekshir', notification.pk
        )
        return SendResult.FAIL

    if response.status_code in (400, 403):
        logger.warning(
            'Notification %s: bot %s qaytardi: %s',
            notification.pk, response.status_code, body
        )
        return SendResult.FAIL

    logger.warning(
        'Notification %s: bot %s qaytardi: %s',
        notification.pk, response.status_code, body
    )

    return SendResult.RETRY