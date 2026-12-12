from rest_framework import serializers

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


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = ["id", "name", "phone", "email", "address"]


class POItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = POItem
        fields = [
            "id", "sku_code", "name", "expected_qty", "unit",
            "expected_exp", "min_shelf_life_days",
        ]


class PurchaseOrderSerializer(serializers.ModelSerializer):
    supplier = SupplierSerializer(read_only=True)
    items = POItemSerializer(many=True, read_only=True)
    item_count = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrder
        fields = [
            "id", "po_number", "supplier", "store", "uploaded_by", "status",
            "expected_total", "created_at", "parsed_json", "items", "item_count",
        ]
        read_only_fields = fields

    def get_item_count(self, obj):
        return obj.items.count()


class PurchaseOrderUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    store_id = serializers.IntegerField(required=False)
    supplier_id = serializers.IntegerField(required=False, allow_null=True)


class ScannedItemSerializer(serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    qty_total = serializers.IntegerField(read_only=True)
    expected_qty = serializers.SerializerMethodField()

    class Meta:
        model = ScannedItem
        fields = [
            "id", "sku_code", "name", "batch", "expiry",
            "qty_verified", "qty_damaged", "qty_missing", "qty_total",
            "expected_qty", "status", "last_update",
        ]
        read_only_fields = ["id", "last_update"]

    def get_expected_qty(self, obj):
        return obj.po_item.expected_qty if obj.po_item else None


class AnomalySerializer(serializers.ModelSerializer):
    sku_code = serializers.CharField(source="item.sku_code", read_only=True, default="")
    item_name = serializers.CharField(source="item.name", read_only=True, default="")
    po_number = serializers.CharField(source="session.po.po_number", read_only=True, default="")
    auditor = serializers.CharField(source="session.auditor.username", read_only=True, default="")
    session_status = serializers.CharField(source="session.status", read_only=True, default="")

    class Meta:
        model = Anomaly
        fields = [
            "id", "session", "session_status", "anomaly_type", "severity",
            "description", "photo", "created_at", "item", "sku_code",
            "item_name", "po_number", "auditor",
        ]
        read_only_fields = ["id", "created_at"]


class AuditSessionSerializer(serializers.ModelSerializer):
    po_number = serializers.CharField(source="po.po_number", read_only=True)
    supplier_name = serializers.SerializerMethodField()
    auditor_name = serializers.SerializerMethodField()
    items = ScannedItemSerializer(source="scanned_items", many=True, read_only=True)
    anomalies = AnomalySerializer(many=True, read_only=True)
    claims = serializers.SerializerMethodField()

    class Meta:
        model = AuditSession
        fields = [
            "id", "po", "po_number", "supplier_name", "auditor_name", "store",
            "status", "started_at", "ended_at", "language", "synced",
            "items", "anomalies", "claims",
        ]
        read_only_fields = fields

    def get_supplier_name(self, obj):
        return obj.po.supplier.name if obj.po.supplier else ""

    def get_auditor_name(self, obj):
        return obj.auditor.get_full_name() or obj.auditor.username if obj.auditor else ""

    def get_claims(self, obj):
        return ClaimSerializer(obj.claims.all(), many=True).data


class ClaimSerializer(serializers.ModelSerializer):
    po_number = serializers.CharField(source="po.po_number", read_only=True, default="")
    supplier_name = serializers.CharField(source="supplier.name", read_only=True, default="")
    auditor = serializers.CharField(source="session.auditor.username", read_only=True, default="")
    store_name = serializers.CharField(source="session.store.name", read_only=True, default="")

    class Meta:
        model = Claim
        fields = [
            "id", "session", "po", "po_number", "supplier", "supplier_name",
            "auditor", "store_name", "recipient_name", "recipient_phone",
            "recipient_email", "summary", "amount", "items_json", "voice_confirmed",
            "confirmation_phrase", "status", "created_at", "confirmed_at", "sent_at",
        ]
        read_only_fields = ["id", "created_at", "confirmed_at", "sent_at", "status"]


class AuditLogSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True, default="")

    class Meta:
        model = AuditLog
        fields = [
            "id", "session", "user", "username", "role", "event_type", "sku",
            "message", "payload", "created_at",
        ]
        read_only_fields = fields


class ExpiryRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExpiryRule
        fields = ["id", "store", "threshold_days", "applies_to", "updated_at"]
        read_only_fields = ["id", "updated_at"]


class ReconciliationSerializer(serializers.Serializer):
    po = PurchaseOrderSerializer()
    items = serializers.ListField()
    totals = serializers.DictField()
