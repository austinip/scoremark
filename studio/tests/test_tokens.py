import base64
import hashlib
import hmac
import struct

from django.test import SimpleTestCase, override_settings

from studio.services.tokens import InvalidToken, issue_token, verify_token


@override_settings(WATERMARK_HMAC_KEYS={1: "a" * 64}, WATERMARK_ACTIVE_KEY_VERSION=1)
class TokenTests(SimpleTestCase):
    def test_signed_token_round_trip(self):
        forensic_id = 5_481_239_887_123
        token = issue_token(forensic_id)
        self.assertEqual(verify_token(token).forensic_id, forensic_id)

    def test_tampered_token_is_rejected(self):
        token = issue_token(5_481_239_887_123)
        replacement = "A" if token[-1] != "A" else "B"
        with self.assertRaises(InvalidToken):
            verify_token(token[:-1] + replacement)

    def test_previous_token_formats_remain_verifiable(self):
        forensic_id = 5_481_239_887_123
        body = struct.pack(">BQ", 1, forensic_id)
        tag = hmac.new(b"a" * 64, b"pdf-hidden-watermark:" + body, hashlib.sha256).digest()[:8]
        raw = body + tag
        old_compact = "SM1-" + base64.urlsafe_b64encode(raw).decode().rstrip("=")
        old_qr = "PHW1-" + base64.b32encode(raw).decode().rstrip("=")
        self.assertEqual(verify_token(old_compact).forensic_id, forensic_id)
        self.assertEqual(verify_token(old_qr).forensic_id, forensic_id)
