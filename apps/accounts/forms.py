import re

from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, SetPasswordForm
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from apps.accounts.models import Address, CustomerProfile, User
from apps.core.forms import StyledForm, StyledFormMixin, StyledModelForm


class RegisterForm(StyledForm):
    first_name = forms.CharField(max_length=80, label="First name")
    last_name = forms.CharField(max_length=80, label="Last name", required=False)
    email = forms.EmailField(label="Email address")
    phone = forms.CharField(max_length=20, required=False, label="Phone (optional)")
    password1 = forms.CharField(
        label="Password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), min_length=8
    )
    password2 = forms.CharField(
        label="Confirm password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )
    newsletter = forms.BooleanField(required=False, label="Email me exclusive deals and launches")
    terms = forms.BooleanField(
        required=True, label="I agree to the Terms of Service and Privacy Policy"
    )

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        validate_email(email)
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email already exists. Try signing in.")
        return email

    def clean_phone(self):
        phone = (self.cleaned_data.get("phone") or "").strip()
        if phone and not re.match(r"^\+?[0-9\s\-()]{7,20}$", phone):
            raise ValidationError("Enter a valid phone number.")
        return phone

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        if p1:
            user = User(
                email=cleaned.get("email", ""),
                first_name=cleaned.get("first_name", ""),
                last_name=cleaned.get("last_name", ""),
            )
            from django.contrib.auth.password_validation import validate_password

            try:
                validate_password(p1, user=user)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned

    def save(self, commit=True):
        user = User(
            email=self.cleaned_data["email"],
            first_name=self.cleaned_data["first_name"].strip(),
            last_name=(self.cleaned_data.get("last_name") or "").strip(),
            phone=self.cleaned_data.get("phone", ""),
            newsletter_opt_in=self.cleaned_data.get("newsletter", False),
            is_active=False,
            is_email_verified=False,
        )
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
            CustomerProfile.objects.filter(user=user).update(
                marketing_opt_in=self.cleaned_data.get("newsletter", False)
            )
        return user


class ResendVerificationForm(StyledForm):
    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "you@example.com"}),
    )

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()


class LoginForm(StyledFormMixin, AuthenticationForm):
    username = forms.EmailField(
        label="Email address", widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True})
    )
    password = forms.CharField(
        label="Password", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )
    remember_me = forms.BooleanField(required=False, label="Keep me signed in", initial=True)

    error_messages = {
        "invalid_login": "Email or password is incorrect. Please try again.",
        "inactive": "Please verify your email address before signing in.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.unverified_user = None

    def clean(self):
        username = (self.cleaned_data.get("username") or "").strip().lower()
        password = self.cleaned_data.get("password")

        if username and password:
            self.user_cache = authenticate(self.request, username=username, password=password)
            if self.user_cache is None:
                candidate = User.objects.filter(email__iexact=username).first()
                if candidate is not None and candidate.check_password(password):
                    if not candidate.is_email_verified:
                        self.unverified_user = candidate
                        raise ValidationError(
                            "Please verify your email address before signing in. "
                            "Check your inbox or request a new verification link.",
                            code="unverified",
                        )
                    if candidate.is_suspended:
                        raise ValidationError(
                            "This account is suspended. Contact support@voltiq.com.np for assistance.",
                            code="suspended",
                        )
                    if not candidate.is_active:
                        raise ValidationError(
                            "This account is inactive. Please contact support@voltiq.com.np.",
                            code="inactive",
                        )
                raise self.get_invalid_login_error()
            self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_email_verified:
            self.unverified_user = user
            raise ValidationError(
                "Please verify your email address before signing in. "
                "Check your inbox or request a new verification link.",
                code="unverified",
            )
        if user.is_suspended:
            raise ValidationError(
                "This account is suspended. Contact support@voltiq.com.np for assistance.",
                code="suspended",
            )


class ProfileForm(StyledModelForm):
    remove_avatar = forms.BooleanField(required=False, label="Remove current photo")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone", "avatar", "newsletter_opt_in"]
        labels = {"newsletter_opt_in": "Receive deals and product updates"}

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get("remove_avatar") and user.avatar:
            user.avatar.delete(save=False)
            user.avatar = None
        if commit:
            user.save()
        return user


class AddressForm(StyledModelForm):
    class Meta:
        model = Address
        fields = [
            "label",
            "full_name",
            "phone",
            "alternate_phone",
            "street_address",
            "landmark",
            "city",
            "district",
            "province",
            "postal_code",
            "country",
            "address_type",
            "is_default",
        ]
        widgets = {
            "street_address": forms.TextInput(attrs={"placeholder": "House no., street, apartment"}),
            "district": forms.TextInput(attrs={"placeholder": "e.g. Kathmandu"}),
            "city": forms.TextInput(attrs={"placeholder": "e.g. Kathmandu"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def save(self, commit=True):
        address = super().save(commit=False)
        address.user = self.user
        if commit:
            address.save()
        return address


class StyledPasswordChangeForm(StyledFormMixin, PasswordChangeForm):
    pass


class StyledSetPasswordForm(StyledFormMixin, SetPasswordForm):
    pass


class AccountSettingsForm(StyledModelForm):
    class Meta:
        model = CustomerProfile
        fields = ["date_of_birth", "preferred_payment", "marketing_opt_in"]
