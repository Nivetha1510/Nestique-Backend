from django.urls import path

from . import views

urlpatterns = [
    path("verify", views.verify),
    path("webhook", views.webhook),
    path("webhook/", views.webhook),  # Razorpay's dashboard is often given the address with a slash
]
