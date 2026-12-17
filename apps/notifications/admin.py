from django.contrib import admin
from .models import Notification, TelegramLinkToken, BookingLinkToken, CustomerTelegram
admin.site.register([Notification, TelegramLinkToken, BookingLinkToken, CustomerTelegram])