from django.urls import path

from . import views

app_name = "quotes"

urlpatterns = [
    path("", views.home, name="home"),
    path("quote/start/", views.start, name="start"),
    path("quote/retrieve/", views.retrieve, name="retrieve"),
    path("quote/breeds/", views.breed_options, name="breed_options"),
    path("stripe/webhook/", views.stripe_webhook, name="stripe_webhook"),
    path("quote/<str:reference>/quick/", views.quick_step, name="quick"),
    path("quote/<str:reference>/buy/", views.buy_step, name="buy"),
    path("quote/<str:reference>/pay/", views.pay, name="pay"),
    path("quote/<str:reference>/pay/complete/", views.pay_complete, name="pay_complete"),
    path("quote/<str:reference>/telemetry/", views.telemetry, name="telemetry"),
    path("quote/<str:reference>/pet/", views.pet_step, name="pet"),
    path("quote/<str:reference>/owner/", views.owner_step, name="owner"),
    path("quote/<str:reference>/cover/", views.cover_step, name="cover"),
    path("quote/<str:reference>/result/", views.result, name="result"),
    path("quote/<str:reference>/declined/", views.declined, name="declined"),
]
