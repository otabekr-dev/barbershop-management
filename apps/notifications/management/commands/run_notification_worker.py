import time
import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.utils import timezone
from decouple import config

from apps.notifications.models import Notification
from apps.notifications.service import send_notification, SendResult

logger = logging.getLogger(__name__)

POLL_INTERVAL = config('POLL_INTERVAL', cast=int)
MAX_ATTEMPTS = config('MAX_ATTEMPTS', cast=int)
RETRY_DELAY_MINUTES = config('RETRY_DELAY_MINUTES', cast=int)

class Command(BaseCommand):
    help = 'PENDING notificationlarni doimiy tekshirib, Telegram botga yuboradi.'

    def handle(self, *args, **options):
        logger.info('Worker started')

        try:
            while True:
                try:
                    worked = self.process_one()
                except Exception:
                    logger.exception('process_one da xato, worker davom etadi')
                    worked = False

                if not worked:
                    time.sleep(POLL_INTERVAL)
        except KeyboardInterrupt:
            logger.info('Worker stopped')


    def process_one(self):
        close_old_connections()

        with transaction.atomic():
            notification = (
                Notification.objects.select_related(
                    'recipient', 'booking__customer', 'booking__service',
                    'booking__cancelled_by', 'booking__barber__user'
                ).select_for_update(skip_locked=True, of=('self', ))
                .filter(
                    status=Notification.Status.PENDING,
                    scheduled_for__lte=timezone.now(),
                )
                .order_by('scheduled_for', 'id')
                .first()
            )

            if notification is None:
                return False

            notification.attempts+=1

            try:
                result = send_notification(notification)
            except Exception:
                logger.exception('Notification %s ni yuborishda kutilmagan xato.', notification.pk)
                result = SendResult.RETRY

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

            notification.save(
                update_fields=['status', 'attempts', 'sent_at', 'scheduled_for']
            )

        logger.info(
            'Notification %s: %s (attempts = %s)',
            notification.pk, notification.status, notification.attempts
        )

        return True