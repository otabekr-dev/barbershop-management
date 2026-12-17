from django.urls import path
from .views import TelegramLinkTokenView, TelegramVerifyView, CustomerLinkVerifyView

urlpatterns = [
    path('telegram/link/', TelegramLinkTokenView.as_view(), name='telegram_link'),
    path('telegram/verify/', TelegramVerifyView.as_view(), name='telegram_verify'),
    path('customer-link/verify/', CustomerLinkVerifyView.as_view())
]
