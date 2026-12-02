from django.urls import path

from . import views

urlpatterns = [path("site", views.site), path("pages/<slug:slug>", views.page)]
