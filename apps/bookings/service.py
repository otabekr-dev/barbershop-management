from datetime import datetime, timedelta
from django.utils import timezone
from apps.barbers.models import BarberService, WorkSchedule, TimeOff, Barber
from .models import Booking
from decouple import config
from django.db import transaction, IntegrityError
from rest_framework.exceptions import ValidationError

from apps.notifications.service import create_notification, schedule_reminder, notify_customer_cancelled
from apps.notifications.models import Notification


STEP_MINUTES = config('STEP_MINUTES', cast=int)
MIN_BOOKING_ADVANCE = timedelta(minutes=30)

ALLOWED_TRANSITIONS = {
    Booking.StatusChoice.CONFIRMED : [
        Booking.StatusChoice.COMPLETED,
        Booking.StatusChoice.NO_SHOW
    ]
}

def get_available_slots(barber, service, date, min_advance=MIN_BOOKING_ADVANCE):

    if not barber.is_active or not service.is_active:
        return []

    today = timezone.localdate()

    if date < today or date > today + timedelta(days=7):
        return []

    if not BarberService.objects.filter(barber=barber, service=service).exists():
        return []

    if TimeOff.objects.filter(barber=barber, start_date__lte=date, end_date__gte=date).exists():
        return []

    schedule = WorkSchedule.objects.filter(barber=barber, weekday=date.weekday()).first()

    if not schedule:
        return []

    day_start = timezone.make_aware(datetime.combine(date, schedule.start_time))
    day_end = timezone.make_aware(datetime.combine(date, schedule.end_time))

    break_start = None
    break_end = None

    if schedule.break_start is not None:
        break_start = timezone.make_aware(datetime.combine(date, schedule.break_start))
        break_end = timezone.make_aware(datetime.combine(date, schedule.break_end))

    duration = service.duration

    bookings = Booking.objects.filter(
        barber=barber, start_at__lte=day_end, end_at__gte=day_start
    ).exclude(status=Booking.StatusChoice.CANCELLED)

    busy = []

    for booking in bookings:
        busy.append((booking.start_at, booking.end_at))

    result = []
    now = timezone.now()
    current = day_start

    while current + duration <= day_end:
        slot_end = current + duration
        is_free = True

        if current < now + min_advance:
            is_free = False

        if is_free and break_start is not None:
            if current < break_end and slot_end > break_start:
                is_free = False

        if is_free:
            for busy_start, busy_end in busy:
                if current < busy_end and slot_end > busy_start:
                    is_free = False
                    break

        if is_free:
            result.append(current)

        current += timedelta(minutes=STEP_MINUTES)

    return result

def create_booking(barber, service, start_at, customer=None, guest_name='', guest_phone='', note=''):
    with transaction.atomic():

        locked_barber = Barber.objects.select_for_update().get(pk=barber.pk)

        booking_date = timezone.localtime(start_at).date()

        if customer is None:
            advance = timedelta(0)
        else:
            advance = MIN_BOOKING_ADVANCE

        slots = get_available_slots(locked_barber, service, booking_date, advance)

        is_available = False
        for slot in slots:
            if slot == start_at:
                is_available = True
                break

        if not is_available:
            raise ValidationError('Bu vaqt band yoki sartarosh ishlamaydi.')

        barber_service = BarberService.objects.filter(
            barber=locked_barber, service=service
        ).first()

        if barber_service is None:
            raise ValidationError('Bu sartaroshda bu xizmat mavjud emas.')

        if barber_service.custom_price is not None:
            price = barber_service.custom_price
        else:
            price = service.price

        end_at = start_at + service.duration

        try:
            booking = Booking.objects.create(
                barber=locked_barber,
                service=service,
                customer=customer,
                guest_name=guest_name,
                guest_phone=guest_phone,
                start_at=start_at,
                end_at=end_at,
                price=price,
                note=note,
                status=Booking.StatusChoice.CONFIRMED,
            )
        except IntegrityError:
            raise ValidationError("Bu vaqt band bo'lib qoldi, boshqa vaqt tanlang.")

        create_notification(
            booking=booking,
            notification_type=Notification.NotificationType.BOOKING_CREATED,
            recipient=locked_barber.user,
        )

        schedule_reminder(booking)

    return booking

def change_booking_status(booking_id, new_status):
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        
        current_status = booking.status
        allowed_transition = ALLOWED_TRANSITIONS.get(current_status, [])

        if new_status not in allowed_transition:
            raise ValidationError(
                'Status o\'zgartirishda xatolik'
            )

        finished = [
            Booking.StatusChoice.COMPLETED,
            Booking.StatusChoice.NO_SHOW
        ]

        if new_status in finished and booking.start_at > timezone.now():
            raise ValidationError('Booking vaqti kelmagunicha bu holatni belgilab bo\'maydi.')

        booking.status = new_status
        booking.save(update_fields=['status', 'updated_at'])
    
        return booking

def cancel_booking(booking_id, cancelled_by, cancelled_reason=''):
    with transaction.atomic():
        booking = (
            Booking.objects
            .select_for_update(of=('self',))
            .select_related('barber__user', 'customer', 'service')
            .get(pk=booking_id)
        )

        cancellable = [
            Booking.StatusChoice.PENDING,
            Booking.StatusChoice.CONFIRMED,
        ]
        if booking.status not in cancellable:
            raise ValidationError('Bu bronni bekor qilib bo\'lmaydi.')

        if booking.start_at <= timezone.now():
            raise ValidationError('Vaqti o\'tib ketgan bronni bekor qilib bo\'lmaydi.')

        barber_never_notified = Notification.objects.filter(
            booking=booking,
            bot=Notification.Bot.STAFF,
            notification_type=Notification.NotificationType.BOOKING_CREATED,
            status=Notification.Status.PENDING,
        ).exists()

        booking.status = Booking.StatusChoice.CANCELLED
        booking.cancelled_by = cancelled_by
        booking.cancelled_reason = cancelled_reason
        booking.save(update_fields=[
            'status', 'cancelled_by', 'cancelled_reason', 'updated_at'
        ])

        Notification.objects.filter(
            booking=booking,
            status=Notification.Status.PENDING,
        ).update(status=Notification.Status.CANCELLED)


        barber_user = booking.barber.user
        if cancelled_by.pk != barber_user.pk and not barber_never_notified:
            create_notification(
                booking=booking,
                notification_type=Notification.NotificationType.BOOKING_CANCELLED,
                recipient=barber_user,
            )

        notify_customer_cancelled(booking)

    return booking