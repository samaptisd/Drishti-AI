from django.contrib import admin

from .models import (
    Anomaly,
    AuditLog,
    AuditSession,
    Claim,
    ExpiryRule,
    POItem,
    PurchaseOrder,
    ScannedItem,
    Supplier,
)


class POItemInline(admin.TabularInline):
    model = POItem
    extra = 0


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "email")
    search_fields = ("name",)


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = ("po_number", "supplier", "store", "status", "expected_total", "created_at")
    list_filter = ("status", "store")
    inlines = [POItemInline]


class ScannedItemInline(admin.TabularInline):
    model = ScannedItem
    extra = 0


@admin.register(AuditSession)
class AuditSessionAdmin(admin.ModelAdmin):
    list_display = ("id", "po", "auditor", "store", "status", "started_at", "ended_at")
    list_filter = ("status", "store")
    inlines = [ScannedItemInline]


@admin.register(Anomaly)
class AnomalyAdmin(admin.ModelAdmin):
    list_display = ("id", "session", "anomaly_type", "severity", "created_at")
    list_filter = ("anomaly_type", "severity")


@admin.register(Claim)
class ClaimAdmin(admin.ModelAdmin):
    list_display = ("id", "session", "recipient_name", "amount", "status", "created_at")
    list_filter = ("status",)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event_type", "user", "role", "sku", "message")
    list_filter = ("event_type", "role")
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ExpiryRule)
class ExpiryRuleAdmin(admin.ModelAdmin):
    list_display = ("store", "threshold_days", "applies_to", "updated_at")
