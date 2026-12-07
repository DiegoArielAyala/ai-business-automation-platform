from django.urls import path

from .views import EmailLoginView, SignOutView, signup

app_name = "accounts"

urlpatterns = [
    path("signup/", signup, name="signup"),
    path("login/", EmailLoginView.as_view(), name="login"),
    path("logout/", SignOutView.as_view(), name="logout"),
]
