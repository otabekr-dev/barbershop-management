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

from apps.bookings.models import Booking
from .models import TelegramLinkToken, Notification, BookingLinkToken, CustomerTelegram

User = get_user_model()

TELEGRAM_BOT_USERNAME = config('TELEGRAM_BOT_USERNAME')
TELEGRAM_BOT_SECRET = config('TELEGRAM_BOT_SECRET')
BOT_API_URL = config('BOT_API_URL')
CUSTOMER_BOT_USERNAME = config('CUSTOMER_BOT_USERNAME', default='')
CUSTOMER_BOT_API_URL = config('CUSTOMER_BOT_API_URL', default='')
LINK_TOKEN_HOURS = 24 
WORKER_CONNECT_TIMEOUT=config('WORKER_CONNECT_TIMEOUT', cast=int)
WORKER_READ_TIMEOUT=config('WORKER_READ_TIMEOUT', cast=int)
MAX_TEXT_LENGTH = 300
REMINDED_HOURS = config('REMINDED_HOURS', default=2, cast=int)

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

def create_notification(booking, notification_type, recipient=None, bot=Notification.Bot.STAFF):
    
    return Notification.objects.create(
        recipient=recipient,
        bot=bot,
        booking=booking,
        notification_type=notification_type,
        scheduled_for=timezone.now()
    )

def is_customer_linked(booking):
    phone = get_booking_phone(booking)
    if not phone:
        return False
    return CustomerTelegram.objects.filter(phone_number=phone)

def schedule_reminder(booking):
    """Bron vaqtidan REMINDED_HOURS oldin mijozga eslatma yozadi.
    Mijoz hali ulanmagan bo'lsa ham yoziladi: u eslatma vaqtigacha ulanib olishi mumkin."""

    remind_at = booking.start_at - timedelta(hours=REMINDED_HOURS)

    if remind_at <= timezone.now():
        return None

    return Notification.objects.create(
        recipient=None,
        bot=Notification.Bot.CUSTOMER,
        booking=booking,
        notification_type=Notification.NotificationType.BOOKING_REMINDER,
        schedule_reminder=remind_at
    )

def notify_customer_cancelled(booking):
    """Xodim bekor qilganda mijozga xabar yozadi.
    Mijoz o'zi bekor qilgan bo'lsa yoki ulanmagan bo'lsa yozmaydi."""

    if booking.customer_id is not None and booking.cancelled_by_id == booking.customer_id:
        return None

    if not is_customer_linked(booking):
        return None

    return Notification.objects.create(
        recipient=None,
        bot=Notification.Bot.CUSTOMER,
        booking=booking,
        notification_type=Notification.NotificationType.BOOKING_CANCELLED,
        scheduled_for=timezone.now()
    )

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

def build_customer_message(notification):
    booking = notification.booking
    service = notification.booking.service.name
    barber = notification.booking.barber.user.first_name
    time = timezone.localtime(booking.start_at).strftime('%Y-%m-%d %H:%M')

    if notification.notification_type == Notification.NotificationType.BOOKING_REMINDER:
        return (
            '⏰ Eslatma! Sizning broningiz yaqinlashmoqda.\n'
            f'Xizmat: {service}\n'
            f'Sartarosh: {barber}\n'
            f'Vaqt: {time}'
        )

    if notification.notification_type == Notification.NotificationType.BOOKING_CANCELLED:
        reason = (booking.cancelled_reason or '')[:MAX_TEXT_LENGTH] or 'Kor\'rsatilmagan'
        return (
            '❌ Broningiz bekor qilindi.\n'
            f'Xizmat:{service}\n'
            f'Sartarosh:{barber}\n'
            f'Vaqt:{time}\n'
            f'Sabab:{reason}'
        )

    return (
        f'Xizmat:{service}\n'
        f'Sartarosh:{barber}\n'
        f'Vaqt:{time}'
    )


def build_staff_message(notification):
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

def build_booking_message(notification):
    if notification.bot == Notification.Bot.CUSTOMER:
        return (build_customer_message(notification))
    return build_staff_message(notification)

def normalize_phone(phone):
    if not phone:
        return ''

    digits = ''

    for char in phone:
        if char.isdigit():
            digits+=char

    if not digits:
        return ''
    if len(digits) == 9:
        digits = '998' + digits

    result = '+' + digits

    if len(result) != 13 or not result.startswith('+998'):
        return ''
    return result

def get_booking_phone(booking):
    if booking.customer_id:
        return normalize_phone(booking.customer.phone_number)
    return normalize_phone(booking.guest_phone)

def get_target_telegram_id(notification):
    if notification.bot == Notification.Bot.CUSTOMER:
        phone = get_booking_phone(booking=notification.booking)
        if not phone:
            return None
        record = CustomerTelegram.objects.filter(phone_number=phone).first()
        if record is None:
            return None
        return record.telegram_id

    if notification.recipient_id is None:
        return None
    return notification.recipient.telegram_id

def get_bot_url(notification):
    if notification.bot == Notification.Bot.CUSTOMER:
        return CUSTOMER_BOT_API_URL
    return BOT_API_URL

def send_notification(notification):
    if notification.booking is None:
        logger.warning('Notification %s: booking yo\'q', notification.pk)
        return SendResult.FAIL
    
    if notification.notification_type == Notification.NotificationType.BOOKING_REMINDER:
        if notification.booking.status != Booking.StatusChoice.CONFIRMED:
            logger.warning('Notification %s: bron endi CONFIRMED emas, eslatma yuborilmadi', notification.pk)
            return SendResult.FAIL
        if notification.booking.start_at <= timezone.now():
            logger.warning('Notification %s: bron vaqti o\'tib ketgan, eslatma yuborilmadi', notification.pk)
            return SendResult.FAIL
    
    telegram_id = get_target_telegram_id(notification)
    if not telegram_id:
        logger.warning(
            'Notification %s (%s): telegram_id topilmadi',
            notification.pk, notification.bot
        )
        return SendResult.FAIL

    url = get_bot_url(notification)
    if not url:
        logger.error('Notification %s: %s bot URL .env da yo\'q', notification.pk, notification.bot)
        return SendResult.FAIL

    message = build_booking_message(notification)

    try:
        response = requests.post(
            url,
            json={'telegram_id': telegram_id, 'message': message},
            headers={'X-BOT-SECRET': TELEGRAM_BOT_SECRET},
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
        logger.error('Notification %s: bot secret mos kelmayapti, .env ni tekshir', notification.pk)
        return SendResult.FAIL

    logger.warning(
        'Notification %s: bot %s qaytardi: %s',
        notification.pk, response.status_code, body
    )

    if response.status_code in (400, 403):
        return SendResult.FAIL

    return SendResult.RETRY

def is_bot_secret_valid(received):

    if not TELEGRAM_BOT_SECRET:
        return False
    return secrets.compare_digest(
        TELEGRAM_BOT_SECRET.encode('utf-8'),
        received.encode('utf-8')
    )

def create_booking_linking_token(booking):
    phone = get_booking_phone(booking)

    if not phone:
        return None

    if CustomerTelegram.objects.filter(phone_number=phone).exists():
        return None

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()

    BookingLinkToken.objects.create(
        booking=booking,
        token_hash=token_hash,
        expires_at=timezone.now() + timedelta(hours=LINK_TOKEN_HOURS)
    )

    return f'https://t.me/{CUSTOMER_BOT_USERNAME}?start={raw_token}'

@transaction.atomic
def verify_booking_link_token(raw_token, telegram_id):
    token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()

    link_token = (
        BookingLinkToken.objects
        .select_for_update(of=('self',))
        .select_related('booking')
        .filter(token_hash=token_hash)
        .first()
    )

    if not link_token:
        raise ValidationError('Havola noto\'g\'ri yoki mavjud emas.')

    if link_token.used_at is not None:
        raise ValidationError('Bu havola allaqachon ishlatilgan.')

    if link_token.expires_at <= timezone.now():
        raise ValidationError('Havolaning amal qilish muddati tugagan.')

    phone = get_booking_phone(link_token.booking)
    if not phone:
        raise ValidationError('Bronda telefon raqami yo\'q.')

    existing = CustomerTelegram.objects.filter(phone_number=phone).first()

    if existing is not None and existing.telegram_id != telegram_id:
        raise ValidationError('Bu raqam boshqa Telegram akkauntiga ulangan.')

    if existing is None:
        if CustomerTelegram.objects.filter(telegram_id=telegram_id).exists():
            raise ValidationError('Bu Telegram akkaunti boshqa raqamga ulangan.')
        CustomerTelegram.objects.create(phone_number=phone, telegram_id=telegram_id)

    link_token.used_at = timezone.now()
    link_token.save(update_fields=['used_at'])

    return phone