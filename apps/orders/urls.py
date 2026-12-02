from django.urls import path

from . import views

urlpatterns = [
    path("checkout", views.checkout),
    path("mine", views.mine),
    path("mine/<str:number>", views.detail),
    path("mine/<str:number>/review", views.review),
    path("track", views.track),
]
