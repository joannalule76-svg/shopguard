from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import views as auth_views
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render


class OwnerSetupForm(forms.Form):
    username = forms.CharField(max_length=150, label="Owner username")
    password = forms.CharField(widget=forms.PasswordInput, label="Password")
    password_again = forms.CharField(widget=forms.PasswordInput, label="Password again")

    def clean(self):
        cleaned = super().clean()
        username = cleaned.get("username")
        password = cleaned.get("password")
        if password and password != cleaned.get("password_again"):
            raise ValidationError("The two passwords are not the same.")
        if username and password:
            user_model = get_user_model()
            validate_password(password, user=user_model(username=username))
        return cleaned


def first_run_setup(request):
    """Create the owner account on a brand-new installation.

    This page works only while the database has no users at all. Once the owner
    exists it sends everyone to the normal login page.
    """
    user_model = get_user_model()
    if user_model.objects.exists():
        return redirect("login")

    form = OwnerSetupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = user_model.objects.create_superuser(
            form.cleaned_data["username"], password=form.cleaned_data["password"]
        )
        auth_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("home")
    return render(request, "inventory/setup.html", {"form": form})


class LoginView(auth_views.LoginView):
    """The normal login page, except a brand-new installation goes to setup first."""

    template_name = "inventory/login.html"

    def dispatch(self, request, *args, **kwargs):
        if not get_user_model().objects.exists():
            return redirect("first_run_setup")
        return super().dispatch(request, *args, **kwargs)
