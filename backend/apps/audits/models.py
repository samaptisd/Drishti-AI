from django.db import models

from apps.accounts.models import Profile, Store


class Supplier(models.Model):
    name = models.CharField(max_length=255)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class PurchaseOrder(models.Model):
    class Status(models.TextChoices):
        UPLOADED = "uploaded", "Uploaded"
        PARSED = "parsed", "Parsed"
        VERIFIED = "verified", "Verified"
        AUDITED = "audited", "Audited"

    po_number = models.CharField(max_length=100)
    supplier = models.ForeignKey(
        Supplier, on_delete=models.SET_NULL, null=True, blank=True, related_name="orders"
    )
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="orders")
    uploaded_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, related_name="pos"
    )
    file = models.FileField(upload_to="pos/", null=True, blank=True)
    raw_text = models.TextField(blank=True)
    parsed_json = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.UPLOADED)
    expected_total = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.po_number} ({self.supplier})"


class POItem(models.Model):
    po = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="items")
    sku_code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    expected_qty = models.PositiveIntegerField(default=0)
    unit = models.CharField(max_length=50, default="units")
    expected_exp = models.CharField(max_length=20, blank=True)  # e.g. "08/2027"
    min_shelf_life_days = models.PositiveIntegerField(null=True, blank=True)

    def __str__(self):
        return f"{self.sku_code} {self.name} x{self.expected_qty}"


class ExpiryRule(models.Model):
    """Store-level near-expiry threshold policy (Screen 11)."""

    store = models.OneToOneField(Store, on_delete=models.CASCADE, related_name="expiry_rule")
    threshold_days = models.PositiveIntegerField(default=30)
    applies_to = models.CharField(
        max_length=100, default="All Inbound Shipments"
    )
    updated_at = models.DateTimeField(auto_now=True)


class AuditSession(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        PAUSED = "paused", "Paused"
        COMPLETED = "completed", "Completed"
        SYNCED = "synced", "Synced"

    po = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, related_name="sessions"
    )
    auditor = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, related_name="audit_sessions"
    )
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="sessions")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    language = models.CharField(max_length=20, default="en")
    synced = models.BooleanField(default=False)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"Audit #{self.pk} — {self.po.po_number}"


class ScannedItem(models.Model):
    """Running tally for one SKU inside an audit session."""

    class Status(models.TextChoices):
        COUNTING = "counting", "Counting"
        VERIFIED = "verified", "Verified"
        SHORT = "short", "Short / Missing"
        FLAGGED = "flagged", "Flagged (damaged)"

    session = models.ForeignKey(
        AuditSession, on_delete=models.CASCADE, related_name="scanned_items"
    )
    po_item = models.ForeignKey(
        POItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="scans"
    )
    sku_code = models.CharField(max_length=100)
    name = models.CharField(max_length=255, blank=True)
    batch = models.CharField(max_length=100, blank=True)
    expiry = models.CharField(max_length=20, blank=True)
    qty_verified = models.PositiveIntegerField(default=0)
    qty_damaged = models.PositiveIntegerField(default=0)
    qty_missing = models.PositiveIntegerField(default=0)
    qr_payload = models.TextField(blank=True)
    last_update = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("session", "sku_code")

    @property
    def qty_total(self):
        return self.qty_verified + self.qty_damaged + self.qty_missing

    @property
    def status(self):
        if self.qty_damaged > 0:
            return self.Status.FLAGGED
        if self.qty_missing > 0:
            return self.Status.SHORT
        return self.Status.VERIFIED if self.qty_verified else self.Status.COUNTING

    def __str__(self):
        return f"{self.sku_code}: v{self.qty_verified} d{self.qty_damaged} m{self.qty_missing}"


class Anomaly(models.Model):
    class Type(models.TextChoices):
        DAMAGED = "damaged", "Damaged / Defective"
        NEAR_EXPIRY = "near_expiry", "Near Expiry"
        SHORT = "short", "Short / Missing"
        OTHER = "other", "Other"

    class Severity(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    session = models.ForeignKey(
        AuditSession, on_delete=models.CASCADE, related_name="anomalies"
    )
    item = models.ForeignKey(
        ScannedItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="anomalies"
    )
    anomaly_type = models.CharField(max_length=20, choices=Type.choices)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.MEDIUM)
    description = models.TextField(blank=True)
    photo = models.ImageField(upload_to="anomalies/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.anomaly_type} ({self.severity}) on session {self.session_id}"


class Claim(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Voice Confirmed"
        SENT = "sent", "Sent"
        CANCELLED = "cancelled", "Cancelled"

    session = models.ForeignKey(
        AuditSession, on_delete=models.CASCADE, related_name="claims"
    )
    supplier = models.ForeignKey(
        Supplier, on_delete=models.SET_NULL, null=True, blank=True, related_name="claims"
    )
    po = models.ForeignKey(
        PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True, related_name="claims"
    )
    recipient_name = models.CharField(max_length=255, blank=True)
    recipient_phone = models.CharField(max_length=20, blank=True)
    recipient_email = models.EmailField(blank=True)
    summary = models.TextField(blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    items_json = models.JSONField(default=list, blank=True)
    voice_confirmed = models.BooleanField(default=False)
    confirmation_phrase = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Claim #{self.pk} ₹{self.amount} ({self.status})"


class AuditLog(models.Model):
    """Immutable audit trail (Screen 10)."""

    class Event(models.TextChoices):
        LOGIN = "login", "Login"
        PO_INGESTED = "po_ingested", "PO Ingested"
        QR_SCANNED = "qr_scanned", "QR Scanned"
        ITEM_COUNTED = "item_counted", "Item Counted"
        ANOMALY_FLAGGED = "anomaly_flagged", "Anomaly Flagged"
        VOICE_CONFIRMATION = "voice_confirmation", "Spoken Confirmation"
        CLAIM_SENT = "claim_sent", "Claim Sent"
        SESSION_END = "session_end", "Session End"
        SETTINGS_CHANGED = "settings_changed", "Settings Changed"
        OTHER = "other", "Other"

    session = models.ForeignKey(
        AuditSession, on_delete=models.SET_NULL, null=True, blank=True, related_name="logs"
    )
    user = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, related_name="audit_logs"
    )
    role = models.CharField(max_length=20, blank=True)
    event_type = models.CharField(max_length=30, choices=Event.choices, default=Event.OTHER)
    sku = models.CharField(max_length=100, blank=True)
    message = models.TextField(blank=True)
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.event_type} @ {self.created_at:%H:%M}"
