import logging
from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta

from .models import Booking
from apps.service.models import Service
from apps.barbers.models import BarberService
from .service import create_booking, change_booking_status, cancel_booking
from apps.notifications.service import create_booking_linking_token

User = get_user_model()

MIN_LEAD_MINUTES = 30 

logger = logging.getLogger(__name__)

ALLOWED_TRANSITIONS = {
    Booking.StatusChoice.CONFIRMED : [
        Booking.StatusChoice.COMPLETED,
        Booking.StatusChoice.NO_SHOW
    ]
}

class AvailableSlotsQuerySerializer(serializers.Serializer):
    date = serializers.DateField()
    service = serializers.PrimaryKeyRelatedField(
        queryset=Service.objects.filter(is_active=True)
    )


    def validate_date(self, value):
        if value < timezone.localdate():
            raise serializers.ValidationError(
                'O\'tib ketgan sanani tanlab bo\'lmaydi'
            )
        return value

class BookingSerializer(serializers.ModelSerializer):
    barber_name = serializers.CharField(source='barber.user.first_name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)

    class Meta:
        model = Booking
        fields = [
            'id', 'customer', 'guest_name', 'guest_phone',
            'barber', 'barber_name', 'service', 'service_name',
            'start_at', 'end_at', 'price', 'status', 'note',
            'cancelled_by', 'cancelled_reason',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields

class BookingCreateSerializer(serializers.ModelSerializer):
    note = serializers.CharField(max_length=300, allow_blank=True, default='')

    class Meta:
        model = Booking
        fields = ['barber', 'service', 'start_at', 'note', 'guest_name', 'guest_phone']
        
    def validate_start_at(self, value):
        if value <=timezone.now():
            raise serializers.ValidationError('O\'tib ketgan vaqtga yozilib bo\'lmaydi')
        return value

    def validate_service(self, value):
        if not value.is_active:
            raise serializers.ValidationError('Bu xizmat hozir mavjud emas')
        return value

    def validate_barber(self, value):
        user = self.context['request'].user

        if not value.is_active:
            raise serializers.ValidationError('Bu sartarosh hozir ishlamaydi')

        
        if user.role == User.Roles.BARBER and value.user_id != user.id:
            raise serializers.ValidationError('Siz faqat o\'zingizga yoza olasiz')

        
        if user.role == User.Roles.MANAGER and value.branch.manager_id != user.id:
            raise serializers.ValidationError(
                'Siz faqat o\'z filialingiz sartaroshlariga yoza olasiz'
            )

        return value

    def validate(self, attrs):
        user = self.context['request'].user

        pair_exists = BarberService.objects.filter(
            barber=attrs['barber'],
            service=attrs['service']
        ).exists()

        if not pair_exists:
            raise serializers.ValidationError('Bu sartaroshda bu xizmat mavjud emas.')

        if user.role == User.Roles.CUSTOMER:
            min_time = timezone.now() + timedelta(minutes=MIN_LEAD_MINUTES)
            if attrs['start_at'] < min_time:
                raise serializers.ValidationError(
                    {'start_at':f'Kamida {MIN_LEAD_MINUTES} daqiqa oldin yozilish kerak'}
                )
            attrs['guest_name'] = ''
            attrs['guest_phone'] = ''

        else:
            if not attrs.get('guest_name'):
                raise serializers.ValidationError('Guest ismi majburiy')
            if not attrs.get('guest_phone'):
                raise serializers.ValidationError('Guest telefoni majburiy')

        return attrs


    def create(self, validated_data):
        user = self.context['request'].user

        if user.role == User.Roles.CUSTOMER:
            customer = user
        else:
            customer = None

        booking = create_booking(
            barber=validated_data['barber'],
            service=validated_data['service'],
            start_at=validated_data['start_at'],
            customer=customer,
            guest_name=validated_data.get('guest_name', ''),
            guest_phone=validated_data.get('guest_phone', ''),
            note=validated_data.get('note', '')
        )

        try:
            booking.telegram_link = create_booking_linking_token(booking)
        except Exception:
            logger.exception('Booking %s uchun telegram havolasi yaratilmadi', booking.pk)
            booking.telegram_link = None

        return booking

    def to_representation(self, instance):
        data = dict(BookingSerializer(instance, context=self.context).data)
        data['telegram_link'] = getattr(instance, 'telegram_link', None)
        return data
    
class BookingStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[
            (Booking.StatusChoice.COMPLETED, 'Bajarildi'),
            (Booking.StatusChoice.NO_SHOW, 'Kelmadi'),
        ]
    )

    def update(self, instance, validated_data):
        return change_booking_status(
            booking_id=instance.pk,
            new_status=validated_data['status']
        )

class BookingCancelSerializer(serializers.Serializer):
    cancelled_reason = serializers.CharField(required=False, allow_blank=True, default='', max_length=300)

    def update(self, instance, validated_data):
        return cancel_booking(
            booking_id=instance.pk,
            cancelled_by=self.context['request'].user,
            cancelled_reason=validated_data.get('cancelled_reason', '')
        )