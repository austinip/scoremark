from pathlib import Path

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from .models import BuyerCopy


def validate_size(upload):
    if upload.size > settings.MAX_UPLOAD_BYTES:
        raise ValidationError(f"File is larger than the {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")


def validate_pdf(upload):
    validate_size(upload)
    if Path(upload.name).suffix.lower() != ".pdf":
        raise ValidationError("Upload a PDF file.")
    header = upload.read(5)
    upload.seek(0)
    if header != b"%PDF-":
        raise ValidationError("This file does not have a valid PDF header.")


class GenerateForm(forms.Form):
    pdf = forms.FileField(validators=[validate_pdf], help_text="Final, unsigned PDF. Maximum 50 MB.")
    buyer_name = forms.CharField(max_length=160)
    purchase_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    licensed_copies = forms.IntegerField(
        min_value=1,
        max_value=999,
        initial=1,
        label="Copies purchased",
        help_text="The number of printed or digital copies covered by this license.",
    )
    mark_style = forms.ChoiceField(
        choices=BuyerCopy.MarkStyle.choices,
        initial=BuyerCopy.MarkStyle.COMPACT,
        label="Machine-readable mark",
        help_text="Compact barcode is the shortest option; QR is square.",
    )
    mark_placement = forms.ChoiceField(
        choices=BuyerCopy.MarkPlacement.choices,
        initial=BuyerCopy.MarkPlacement.AUTO,
        label="Mark placement",
        help_text="Automatic chooses the quietest edge separately on every page.",
    )
    mark_size = forms.ChoiceField(
        choices=BuyerCopy.MarkSize.choices,
        initial=BuyerCopy.MarkSize.SMALL,
        label="Mark size",
        help_text="Tiny is least visible, but needs a clearer or larger screenshot to recover.",
    )

    def clean_buyer_name(self):
        return " ".join(self.cleaned_data["buyer_name"].split())



class InvestigateForm(forms.Form):
    file = forms.FileField(help_text="Upload a personalized PDF, PNG, or JPEG.")

    def clean_file(self):
        upload = self.cleaned_data["file"]
        validate_size(upload)
        suffix = Path(upload.name).suffix.lower()
        if suffix not in {".pdf", ".png", ".jpg", ".jpeg"}:
            raise ValidationError("Upload a PDF, PNG, or JPEG file.")
        header = upload.read(12)
        upload.seek(0)
        signatures = {
            ".pdf": header.startswith(b"%PDF-"),
            ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
            ".jpg": header.startswith(b"\xff\xd8\xff"),
            ".jpeg": header.startswith(b"\xff\xd8\xff"),
        }
        if not signatures[suffix]:
            raise ValidationError("The file contents do not match its extension.")
        return upload


class PreviewSettingsForm(forms.ModelForm):
    class Meta:
        model = BuyerCopy
        fields = ("mark_style", "mark_placement", "mark_size")
        labels = {
            "mark_style": "Machine-readable mark",
            "mark_placement": "Mark placement",
            "mark_size": "Mark size",
        }
        help_texts = {
            "mark_style": "Compact barcode is the shortest option; QR is square.",
            "mark_placement": "Automatic chooses the quietest edge separately on every page.",
            "mark_size": "Tiny is least visible, but needs a clearer or larger screenshot to recover.",
        }


class SecureLoginForm(forms.Form):
    username = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "username"}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    code = forms.CharField(max_length=32, required=False, label="Authenticator or recovery code")


class EnrollTOTPForm(forms.Form):
    code = forms.CharField(min_length=6, max_length=6, label="6-digit authenticator code")
