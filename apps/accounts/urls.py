from django.urls import path

from . import views

urlpatterns = [
    path("csrf", views.csrf),
    path("me", views.me),
    path("register", views.register),
    path("login", views.login_view),
    path("google/", views.google_login),
    path("verify-otp", views.verify_otp),
    path("resend-otp", views.resend_otp),
    path("logout", views.logout_view),
    path("password-reset", views.password_reset),
    path("password-reset/confirm", views.password_reset_confirm),
    path("addresses", views.addresses),
    path("addresses/<int:pk>", views.delete_address),
]
