from django.urls import path

from . import views

urlpatterns = [
    path("", views.cart),
    path("items", views.add),
    path("items/<int:pk>", views.item),
    path("coupon", views.coupon),
]
