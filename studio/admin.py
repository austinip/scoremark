from django.contrib import admin

from .models import AdminSecurity, BuyerCopy, Investigation, ProcessingJob, RecoveryCode


@admin.register(BuyerCopy)
class BuyerCopyAdmin(admin.ModelAdmin):
    list_display = ("buyer_name", "order_id", "licensed_copies", "purchase_date", "page_count", "created_at")
    search_fields = ("buyer_name", "order_id", "id")
    readonly_fields = ("id", "input_sha256", "output_sha256", "created_at")


@admin.register(Investigation)
class InvestigationAdmin(admin.ModelAdmin):
    list_display = ("state", "matched_copy", "confidence", "pages_decoded", "created_at")
    list_filter = ("state",)
    readonly_fields = ("uploaded_sha256", "evidence", "created_at")


admin.site.register(ProcessingJob)
admin.site.register(AdminSecurity)
admin.site.register(RecoveryCode)
