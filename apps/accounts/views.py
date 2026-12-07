from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render
from django.urls import reverse_lazy

from .forms import EmailAuthenticationForm, SignUpForm
from .services import register_user_with_organization


class EmailLoginView(LoginView):
    authentication_form = EmailAuthenticationForm
    template_name = "accounts/login.html"
    redirect_authenticated_user = True


class SignOutView(LogoutView):
    next_page = reverse_lazy("accounts:login")


def signup(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")

    if request.method == "POST":
        form = SignUpForm(request.POST)
        if form.is_valid():
            user, _organization = register_user_with_organization(form=form)
            login(request, user)
            return redirect("core:dashboard")
    else:
        form = SignUpForm()

    return render(request, "accounts/signup.html", {"form": form})
