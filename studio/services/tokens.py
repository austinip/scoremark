import base64
import hashlib
import hmac
import struct
from dataclasses import dataclass

from django.conf import settings


PREFIX = "SM3-"
COMPACT_PREFIX = "SM2-"
OLD_COMPACT_PREFIX = "SM1-"
LEGACY_PREFIX = "PHW1-"
# A 48-bit HMAC gives a 1-in-281-trillion forgery probability while keeping
# the print edge code short. The decoder retains the prior 64-bit formats.
TAG_BYTES = 6
OLD_TAG_BYTES = 8


class InvalidToken(ValueError):
    pass


@dataclass(frozen=True)
class VerifiedToken:
    forensic_id: int
    key_version: int


def issue_token(forensic_id, key_version=None):
    key_version = key_version or settings.WATERMARK_ACTIVE_KEY_VERSION
    try:
        key = settings.WATERMARK_HMAC_KEYS[key_version].encode("utf-8")
    except KeyError as exc:
        raise InvalidToken(f"Unknown watermark key version {key_version}") from exc
    if not 0 <= key_version <= 99:
        raise InvalidToken("Numeric mark format supports key versions 0-99")
    body = f"{key_version:02d}{int(forensic_id):019d}"
    digest = hmac.new(key, b"pdf-hidden-watermark:v3:" + body.encode("ascii"), hashlib.sha256).digest()
    tag = int.from_bytes(digest[:8], "big") % 1_000_000_000_000_000
    return PREFIX + body + f"{tag:015d}"


def verify_token(value):
    if not isinstance(value, str) or not value.startswith((PREFIX, COMPACT_PREFIX, OLD_COMPACT_PREFIX, LEGACY_PREFIX)):
        raise InvalidToken("Unrecognized token prefix")
    if value.startswith(PREFIX):
        encoded = value[len(PREFIX):].strip()
        if len(encoded) != 36 or not encoded.isdigit():
            raise InvalidToken("Invalid numeric token")
        key_version = int(encoded[:2])
        forensic_id = int(encoded[2:21])
        supplied = encoded[21:]
        key_text = settings.WATERMARK_HMAC_KEYS.get(key_version)
        if not key_text:
            raise InvalidToken("Unknown token key version")
        expected_digest = hmac.new(
            key_text.encode("utf-8"),
            b"pdf-hidden-watermark:v3:" + encoded[:21].encode("ascii"),
            hashlib.sha256,
        ).digest()
        expected = f"{int.from_bytes(expected_digest[:8], 'big') % 1_000_000_000_000_000:015d}"
        if not hmac.compare_digest(supplied, expected):
            raise InvalidToken("Token signature does not match")
        return VerifiedToken(forensic_id=forensic_id, key_version=key_version)
    is_legacy = value.startswith(LEGACY_PREFIX)
    is_old_compact = value.startswith(OLD_COMPACT_PREFIX)
    prefix = LEGACY_PREFIX if is_legacy else OLD_COMPACT_PREFIX if is_old_compact else COMPACT_PREFIX
    tag_bytes = OLD_TAG_BYTES if is_legacy or is_old_compact else TAG_BYTES
    encoded = value[len(prefix):].strip()
    try:
        if is_legacy:
            encoded = encoded.upper()
            raw = base64.b32decode(encoded + "=" * ((8 - len(encoded) % 8) % 8), casefold=True)
            canonical = base64.b32encode(raw).decode("ascii").rstrip("=")
        else:
            raw = base64.urlsafe_b64decode(encoded + "=" * ((4 - len(encoded) % 4) % 4))
            canonical = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    except Exception as exc:
        raise InvalidToken("Invalid token encoding") from exc
    if not hmac.compare_digest(encoded, canonical):
        raise InvalidToken("Non-canonical token encoding")
    if len(raw) != 1 + 8 + tag_bytes:
        raise InvalidToken("Invalid token length")
    key_version = raw[0]
    key_text = settings.WATERMARK_HMAC_KEYS.get(key_version)
    if not key_text:
        raise InvalidToken("Unknown token key version")
    body, supplied = raw[:-tag_bytes], raw[-tag_bytes:]
    expected = hmac.new(
        key_text.encode("utf-8"), b"pdf-hidden-watermark:" + body, hashlib.sha256
    ).digest()[:tag_bytes]
    if not hmac.compare_digest(supplied, expected):
        raise InvalidToken("Token signature does not match")
    return VerifiedToken(forensic_id=struct.unpack(">Q", raw[1:9])[0], key_version=key_version)
