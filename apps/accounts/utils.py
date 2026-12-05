"""Email verification tokens and mailers."""
import logging
import secrets
import smtplib
import socket
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import EmailVerificationToken

logger = logging.getLogger(__name__)

VERIFICATION_TTL_HOURS = 24
VERIFICATION_RESEND_SECONDS = 60


def active_verification(user):
    """Return the newest unused verification token for this user, or None."""
    return (
        EmailVerificationToken.objects.filter(user=user, used_at__isnull=True)
        .order_by("-created_at")
        .first()
    )


def resend_ready_in(user) -> int:
    """Seconds the user must wait before another verification email can be sent."""
    record = active_verification(user)
    if not record:
        return 0
    elapsed = (timezone.now() - record.created_at).total_seconds()
    return max(0, int(VERIFICATION_RESEND_SECONDS - elapsed))


def issue_verification(user):
    """Create a fresh single-use verification token, invalidating prior unused ones."""
    EmailVerificationToken.objects.filter(user=user, used_at__isnull=True).delete()
    token = secrets.token_urlsafe(32)
    return EmailVerificationToken.objects.create(
        user=user,
        token=token,
        expires_at=timezone.now() + timedelta(hours=VERIFICATION_TTL_HOURS),
    )


def verification_url(token, request=None) -> str:
    """Build the absolute verification URL for the given token or token record."""
    token_value = getattr(token, "token", token)
    path = reverse("accounts:verify_email", kwargs={"token": token_value})
    if request is not None:
        return request.build_absolute_uri(path)
    return f"{settings.SITE_URL}{path}"


def email_backend_is_smtp() -> bool:
    return settings.EMAIL_BACKEND.endswith("smtp.EmailBackend")


def _validated_recipient(user):
    """Return the user's address, or None when it is missing/invalid."""
    recipient = (user.email or "").strip()
    try:
        validate_email(recipient)
    except ValidationError:
        logger.error(
            "Verification email not sent: user id=%s has an invalid email address.",
            user.pk,
        )
        return None
    return recipient


def send_verification_email(user, token, request=None) -> bool:
    """Send the verification link email.

    Returns True only when the mail backend reports the message was accepted.
    Every failure is logged with a specific reason. The app password is never
    written to any log message.
    """
    recipient = _validated_recipient(user)
    if recipient is None:
        return False

    if email_backend_is_smtp() and not settings.EMAIL_HOST_PASSWORD:
        logger.error(
            "Verification email to %s not sent: EMAIL_HOST_PASSWORD is empty. "
            "Add a Google App Password to .env or the environment.",
            recipient,
        )
        return False

    try:
        url = verification_url(token, request)
        context = {
            "user": user,
            "url": url,
            "site_name": settings.SITE_NAME,
            "expires_hours": VERIFICATION_TTL_HOURS,
        }
        text = render_to_string("emails/verify_email.txt", context)
        html = render_to_string("emails/verify_email.html", context)
    except Exception:
        logger.exception("Could not render the verification email for %s.", recipient)
        return False

    email = EmailMultiAlternatives(
        f"Verify your {settings.SITE_NAME} account",
        text,
        settings.DEFAULT_FROM_EMAIL,
        [recipient],
    )
    email.attach_alternative(html, "text/html")

    try:
        sent = email.send(fail_silently=False)
    except smtplib.SMTPAuthenticationError:
        logger.error(
            "Gmail rejected the SMTP login for %s. The App Password is invalid or "
            "revoked; generate a new one and update EMAIL_HOST_PASSWORD.",
            settings.EMAIL_HOST_USER,
        )
        return False
    except smtplib.SMTPSenderRefused:
        logger.error(
            "Gmail refused the sender address %s. DEFAULT_FROM_EMAIL must match "
            "EMAIL_HOST_USER or a verified alias.",
            settings.DEFAULT_FROM_EMAIL,
        )
        return False
    except smtplib.SMTPRecipientsRefused:
        logger.error("Gmail refused the recipient address %s.", recipient)
        return False
    except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, socket.timeout, OSError):
        logger.exception(
            "Could not connect to the SMTP server %s:%s while sending to %s.",
            settings.EMAIL_HOST,
            settings.EMAIL_PORT,
            recipient,
        )
        return False
    except Exception:
        logger.exception(
            "Unexpected SMTP error while sending the verification email to %s.", recipient
        )
        return False

    if sent:
        logger.info("Verification email delivered to %s (messages sent: %s).", recipient, sent)
        return True

    logger.error("The SMTP backend accepted no message for %s.", recipient)
    return False


def notify_welcome(user):
    from apps.accounts.models import Notification

    Notification.push(
        user,
        f"Welcome to {settings.SITE_NAME}",
        "Your account is verified and active. Explore the latest laptops, phones and gaming gear.",
        url=reverse("core:home"),
        kind=Notification.Kind.ACCOUNT,
    )
