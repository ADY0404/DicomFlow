from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.hostels.models import Hostel, Room
from apps.notifications.models import DirectMessage, PushSubscription, SystemEvent
from apps.notifications.push import send_push_for_event
from apps.tenants.models import Tenancy

User = get_user_model()


class P0PushAndPwaRegressionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@pwa.test",
            password="AdminPassword123!",
            full_name="Admin User",
            role=User.Role.ADMIN,
        )
        self.tenant = User.objects.create_user(
            email="tenant@pwa.test",
            password="TenantPassword123!",
            full_name="Tenant User",
            role=User.Role.TENANT,
        )
        self.hostel = Hostel.objects.create(name="PWA Hostel", has_multiple_floors=False)
        self.room = Room.objects.create(
            hostel=self.hostel,
            floor=None,
            room_number="P1",
            capacity=2,
            rent_per_person=1000,
        )
        self.tenancy = Tenancy.objects.create(
            user=self.tenant,
            room=self.room,
            full_name="Tenant User",
            phone_e164="+233245555555",
            email="tenant@pwa.test",
            guardian_contact="0205555555",
            id_type=Tenancy.IDType.GHANA_CARD,
            id_number="GHA-555555555-5",
            is_confirmed=True,
        )

    def test_manifest_theme_color_and_no_portrait_lock(self):
        resp = self.client.get(reverse("pwa_manifest"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["theme_color"], "#0F766E")
        self.assertNotIn("orientation", data)

    def test_service_worker_sets_badge_and_skips_authenticated_page_cache(self):
        resp = self.client.get(reverse("pwa_sw"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("setAppBadge", body)
        self.assertIn("clearAppBadge", body)
        self.assertIn("/static/pwa/badge-96.png", body)
        self.assertIn("pushsubscriptionchange", body)
        self.assertNotIn("PAGE_CACHE", body)

    @override_settings(VAPID_PUBLIC_KEY="test-pub", VAPID_PRIVATE_KEY="test-priv")
    @patch("apps.notifications.push._send_webpush_payload", return_value=True)
    def test_admin_receives_finance_push_with_badge_title_and_tag(self, mock_send):
        PushSubscription.objects.create(
            user=self.admin,
            endpoint="https://push.example/admin-sub",
            p256dh="key1",
            auth="auth1",
        )
        DirectMessage.objects.create(sender=self.tenant, recipient=self.admin, body="Hello admin")

        ev = SystemEvent.objects.create(
            event_type="PAYMENT",
            audience=SystemEvent.Audience.FINANCE,
            hostel=self.hostel,
            actor=self.tenant,
            title="Payment received: GHc 500.00",
            url="/payments/",
        )
        sent = send_push_for_event(ev)
        self.assertEqual(sent, 1)
        mock_send.assert_called_once()
        payload = mock_send.call_args[0][1]
        self.assertEqual(payload["title"], "Payment Update")
        self.assertEqual(payload["body"], "Payment received: GHc 500.00")
        self.assertTrue(payload["tag"].startswith("hf-payment-"))
        self.assertGreaterEqual(payload["badge"], 1)

    def test_admin_poll_receives_finance_and_admin_events(self):
        SystemEvent.objects.create(
            event_type="PAYMENT",
            audience=SystemEvent.Audience.FINANCE,
            actor=self.tenant,
            title="Finance alert for Admin",
            url="/payments/",
        )
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("notifications:poll"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNotNone(data["latest_event"])
        self.assertEqual(data["latest_event"]["title"], "Finance alert for Admin")

    def test_tenant_portal_has_push_toggle_and_safe_logout_cache_clear(self):
        self.client.force_login(self.tenant)
        resp = self.client.get(reverse("tenants:portal"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "toggleWebPush()")
        self.assertContains(resp, "data-push-label")
        self.assertContains(resp, "hfClearCachesOnLogout()")
        self.assertContains(resp, "apple-touch-icon.png")
