from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.forms import RegisterForm
from apps.accounts.models import (
    Address,
    CustomerProfile,
    EmailVerificationToken,
    Notification,
    User,
)
from apps.accounts.utils import verification_url
from apps.core.testing import DEFAULT_PASSWORD, make_address, make_order, make_product, make_user

STRONG_PASSWORD = "VoltiqTest!2026"


class RegistrationTests(TestCase):
    def setUp(self):
        cache.clear()

    def _payload(self, **overrides):
        data = {
            "first_name": "Nabin",
            "last_name": "Karki",
            "email": "nabin@example.com",
            "phone": "+977 980-123-4567",
            "password1": STRONG_PASSWORD,
            "password2": STRONG_PASSWORD,
            "terms": "on",
            "newsletter": "on",
        }
        data.update(overrides)
        return data

    def test_registration_creates_inactive_unverified_user_and_token(self):
        response = self.client.post(reverse("accounts:register"), self._payload())
        self.assertRedirects(response, reverse("accounts:verify_pending"))
        self.assertNotIn("_auth_user_id", self.client.session)
        user = User.objects.get(email="nabin@example.com")
        self.assertFalse(user.is_active)
        self.assertFalse(user.is_email_verified)
        self.assertEqual(user.role, User.Role.CUSTOMER)
        self.assertTrue(user.newsletter_opt_in)
        self.assertTrue(CustomerProfile.objects.filter(user=user).exists())
        self.assertTrue(EmailVerificationToken.objects.filter(user=user, used_at__isnull=True).exists())
        self.assertEqual(len(mail.outbox), 1)

    def test_verification_email_delivery_and_html_content(self):
        self.client.post(reverse("accounts:register"), self._payload())
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        user = User.objects.get(email="nabin@example.com")
        record = EmailVerificationToken.objects.get(user=user)
        expected_path = reverse("accounts:verify_email", kwargs={"token": record.token})

        self.assertEqual(message.to, ["nabin@example.com"])
        self.assertIn("Voltiq", message.subject)
        self.assertIn(expected_path, message.body)
        self.assertIn("Welcome to Voltiq", message.body)
        self.assertIn("ignore this email", message.body)

        html_alternatives = [alt for alt, mimetype in message.alternatives if mimetype == "text/html"]
        self.assertEqual(len(html_alternatives), 1)
        html = html_alternatives[0]
        self.assertIn("VOLTI", html)
        self.assertIn("Verify Email", html)
        self.assertIn(expected_path, html)
        self.assertIn("did not register", html)
        self.assertEqual(verification_url(record), verification_url(record.token))

    def test_registration_rejects_duplicate_email(self):
        make_user(email="duplicate@example.com")
        response = self.client.post(
            reverse("accounts:register"), self._payload(email="duplicate@example.com")
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already exists")

    def test_duplicate_insert_race_reports_form_error(self):
        # Simulate the window where two submissions both pass the duplicate
        # check: the database constraint must produce a form error, not a 500.
        make_user(email="race@example.com")
        with patch.object(RegisterForm, "clean_email", lambda self: self.cleaned_data["email"].lower()):
            response = self.client.post(
                reverse("accounts:register"), self._payload(email="race@example.com")
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already exists")
        self.assertEqual(User.objects.filter(email="race@example.com").count(), 1)

    def test_registration_rejects_terms_not_accepted(self):
        response = self.client.post(reverse("accounts:register"), self._payload(terms=""))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email="nabin@example.com").exists())

    def test_login_and_protected_features_blocked_before_verification(self):
        self.client.post(reverse("accounts:register"), self._payload())
        login_response = self.client.post(
            reverse("accounts:login"),
            {"username": "nabin@example.com", "password": STRONG_PASSWORD},
        )
        self.assertEqual(login_response.status_code, 200)
        self.assertContains(login_response, "verify your email address before signing in")
        self.assertNotIn("_auth_user_id", self.client.session)

        dashboard_response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(dashboard_response.status_code, 302)
        self.assertIn(reverse("accounts:login"), dashboard_response["Location"])

        checkout_response = self.client.get(reverse("checkout:contact"))
        self.assertEqual(checkout_response.status_code, 302)
        self.assertIn(reverse("accounts:login"), checkout_response["Location"])

    def test_verification_link_activates_account_and_allows_login(self):
        self.client.post(reverse("accounts:register"), self._payload())
        user = User.objects.get(email="nabin@example.com")
        record = EmailVerificationToken.objects.get(user=user)

        verify_response = self.client.get(
            reverse("accounts:verify_email", kwargs={"token": record.token}), follow=True
        )
        self.assertRedirects(verify_response, reverse("accounts:login"))
        self.assertContains(verify_response, "Email verified")

        user.refresh_from_db()
        record.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.is_email_verified)
        self.assertIsNotNone(user.email_verified_at)
        self.assertIsNotNone(record.used_at)

        login_response = self.client.post(
            reverse("accounts:login"),
            {"username": "nabin@example.com", "password": STRONG_PASSWORD},
        )
        self.assertRedirects(login_response, reverse("accounts:dashboard"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_invalid_verification_link_is_rejected(self):
        response = self.client.get(
            reverse("accounts:verify_email", kwargs={"token": "invalid-token-does-not-exist"}),
            follow=True,
        )
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertContains(response, "verification link is invalid")

    def test_expired_verification_link_is_rejected(self):
        self.client.post(reverse("accounts:register"), self._payload(email="expired@example.com"))
        user = User.objects.get(email="expired@example.com")
        record = EmailVerificationToken.objects.get(user=user)
        EmailVerificationToken.objects.filter(pk=record.pk).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )

        response = self.client.get(
            reverse("accounts:verify_email", kwargs={"token": record.token}), follow=True
        )
        self.assertRedirects(response, reverse("accounts:verify_pending"))
        self.assertContains(response, "verification link has expired")
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertFalse(user.is_email_verified)

    def test_already_used_link_and_already_verified_account_are_rejected(self):
        self.client.post(reverse("accounts:register"), self._payload(email="used@example.com"))
        user = User.objects.get(email="used@example.com")
        record = EmailVerificationToken.objects.get(user=user)
        verify_url = reverse("accounts:verify_email", kwargs={"token": record.token})

        self.client.get(verify_url)
        second_click = self.client.get(verify_url, follow=True)
        self.assertRedirects(second_click, reverse("accounts:login"))
        self.assertContains(second_click, "already verified")

        # Attempting to resend for an already-verified account does not send another email.
        mail.outbox.clear()
        resend_response = self.client.post(
            reverse("accounts:resend_verification"),
            {"email": user.email},
            follow=True,
        )
        self.assertRedirects(resend_response, reverse("accounts:login"))
        self.assertContains(resend_response, "already verified")
        self.assertEqual(len(mail.outbox), 0)

    def test_resend_verification_email_respects_cooldown_and_rotates_token(self):
        self.client.post(reverse("accounts:register"), self._payload())
        user = User.objects.get(email="nabin@example.com")
        first = EmailVerificationToken.objects.get(user=user, used_at__isnull=True)
        mail.outbox.clear()

        # Immediate resend is blocked by the 60-second cooldown to avoid duplicates.
        blocked = self.client.post(
            reverse("accounts:resend_verification"),
            {"email": user.email},
            follow=True,
        )
        self.assertRedirects(blocked, reverse("accounts:verify_pending"))
        self.assertContains(blocked, "Please wait")
        self.assertEqual(len(mail.outbox), 0)

        # Age the token past cooldown and resend.
        EmailVerificationToken.objects.filter(pk=first.pk).update(
            created_at=timezone.now() - timedelta(minutes=2)
        )
        resent = self.client.post(
            reverse("accounts:resend_verification"),
            {"email": user.email},
            follow=True,
        )
        self.assertRedirects(resent, reverse("accounts:verify_pending"))
        self.assertContains(resent, "new verification link was sent")
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(EmailVerificationToken.objects.filter(pk=first.pk).exists())
        newest = EmailVerificationToken.objects.get(user=user, used_at__isnull=True)
        self.assertNotEqual(first.token, newest.token)

    def test_registration_warns_when_smtp_fails(self):
        with patch("apps.accounts.utils.EmailMultiAlternatives.send", side_effect=OSError("SMTP unreachable")):
            response = self.client.post(reverse("accounts:register"), self._payload(), follow=True)
        self.assertRedirects(response, reverse("accounts:verify_pending"))
        self.assertContains(response, "couldn&#x27;t deliver the verification email")
        # The page must not claim the link was sent when SMTP failed.
        self.assertNotContains(response, "We sent a verification link")
        self.assertContains(response, "Email not sent")


class LoginTests(TestCase):
    def setUp(self):
        self.user = make_user(email="login@example.com", first_name="Login")

    def test_login_with_email_succeeds(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": self.user.email, "password": DEFAULT_PASSWORD},
        )
        self.assertRedirects(response, reverse("accounts:dashboard"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_login_with_wrong_password_fails(self):
        response = self.client.post(
            reverse("accounts:login"), {"username": self.user.email, "password": "wrong-password"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_suspended_user_cannot_log_in(self):
        User.objects.filter(pk=self.user.pk).update(is_suspended=True, suspension_reason="Fraud review")
        response = self.client.post(
            reverse("accounts:login"),
            {"username": self.user.email, "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "suspended")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_post(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        response = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(response, reverse("core:home"))
        self.assertNotIn("_auth_user_id", self.client.session)


class AccountAreaTests(TestCase):
    def setUp(self):
        self.user = make_user(email="account@example.com", first_name="Asha", last_name="Rai")
        self.client.force_login(self.user)

    def test_dashboard_shows_order_summary(self):
        product = make_product()
        order = make_order(user=self.user, product=product)
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, order.order_number)
        self.assertEqual(response.context["order_count"], 1)

    def test_profile_update(self):
        response = self.client.post(
            reverse("accounts:profile"),
            {
                "first_name": "Asha",
                "last_name": "Shrestha",
                "phone": "+977 981-222-3333",
                "newsletter_opt_in": "on",
            },
        )
        self.assertRedirects(response, reverse("accounts:profile"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.last_name, "Shrestha")
        self.assertTrue(self.user.newsletter_opt_in)

    def test_address_create_and_list(self):
        response = self.client.post(
            reverse("accounts:address_create"),
            {
                "label": "Office",
                "full_name": "Asha Rai",
                "phone": "+977 980-111-2222",
                "street_address": "Ward 4, Lazimpat",
                "city": "Kathmandu",
                "district": "Kathmandu",
                "province": "bagmati",
                "postal_code": "44600",
                "country": "Nepal",
                "address_type": "both",
            },
        )
        self.assertRedirects(response, reverse("accounts:addresses"))
        address = Address.objects.get(user=self.user)
        self.assertEqual(address.label, "Office")
        self.assertTrue(address.is_default)

        listing = self.client.get(reverse("accounts:addresses"))
        self.assertContains(listing, "Ward 4, Lazimpat")

    def test_address_delete_is_scoped_to_owner(self):
        other = make_user(email="address-other@example.com")
        address = make_address(other)
        response = self.client.post(reverse("accounts:address_delete", args=[address.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Address.objects.filter(pk=address.pk).exists())

    def test_setting_default_address_unsets_previous_default(self):
        first = make_address(self.user, label="Home")
        second = Address.objects.create(
            user=self.user,
            label="Work",
            full_name="Asha Rai",
            phone="+977 980-111-2222",
            street_address="Office Road",
            city="Kathmandu",
            district="Kathmandu",
            province="bagmati",
            country="Nepal",
        )
        self.client.post(reverse("accounts:address_set_default", args=[second.pk]))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

    def test_notifications_can_be_marked_read(self):
        Notification.push(self.user, "Test notification", "Something happened.")
        response = self.client.post(reverse("accounts:notifications_read_all"))
        self.assertRedirects(response, reverse("accounts:notifications"))
        self.assertFalse(self.user.notifications.filter(is_read=False).exists())

    def test_payment_history_only_shows_own_payments(self):
        from apps.payments.models import Payment

        product = make_product()
        order = make_order(user=self.user, product=product)
        Payment.objects.create(order=order, gateway=Payment.Gateway.COD, amount=order.total)
        response = self.client.get(reverse("accounts:payments"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, order.order_number)


class PasswordTests(TestCase):
    def setUp(self):
        self.user = make_user(email="password@example.com")

    def test_password_reset_sends_email(self):
        response = self.client.post(reverse("accounts:password_reset"), {"email": self.user.email})
        self.assertRedirects(response, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("password", mail.outbox[0].subject.lower())

    def test_password_change(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("accounts:password_change"),
            {
                "old_password": DEFAULT_PASSWORD,
                "new_password1": STRONG_PASSWORD,
                "new_password2": STRONG_PASSWORD,
            },
        )
        self.assertRedirects(response, reverse("accounts:profile"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(STRONG_PASSWORD))
