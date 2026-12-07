from datetime import datetime, timedelta
from django.utils import timezone
from apps.barbers.models import BarberService, WorkSchedule, TimeOff, Barber
from .models import Booking
from decouple import config
from django.db import transaction, IntegrityError
from rest_framework.exceptions import ValidationError

from apps.notifications.service import create_notification
from apps.notifications.models import Notification


STEP_MINUTES = config('STEP_MINUTES', cast=int)
MIN_BOOKING_ADVANCE = timedelta(minutes=30)

ALLOWED_TRANSITIONS = {
    Booking.StatusChoice.CONFIRMED : [
        Booking.StatusChoice.COMPLETED,
        Booking.StatusChoice.NO_SHOW
    ]
}

def get_available_slots(barber, service, date):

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

        if current < now + MIN_BOOKING_ADVANCE:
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

    try:
        with transaction.atomic():
            barber = Barber.objects.select_for_update().get(pk=barber.pk)
            date = timezone.localtime(start_at).date()
            slots = get_available_slots(barber=barber, service=service, date=date)

            if start_at not in slots:
                raise ValidationError('Bu vaqt band yoki mavjudmas')

            barber_service = BarberService.objects.filter(barber=barber, service=service).first()

            if barber_service.custom_price is not None:
                price = barber_service.custom_price
            else:
                price = service.price

            end_at  = start_at + service.duration

            booking = Booking.objects.create(
                customer=customer,
                barber=barber,
                service=service,
                price=price,
                start_at=start_at,
                end_at=end_at,
                guest_name=guest_name,
                guest_phone=guest_phone,
                note=note,
                status=Booking.StatusChoice.CONFIRMED
            )

            create_notification(
                booking=booking,
                notification_type=Notification.NotificationType.BOOKING_CREATED,
                recipient=booking.barber.user
            )
    except IntegrityError:
        raise ValidationError('Bu vaqt band bo\'lib qoldi, boshqa vaqt tanlang')
    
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

def cancel_booking(booking_id, cancelled_by=None, cancelled_reason=''):
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking_id)

        allowed_statuses_to_cancel = [
            Booking.StatusChoice.PENDING,
            Booking.StatusChoice.CONFIRMED,
        ]

        if booking.status not in allowed_statuses_to_cancel:
            raise ValidationError('Bu bronni bekor qilish mumkinmas.')

        if booking.start_at < timezone.now():
            raise ValidationError('Vaqti o\'tib ketgan bronni o\'zgartirib bo\'lmaydi')

        booking.status = Booking.StatusChoice.CANCELLED
        booking.cancelled_by = cancelled_by
        booking.cancelled_reason = cancelled_reason
        booking.save(
            update_fields=['status', 'updated_at', 'cancelled_by', 'cancelled_reason']
        )

        created_notification = (
            Notification.objects
            .select_for_update()
            .filter(
                booking=booking,
                notification_type=Notification.NotificationType.BOOKING_CREATED
            ).order_by('id')
            .first()
        )

        if created_notification is not None:
            if created_notification.status == Notification.Status.PENDING:
                created_notification.status = Notification.Status.CANCELLED
                created_notification.save(update_fields=['status'])

            elif created_notification.status ==  Notification.Status.SENT:
                cancelled_by_customer = (
                    cancelled_by is not None
                    and cancelled_by.pk == booking.customer_id
                )
                if cancelled_by_customer:
                    create_notification(
                        booking=booking,
                        notification_type=Notification.NotificationType.BOOKING_CANCELLED,
                        recipient=booking.barber.user,
                    )

    return booking