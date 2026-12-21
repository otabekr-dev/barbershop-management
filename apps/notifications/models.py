from django.db import models
from django.conf import settings
from apps.bookings.models import Booking
from core.validators import validate_uzb_numbers

class TelegramLinkToken(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='telegram_link_tokens'
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Telegram link token: {self.user}"

class Notification(models.Model):

    class NotificationType(models.TextChoices):
        BOOKING_CREATED = 'BOOKING_CREATED', 'Booking created'
        BOOKING_CANCELLED = 'BOOKING_CANCELLED', 'Booking cancelled'
        BOOKING_CONFIRMED = 'BOOKING_CONFIRMED', 'Booking confirmed'
        BOOKING_REMINDER = 'BOOKING_REMINDER', 'Booking reminder'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        SENT = 'SENT', 'Sent'
        FAILED = 'FAILED', 'Failed'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class Bot(models.TextChoices):
        STAFF = 'STAFF', 'Staff bot'
        CUSTOMER = 'CUSTOMER', 'Customer bot'

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
        null=True,
        blank=True
    )
    bot = models.CharField(
        max_length=10,
        choices=Bot.choices,
        default=Bot.STAFF
    )
    booking = models.ForeignKey(
        Booking,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notifications'
    )
    notification_type = models.CharField(
        max_length=20,
        choices=NotificationType.choices
    )
    scheduled_for = models.DateTimeField()
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-scheduled_for']
        indexes = [models.Index(fields=['status', 'scheduled_for'])]

    def __str__(self):
        target = self.recipient if self.recipient_id else self.bot
        return f'{self.pk}.{self.notification_type} - {target}'

class BookingLinkToken(models.Model):
    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,         
        related_name='link_tokens'        
    )
    token_hash = models.CharField(unique=True, max_length=64)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Booking link token id:{self.id}'

class CustomerTelegram(models.Model):
    phone_number = models.CharField(unique=True, max_length=13, validators=[validate_uzb_numbers])
    telegram_id = models.PositiveBigIntegerField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Customer Telegram:{self.phone_number} - {self.telegram_id}'