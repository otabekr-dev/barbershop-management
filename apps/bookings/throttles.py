from rest_framework.throttling import UserRateThrottle

class BookingCreateThrottle(UserRateThrottle):
    scope = 'booking_create'