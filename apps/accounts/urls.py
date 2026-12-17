from django.urls import path

from .views import (
    EmailLoginView,
    SignOutView,
    billing,
    invite_accept,
    member_action,
    members,
    signup,
)

app_name = "accounts"

urlpatterns = [
    path("signup/", signup, name="signup"),
    path("login/", EmailLoginView.as_view(), name="login"),
    path("logout/", SignOutView.as_view(), name="logout"),
    path("members/", members, name="members"),
    path("members/action/", member_action, name="member_action"),
    path("invite/<str:token>/", invite_accept, name="invite_accept"),
    path("billing/", billing, name="billing"),
]
