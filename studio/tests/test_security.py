import time

from django.contrib.auth import get_user_model
from django.test import TestCase

from studio.models import AdminSecurity
from studio.security import generate_recovery_codes, totp_at, verify_totp


class SecurityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", password="a-very-long-password", is_staff=True)
        self.security = AdminSecurity.objects.create(
            user=self.user, totp_secret="JBSWY3DPEHPK3PXP", confirmed=True
        )

    def test_totp_cannot_be_replayed(self):
        code = totp_at(self.security.totp_secret, int(time.time() // 30))
        self.assertTrue(verify_totp(self.security, code))
        self.assertFalse(verify_totp(self.security, code))

    def test_recovery_codes_are_hashed(self):
        codes = generate_recovery_codes(self.security, count=2)
        records = list(self.security.recovery_codes.all())
        self.assertEqual(len(records), 2)
        self.assertNotIn(codes[0], records[0].code_hash)
