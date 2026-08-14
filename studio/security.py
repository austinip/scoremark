import base64
import hashlib
import hmac
import secrets
import struct
import time
from functools import wraps
from urllib.parse import quote

from django.contrib.auth import logout
from django.contrib.auth.hashers import check_password, make_password
from django.shortcuts import redirect
from django.utils import timezone

from .models import RecoveryCode


def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_at(secret, counter):
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{number:06d}"


def verify_totp(security, code, now=None):
    if not code or not code.isdigit() or len(code) != 6:
        return False
    counter = int((now or time.time()) // 30)
    for candidate in range(counter - 1, counter + 2):
        if candidate <= security.last_counter:
            continue
        if hmac.compare_digest(totp_at(security.totp_secret, candidate), code):
            security.last_counter = candidate
            security.save(update_fields=["last_counter"])
            return True
    return False


def provisioning_uri(user, secret):
    label = quote(f"PDF Watermark:{user.username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=PDF%20Watermark&digits=6&period=30"


def generate_recovery_codes(security, count=8):
    RecoveryCode.objects.filter(security=security).delete()
    plain = []
    for _ in range(count):
        code = f"{secrets.token_hex(3).upper()}-{secrets.token_hex(3).upper()}"
        RecoveryCode.objects.create(security=security, code_hash=make_password(code))
        plain.append(code)
    return plain


def consume_recovery_code(security, code):
    normalized = code.strip().upper()
    for record in security.recovery_codes.filter(used_at__isnull=True):
        if check_password(normalized, record.code_hash):
            record.used_at = timezone.now()
            record.save(update_fields=["used_at"])
            return True
    return False


def otp_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("studio:login")
        if not request.session.get("otp_verified"):
            logout(request)
            return redirect("studio:login")
        return view(request, *args, **kwargs)

    return wrapped
