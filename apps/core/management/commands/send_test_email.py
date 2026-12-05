"""Send a one-off test email to confirm the SMTP configuration works.

Usage:
    python manage.py send_test_email someone@example.com

The Gmail App Password is never printed. If delivery fails, the SMTP error is
shown so the configuration can be corrected.
"""
import smtplib

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email


class Command(BaseCommand):
    help = "Send a test email to verify the configured email backend."

    def add_arguments(self, parser):
        parser.add_argument("recipient", help="Address that should receive the test message.")

    def handle(self, *args, **options):
        recipient = (options["recipient"] or "").strip()
        try:
            validate_email(recipient)
        except ValidationError as exc:
            raise CommandError("Please pass a valid email address.") from exc

        is_smtp = settings.EMAIL_BACKEND.endswith("smtp.EmailBackend")
        self.stdout.write(f"Backend: {settings.EMAIL_BACKEND}")

        if is_smtp:
            self.stdout.write(
                f"SMTP: {settings.EMAIL_HOST}:{settings.EMAIL_PORT} "
                f"TLS={settings.EMAIL_USE_TLS} SSL={settings.EMAIL_USE_SSL}"
            )
            self.stdout.write(f"Authenticating as: {settings.EMAIL_HOST_USER}")
            self.stdout.write(f"From: {settings.DEFAULT_FROM_EMAIL}")
            self.stdout.write(
                f"App password: {'set' if settings.EMAIL_HOST_PASSWORD else 'MISSING'}"
            )
            if not settings.EMAIL_HOST_PASSWORD:
                raise CommandError(
                    "EMAIL_HOST_PASSWORD is not set. Add the Google App Password to .env "
                    "(EMAIL_HOST_PASSWORD=...) or to the process environment."
                )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "A non-SMTP backend is active. The message will not be emailed; "
                    "it is printed to this terminal or written to the test outbox."
                )
            )

        try:
            sent = send_mail(
                f"{settings.SITE_NAME} test email",
                "This is a test message from your Voltiq store. If you can read "
                "this, email delivery is configured correctly.",
                settings.DEFAULT_FROM_EMAIL,
                [recipient],
                fail_silently=False,
            )
        except smtplib.SMTPAuthenticationError as exc:
            self.stderr.write(
                self.style.ERROR(
                    "Gmail rejected the login. Generate a new App Password and update "
                    "EMAIL_HOST_PASSWORD in .env."
                )
            )
            raise CommandError("SMTP authentication failed.") from exc
        except (smtplib.SMTPException, OSError) as exc:
            self.stderr.write(self.style.ERROR(f"SMTP delivery failed: {exc}"))
            raise CommandError("Test email could not be sent.") from exc
        except Exception as exc:
            self.stderr.write(self.style.ERROR(f"Unexpected delivery error: {exc}"))
            raise CommandError("Test email could not be sent.") from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Sent {sent} message(s) to {recipient}. Check the inbox and spam folder."
            )
        )
