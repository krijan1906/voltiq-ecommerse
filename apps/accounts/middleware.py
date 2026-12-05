from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect


class SuspendedUserMiddleware:
    """Immediately sign out suspended accounts and inactive staff."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and (user.is_suspended or not user.is_active):
            is_unverified = not user.is_suspended and not user.is_email_verified
            pending_email = user.email
            logout(request)
            if is_unverified:
                request.session["pending_verification_email"] = pending_email
                messages.warning(request, "Please verify your email address before accessing your account.")
                return redirect("accounts:verify_pending")
            messages.error(request, "This account has been suspended. Please contact support.")
            return redirect("accounts:login")
        return self.get_response(request)
