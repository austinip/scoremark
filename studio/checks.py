from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


@register(Tags.security)
def production_secrets_check(app_configs, **kwargs):
    issues = []
    if settings.IS_PRODUCTION:
        if settings.SECRET_KEY == "development-only-change-me":
            issues.append(Error("A production SECRET_KEY is required.", id="studio.E001"))
        if any(value == settings.SECRET_KEY + ":watermark:v1" for value in settings.WATERMARK_HMAC_KEYS.values()):
            issues.append(Error("A separate WATERMARK_HMAC_KEY_V1 is required.", id="studio.E002"))
    elif any(len(value.encode()) < 32 for value in settings.WATERMARK_HMAC_KEYS.values()):
        issues.append(Warning("Watermark HMAC keys should be at least 32 bytes.", id="studio.W001"))
    return issues
