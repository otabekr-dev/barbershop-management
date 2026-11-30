import time
import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone
from decouple import config

from apps.notifications.models import Notification
from apps.notifications.service import send_notification, SendResult

logger = logging.getLogger(__name__)

POLL_INTERVAL = config('POLL_INTERVAL', cast=int)
BATCH_SIZE = config('BATCH_SIZE', cast=int)
MAX_ATTEMPTS = config('MAX_ATTEMPTS', cast=int)
RETRY_DELAY_MINUTES = config('RETRY_DELAY_MINUTES', cast=int)

class Command(BaseCommand):
    help = 'PENDING notificationlarni doimiy tekshirib, Telegram botga yuboradi.'

    def handle(self, *args, **options):
        self.stdout.write('Worker started')
        try:
            while True:
                close_old_connections()
                try:
                    self.process_batch()
                except Exception:
                    logger.exception('Batch processing failed')

                time.sleep(POLL_INTERVAL)
        except KeyboardInterrupt:
            self.stdout.write('Worker Stopped')

    def process_batch(self):
        notifications = (
            Notification.objects.filter(
                status=Notification.Status.PENDING,
                scheduled_for__lte=timezone.now()
            ).select_related(
                'recipient', 'booking__customer', 'booking__service'
            ).order_by('scheduled_for')[:BATCH_SIZE]
        )

        for notification in notifications:
            try:
                self.process_one(notification)
            except Exception:
                logger.exception('Notification %s saqlashda xato', notification.pk)

    def process_one(self, notification):
        notification.attempts +=1

        try:
            result = send_notification(notification)
        except Exception:
            logger.exception('Notification %s yuborishda xato.', notification.pk)
            result = SendResult.FAIL

        if result == SendResult.OK:
            notification.status = Notification.Status.SENT
            notification.sent_at = timezone.now()

        elif result == SendResult.FAIL:
            notification.status = Notification.Status.FAILED

        else:
            if notification.attempts >= MAX_ATTEMPTS:
                notification.status = Notification.Status.FAILED
            else:
                delay = timedelta(minutes=notification.attempts * RETRY_DELAY_MINUTES)
                notification.scheduled_for = timezone.now() + delay

        notification.save(update_fields=['status', 'attempts', 'sent_at', 'scheduled_for'])
        self.stdout.write(
            f'Notification {notification.pk}: {notification.status} (attempts = {notification.attempts})'
        )