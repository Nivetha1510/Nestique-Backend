from django.urls import path

from . import views

urlpatterns = [path("blog", views.posts), path("blog/<slug:slug>", views.post)]
