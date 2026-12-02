from django.urls import path

from . import views

urlpatterns = [
    path("chat", views.chat),
    path("photo", views.photo),
    path("actions/<int:pk>/<str:decision>", views.act),
]
