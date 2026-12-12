import logging
import re

from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Profile, Role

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
from .permissions import IsAdminOrAbove, user_role
from .serializers import (
    AnomalySerializer,
    AuditLogSerializer,
    AuditSessionSerializer,
    ClaimSerializer,
    ExpiryRuleSerializer,
    PurchaseOrderSerializer,
    PurchaseOrderUploadSerializer,
    ScannedItemSerializer,
    SupplierSerializer,
)
from .services import claims as claim_service
from .services import gemini as gemini_service
from .services import tabular as tabular_service
from .services import tools as tool_exec

logger = logging.getLogger(__name__)


def _log(user, session, event_type, message, sku="", payload=None):
    AuditLog.objects.create(
        session=session,
        user=user,
        role=user_role(user) or "",
        event_type=event_type,
        sku=sku,
        message=message,
        payload=payload or {},
    )


def _get_session(request, pk) -> AuditSession:
    qs = AuditSession.objects.select_related("po__supplier", "auditor__profile", "store")
    # Auditors see only their store's sessions; managers/admins/owners see all.
    role = user_role(request.user)
    if role == Role.AUDITOR:
        store_id = getattr(getattr(request.user, "profile", None), "store_id", None)
        qs = qs.filter(store_id=store_id)
    return qs.get(pk=pk)


def _date_range(qs, params, field="created_at"):
    """Inclusive `from`/`to` date filters (YYYY-MM-DD) on a date/datetime field."""
    date_from = params.get("from")
    date_to = params.get("to")
    if date_from:
        qs = qs.filter(**{f"{field}__date__gte": date_from})
    if date_to:
        qs = qs.filter(**{f"{field}__date__lte": date_to})
    return qs


# ---------------------------------------------------------------------------
# Purchase orders
# ---------------------------------------------------------------------------


class PurchaseOrderListCreateView(APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        qs = PurchaseOrder.objects.select_related("supplier", "store").prefetch_related("items")
        store_id = request.query_params.get("store")
        if store_id:
            qs = qs.filter(store_id=store_id)
        role = user_role(request.user)
        if role == Role.AUDITOR:
            store_id = getattr(getattr(request.user, "profile", None), "store_id", None)
            qs = qs.filter(store_id=store_id)
        return Response(PurchaseOrderSerializer(qs[:100], many=True).data)

    def post(self, request):
        ser = PurchaseOrderUploadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        profile = getattr(request.user, "profile", None)
        store_id = ser.validated_data.get("store_id") or getattr(profile, "store_id", None)
        # Auditors can only file POs under their own assigned store.
        if user_role(request.user) == Role.AUDITOR:
            store_id = getattr(profile, "store_id", None)
        if not store_id:
            return Response({"detail": "No store assigned. Select a store first."}, status=400)

        supplier = None
        if ser.validated_data.get("supplier_id"):
            supplier = Supplier.objects.filter(pk=ser.validated_data["supplier_id"]).first()

        uploaded = ser.validated_data["file"]
        if uploaded.size > 10 * 1024 * 1024:
            return Response({"detail": "File too large (max 10 MB)."}, status=400)
        ctype = uploaded.content_type or ""
        if not (
            ctype == "application/pdf"
            or ctype.startswith("image/")
            or tabular_service.is_tabular(uploaded.name or "", ctype)
        ):
            return Response({"detail": "Only PDF, image, CSV or Excel files are allowed."}, status=400)
        po = PurchaseOrder.objects.create(
            po_number=uploaded.name.rsplit(".", 1)[0].upper().replace("-", " ")[:100] or "PO-UPLOAD",
            supplier=supplier,
            store_id=store_id,
            uploaded_by=request.user,
            file=uploaded,
            status=PurchaseOrder.Status.UPLOADED,
        )

        parsed = self._parse(po, uploaded)
        return Response(
            PurchaseOrderSerializer(po).data,
            status=status.HTTP_201_CREATED,
        ) if not parsed else Response(
            {"po": PurchaseOrderSerializer(po).data, "parsed": parsed},
            status=status.HTTP_201_CREATED,
        )

    def _parse(self, po: PurchaseOrder, uploaded) -> dict:
        uploaded.open()
        try:
            if tabular_service.is_tabular(uploaded.name or "", uploaded.content_type or ""):
                parsed = tabular_service.parse_upload(
                    uploaded.read(), uploaded.name or "", uploaded.content_type or ""
                )
            else:
                parsed = gemini_service.parse_purchase_order(
                    uploaded, uploaded.name, uploaded.content_type or ""
                )
        finally:
            uploaded.close()
        po.parsed_json = parsed or {}

        supplier_data = (parsed or {}).get("supplier") or {}
        if not po.supplier and supplier_data.get("name"):
            po.supplier, _ = Supplier.objects.get_or_create(
                name=supplier_data["name"],
                defaults={
                    "phone": supplier_data.get("phone", ""),
                    "email": supplier_data.get("email", ""),
                    "address": supplier_data.get("address", ""),
                },
            )
        if parsed.get("po_number"):
            po.po_number = str(parsed["po_number"])[:100]

        items = (parsed or {}).get("items") or []
        total = 0
        for it in items:
            qty = int(it.get("expected_qty") or 0)
            total += qty
            POItem.objects.update_or_create(
                po=po,
                sku_code=str(it.get("sku_code") or it.get("name") or "SKU-?")[:100],
                defaults={
                    "name": str(it.get("name") or it.get("sku_code") or "")[:255],
                    "expected_qty": qty,
                    "unit": str(it.get("unit") or "units")[:50],
                    "expected_exp": str(it.get("expected_exp") or "")[:20],
                    "min_shelf_life_days": it.get("min_shelf_life_days"),
                },
            )
        po.expected_total = total
        po.raw_text = json_safe(parsed)
        po.status = PurchaseOrder.Status.PARSED if items else PurchaseOrder.Status.UPLOADED
        po.save()

        _log(
            po.uploaded_by,
            None,
            AuditLog.Event.PO_INGESTED,
            f"PO #{po.po_number} ingested from {po.supplier.name if po.supplier else 'unknown supplier'}",
            payload={"po_id": po.pk, "items": len(items), "expected_total": total},
        )
        return parsed

    # expose helper for re-parse action
    @staticmethod
    def parse_po(po: PurchaseOrder) -> dict:
        view = PurchaseOrderListCreateView()
        if po.file:
            po.file.open()
            try:
                return view._parse(po, po.file)
            finally:
                po.file.close()
        return {}


class PurchaseOrderDetailView(APIView):
    def get(self, request, pk):
        qs = PurchaseOrder.objects.prefetch_related("items", "supplier")
        if user_role(request.user) == Role.AUDITOR:
            qs = qs.filter(store_id=getattr(getattr(request.user, "profile", None), "store_id", None))
        po = qs.get(pk=pk)
        return Response(PurchaseOrderSerializer(po).data)

    def post(self, request, pk):
        """Actions: verify | reparse."""
        qs = PurchaseOrder.objects.all()
        if user_role(request.user) == Role.AUDITOR:
            qs = qs.filter(store_id=getattr(getattr(request.user, "profile", None), "store_id", None))
        po = qs.get(pk=pk)
        action = request.data.get("action")
        if action == "verify":
            po.status = PurchaseOrder.Status.VERIFIED
            po.save(update_fields=["status"])
        elif action == "reparse" and po.file:
            PurchaseOrderListCreateView.parse_po(po)
        return Response(PurchaseOrderSerializer(po).data)

    def delete(self, request, pk):
        qs = PurchaseOrder.objects.all()
        if user_role(request.user) == Role.AUDITOR:
            qs = qs.filter(store_id=getattr(getattr(request.user, "profile", None), "store_id", None))
        po = qs.get(pk=pk)
        po.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def json_safe(obj):
    import json

    return json.dumps(obj, default=str)[:20000]


# ---------------------------------------------------------------------------
# Audit sessions
# ---------------------------------------------------------------------------


class AuditSessionListCreateView(APIView):
    def get(self, request):
        qs = AuditSession.objects.select_related("po__supplier", "auditor__profile", "store")
        role = user_role(request.user)
        if role == Role.AUDITOR:
            qs = qs.filter(store_id=getattr(getattr(request.user, "profile", None), "store_id", None))
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        return Response(AuditSessionSerializer(qs[:100], many=True).data)

    def post(self, request):
        po_id = request.data.get("po_id")
        po_qs = PurchaseOrder.objects.select_related("supplier")
        if user_role(request.user) == Role.AUDITOR:
            po_qs = po_qs.filter(
                store_id=getattr(getattr(request.user, "profile", None), "store_id", None)
            )
        po = po_qs.get(pk=po_id)
        # Reuse an in-progress session for this PO instead of stacking duplicates.
        existing = AuditSession.objects.filter(
            po=po, auditor=request.user, status=AuditSession.Status.ACTIVE
        ).first()
        if existing:
            return Response(AuditSessionSerializer(existing).data)
        profile = getattr(request.user, "profile", None)
        session = AuditSession.objects.create(
            po=po,
            auditor=request.user,
            store=po.store,
            language=request.data.get("language")
            or getattr(profile, "language", "en")
            or "en",
        )
        # Seed scanned items from PO so the tally bar starts at zero per SKU.
        for item in po.items.all():
            ScannedItem.objects.create(
                session=session,
                po_item=item,
                sku_code=item.sku_code,
                name=item.name,
            )
        _log(
            request.user, session, AuditLog.Event.OTHER,
            f"Audit session started for PO #{po.po_number}",
        )
        return Response(
            AuditSessionSerializer(session).data, status=status.HTTP_201_CREATED
        )


class AuditSessionDetailView(APIView):
    def get(self, request, pk):
        session = _get_session(request, pk)
        return Response(AuditSessionSerializer(session).data)


class SessionCountView(APIView):
    """Manual / spoken count adjustment (Screen 12 partial-box handling)."""

    def post(self, request, pk):
        session = _get_session(request, pk)
        if session.status == AuditSession.Status.COMPLETED:
            return Response({"detail": "Session completed."}, status=400)
        data = request.data
        result = tool_exec.log_inventory_item(session, request.user, {
            "sku_code": data.get("sku_code"),
            "qty_verified": data.get("qty_verified"),
            "qty_damaged": data.get("qty_damaged"),
            "qty_missing": data.get("qty_missing"),
            "batch": data.get("batch"),
            "expiry": data.get("expiry"),
        })
        return Response({"result": result, "session": AuditSessionSerializer(session).data})


class SessionScanView(APIView):
    """QR/barcode scan — resolves SKU, batch, expiry and saves to DB (Screen 4)."""

    def post(self, request, pk):
        session = _get_session(request, pk)
        payload = (request.data.get("qr_payload") or "").strip()
        sku = (request.data.get("sku_code") or "").strip()
        if not payload and not sku:
            return Response({"detail": "qr_payload or sku_code required."}, status=400)

        # Try to resolve SKU from PO items by sku_code or QR payload match.
        po_items = list(session.po.items.all())
        matched = None
        for pi in po_items:
            if sku and pi.sku_code.lower() == sku.lower():
                matched = pi
                break
            if payload and pi.sku_code.lower() in payload.lower():
                matched = pi
                break
        if not matched and payload:
            # Barcode payloads may embed the SKU as a token — try exact token match.
            for token in re.findall(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*", payload):
                for pi in po_items:
                    if pi.sku_code.lower() == token.lower():
                        matched = pi
                        break
                if matched:
                    break

        effective_sku = matched.sku_code if matched else (sku or payload[:100])
        item = ScannedItem.objects.filter(session=session, sku_code=effective_sku).first()
        if not item:
            item = ScannedItem.objects.create(
                session=session,
                po_item=matched,
                sku_code=effective_sku,
                name=matched.name if matched else (sku or payload[:255]),
                qr_payload=payload,
            )
        else:
            item.qr_payload = payload or item.qr_payload
            if matched and not item.po_item:
                item.po_item = matched

        if request.data.get("batch"):
            item.batch = request.data["batch"]
        if request.data.get("expiry"):
            item.expiry = request.data["expiry"]
        qty_raw = request.data.get("qty_verified")
        if qty_raw in (None, ""):
            # A scan with no explicit qty counts as one verified unit.
            item.qty_verified += 1
        else:
            try:
                item.qty_verified = int(float(qty_raw))
            except (TypeError, ValueError):
                return Response({"detail": "qty_verified must be a number."}, status=400)
        item.save()

        _log(
            request.user, session, AuditLog.Event.QR_SCANNED,
            f"QR verified — {item.name or item.sku_code} saved to DB",
            sku=item.sku_code,
            payload={"qr": payload[:500], "batch": item.batch, "expiry": item.expiry},
        )
        return Response({
            "item": ScannedItemSerializer(item).data,
            "matched_po_item": bool(matched),
        })


class SessionAnomalyView(APIView):
    def post(self, request, pk):
        session = _get_session(request, pk)
        photo = request.FILES.get("photo")
        if photo:
            if photo.size > 5 * 1024 * 1024:
                return Response({"detail": "Photo too large (max 5 MB)."}, status=400)
            if not (photo.content_type or "").startswith("image/"):
                return Response({"detail": "Only image files are allowed."}, status=400)
        ser = AnomalySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        anomaly = ser.save(session=session)
        if ser.validated_data.get("item"):
            item = ser.validated_data["item"]
            if anomaly.anomaly_type == Anomaly.Type.DAMAGED:
                item.qty_damaged = max(item.qty_damaged, 1)
            elif anomaly.anomaly_type == Anomaly.Type.SHORT:
                item.qty_missing = max(item.qty_missing, 1)
            item.save()
        _log(
            request.user, session, AuditLog.Event.ANOMALY_FLAGGED,
            f"{anomaly.anomaly_type} ({anomaly.severity}): {anomaly.description[:160]}",
            sku=anomaly.item.sku_code if anomaly.item else "",
            payload={"anomaly_id": anomaly.pk},
        )
        return Response(AnomalySerializer(anomaly).data, status=status.HTTP_201_CREATED)


class SessionReconciliationView(APIView):
    """PO vs physical stock comparison (Screen 7)."""

    def get(self, request, pk):
        session = _get_session(request, pk)
        po_items = {i.sku_code: i for i in session.po.items.all()}
        scanned = {i.sku_code: i for i in session.scanned_items.all()}

        rows = []
        total_expected = total_counted = total_matched = 0
        discrepancies = []
        claim_value = 0

        for sku, pi in po_items.items():
            s = scanned.get(sku)
            expected = pi.expected_qty
            counted = s.qty_verified if s else 0
            damaged = s.qty_damaged if s else 0
            missing = s.qty_missing if s else 0
            matched_qty = min(counted, expected)
            diff = expected - counted - damaged - missing
            total_expected += expected
            total_counted += counted
            total_matched += matched_qty
            row = {
                "sku_code": sku,
                "name": pi.name,
                "expected": expected,
                "counted": counted,
                "damaged": damaged,
                "missing": missing,
                "match_pct": round(100 * matched_qty / expected, 1) if expected else 0,
                "status": "ok" if diff <= 0 and damaged == 0 else ("short" if diff > 0 else "flagged"),
            }
            if row["status"] != "ok":
                discrepancies.append(row)
            rows.append(row)

        # Anomalies that aren't tied to a PO row still count toward claim value.
        anomalies = session.anomalies.all()
        damaged_units = sum(r["damaged"] for r in rows)
        missing_units = sum(max(r["missing"], 0) for r in rows) + sum(
            1 for a in anomalies if a.anomaly_type == Anomaly.Type.SHORT
        )

        return Response({
            "session_id": session.pk,
            "po_number": session.po.po_number,
            "supplier": session.po.supplier.name if session.po.supplier else "",
            "rows": rows,
            "totals": {
                "expected": total_expected,
                "verified": total_counted,
                "matched": total_matched,
                "damaged": damaged_units,
                "missing": missing_units,
                "discrepancy_units": total_expected - total_counted,
            },
            "discrepancies": discrepancies,
            "anomaly_count": anomalies.count(),
            "estimated_claim_value": float(claim_value),
        })


class SessionEndView(APIView):
    def post(self, request, pk):
        session = _get_session(request, pk)
        session.status = AuditSession.Status.COMPLETED
        session.ended_at = timezone.now()
        session.save(update_fields=["status", "ended_at"])
        po = session.po
        if po.status == PurchaseOrder.Status.AUDITED or session.claims.filter(status=Claim.Status.SENT).exists():
            po.status = PurchaseOrder.Status.AUDITED
            po.save(update_fields=["status"])
        _log(
            request.user, session, AuditLog.Event.SESSION_END,
            "Audit session completed and synced check queued",
        )
        return Response(AuditSessionSerializer(session).data)


class SessionSyncView(APIView):
    """Mark session as synced to cloud DB (Screen 9/13)."""

    def post(self, request, pk):
        session = _get_session(request, pk)
        session.synced = True
        if session.status == AuditSession.Status.COMPLETED:
            session.status = AuditSession.Status.SYNCED
        session.save(update_fields=["synced", "status"])
        return Response({"synced": True, "status": session.status})


class VoiceTurnView(APIView):
    """One turn of the Gemini agent loop driven by a speech transcript."""

    def post(self, request, pk):
        session = _get_session(request, pk)
        text = (request.data.get("text") or "").strip()
        if not text:
            return Response({"detail": "text required"}, status=400)
        try:
            result = gemini_service.run_agent_turn(session, request.user, text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Agent turn failed: %s", exc)
            return Response({
                "reply": "Drishti is busy right now (AI service high demand). Please try again in a moment.",
                "actions": [],
                "session": AuditSessionSerializer(session).data,
            })
        return Response({
            "reply": result["reply"],
            "actions": result["actions"],
            "session": AuditSessionSerializer(session).data,
        })


class FrameView(APIView):
    """Accept a JPEG frame (base64) for vision analysis — 1 FPS pipeline."""

    def post(self, request, pk):
        session = _get_session(request, pk)
        image_b64 = request.data.get("image") or ""
        if not image_b64:
            return Response({"detail": "image (base64 jpeg) required"}, status=400)
        po_context = {
            "po_number": session.po.po_number,
            "items": [
                {"sku": i.sku_code, "name": i.name, "expected": i.expected_qty}
                for i in session.po.items.all()
            ],
            "tally": AuditSessionSerializer(session).data["items"],
        }
        analysis = gemini_service.analyze_frame(image_b64, po_context, session.language)

        # Persist anomalies the vision pass reported.
        created = []
        for a in analysis.get("anomalies", [])[:5]:
            anomaly = Anomaly.objects.create(
                session=session,
                anomaly_type=a.get("type", "other") if a.get("type") in dict(Anomaly.Type.choices) else "other",
                severity=a.get("severity", "medium") if a.get("severity") in dict(Anomaly.Severity.choices) else "medium",
                description=a.get("description", "")[:500],
            )
            created.append(anomaly.pk)
            _log(
                request.user, session, AuditLog.Event.ANOMALY_FLAGGED,
                f"Vision flag: {anomaly.description[:140]}",
                payload={"anomaly_id": anomaly.pk, "source": "vision"},
            )
        return Response({
            "analysis": analysis,
            "anomaly_ids": created,
            "spoken_summary": analysis.get("spoken_summary", ""),
        })


# ---------------------------------------------------------------------------
# Claims
# ---------------------------------------------------------------------------


class ClaimListView(APIView):
    def get(self, request):
        qs = Claim.objects.select_related(
            "session__po", "session__auditor", "session__store", "supplier"
        )
        role = user_role(request.user)
        if role == Role.AUDITOR:
            qs = qs.filter(session__auditor=request.user)
        session_id = request.query_params.get("session")
        if session_id:
            qs = qs.filter(session_id=session_id)
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(summary__icontains=q)
                | Q(recipient_name__icontains=q)
                | Q(supplier__name__icontains=q)
                | Q(po__po_number__icontains=q)
            )
        qs = _date_range(qs, request.query_params)
        return Response(ClaimSerializer(qs[:500], many=True).data)


class AnomalyListView(APIView):
    """Flat anomaly feed for the Audit Trail screen (date-range + search)."""

    def get(self, request):
        qs = Anomaly.objects.select_related(
            "session__po", "session__auditor", "session__store", "item"
        )
        role = user_role(request.user)
        if role == Role.AUDITOR:
            qs = qs.filter(session__auditor=request.user)
        session_id = request.query_params.get("session")
        if session_id:
            qs = qs.filter(session_id=session_id)
        anomaly_type = request.query_params.get("type")
        if anomaly_type:
            qs = qs.filter(anomaly_type=anomaly_type)
        severity = request.query_params.get("severity")
        if severity:
            qs = qs.filter(severity=severity)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(description__icontains=q)
                | Q(item__sku_code__icontains=q)
                | Q(item__name__icontains=q)
                | Q(session__po__po_number__icontains=q)
            )
        qs = _date_range(qs, request.query_params)
        return Response(AnomalySerializer(qs[:500], many=True).data)


class ClaimCreateView(APIView):
    """Draft a claim manually or via the agent tool."""

    def post(self, request, pk):
        session = _get_session(request, pk)
        result = tool_exec.draft_supplier_claim(session, request.user, request.data)
        if "error" in result:
            return Response(result, status=400)
        claim = Claim.objects.get(pk=result["claim_id"])
        return Response(ClaimSerializer(claim).data, status=status.HTTP_201_CREATED)


class ClaimConfirmView(APIView):
    """Spoken confirmation gate (Screen 8). Manager+ role required to confirm
    someone else's claim; the auditor who drafted it may also confirm."""

    def post(self, request, claim_id):
        claim = Claim.objects.select_related("session", "po__supplier").get(pk=claim_id)
        phrase = (request.data.get("phrase") or request.data.get("confirmation_phrase") or "").strip()
        role = user_role(request.user)
        is_owner_of_session = claim.session.auditor_id == request.user.id
        if role not in {Role.MANAGER, Role.ADMIN, Role.OWNER} and not is_owner_of_session:
            return Response({"detail": "Not allowed to confirm claims."}, status=403)

        # Accept common affirmative phrases across languages.
        affirmative = {"haan", "haan bhej do", "ha", "yes", "confirm", "send", "ok", "theek hai"}
        normalized = phrase.lower().strip(".! ")
        if normalized not in affirmative and not normalized.startswith(("haan", "yes", "confirm", "send")):
            return Response(
                {"detail": "Confirmation phrase not recognised. Speak 'Haan, bhej do' to confirm."},
                status=400,
            )

        claim.voice_confirmed = True
        claim.confirmation_phrase = phrase
        claim.status = Claim.Status.CONFIRMED
        claim.confirmed_at = timezone.now()
        claim.save()
        _log(
            request.user, claim.session, AuditLog.Event.VOICE_CONFIRMATION,
            f"Spoken confirmation: '{phrase}' — claim #{claim.pk} verified",
            payload={"claim_id": claim.pk, "phrase": phrase},
        )
        return Response(ClaimSerializer(claim).data)


def _claim_accessible(request, claim) -> bool:
    """Manager+ or the auditor who owns the claim's session."""
    role = user_role(request.user)
    if role in {Role.MANAGER, Role.ADMIN, Role.OWNER}:
        return True
    return claim.session.auditor_id == request.user.id


class ClaimSendView(APIView):
    def post(self, request, claim_id):
        claim = Claim.objects.select_related("session", "po__supplier").get(pk=claim_id)
        if not _claim_accessible(request, claim):
            return Response({"detail": "Not allowed to send this claim."}, status=403)
        if claim.status != Claim.Status.CONFIRMED:
            return Response({"detail": "Claim must be voice-confirmed first."}, status=400)
        try:
            result = claim_service.dispatch_claim(claim, request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response(result)


class ClaimCancelView(APIView):
    def post(self, request, claim_id):
        claim = Claim.objects.select_related("session").get(pk=claim_id)
        if not _claim_accessible(request, claim):
            return Response({"detail": "Not allowed to cancel this claim."}, status=403)
        if claim.status == Claim.Status.SENT:
            return Response({"detail": "Sent claims cannot be cancelled."}, status=400)
        claim.status = Claim.Status.CANCELLED
        claim.save(update_fields=["status"])
        return Response(ClaimSerializer(claim).data)


# ---------------------------------------------------------------------------
# Audit log & settings
# ---------------------------------------------------------------------------


class AuditLogListView(APIView):
    """Role-filtered immutable audit trail (Screen 10)."""

    def get(self, request):
        qs = AuditLog.objects.select_related("user", "session")
        role = user_role(request.user)
        if role == Role.AUDITOR:
            qs = qs.filter(user=request.user)
        event = request.query_params.get("event")
        sku = request.query_params.get("sku")
        session_id = request.query_params.get("session")
        date = request.query_params.get("date")
        if event:
            qs = qs.filter(event_type=event)
        if sku:
            qs = qs.filter(sku__icontains=sku)
        if session_id:
            qs = qs.filter(session_id=session_id)
        if date:
            qs = qs.filter(created_at__date=date)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(message__icontains=q)
                | Q(sku__icontains=q)
                | Q(user__username__icontains=q)
            )
        qs = _date_range(qs, request.query_params)
        return Response(AuditLogSerializer(qs[:1000], many=True).data)


class ExpiryRuleView(APIView):
    permission_classes = [IsAuthenticated, IsAdminOrAbove]

    def get(self, request):
        store_id = request.query_params.get("store") or getattr(
            getattr(request.user, "profile", None), "store_id", None
        )
        rule = ExpiryRule.objects.filter(store_id=store_id).first()
        if not rule and store_id:
            rule = ExpiryRule.objects.create(
                store_id=store_id, threshold_days=30, applies_to="All Inbound Shipments"
            )
        return Response(ExpiryRuleSerializer(rule).data if rule else {"threshold_days": 30})

    def put(self, request):
        store_id = request.data.get("store") or getattr(
            getattr(request.user, "profile", None), "store_id", None
        )
        if not store_id:
            return Response({"detail": "store required"}, status=400)
        rule, _ = ExpiryRule.objects.get_or_create(
            store_id=store_id,
            defaults={"threshold_days": 30, "applies_to": "All Inbound Shipments"},
        )
        ser = ExpiryRuleSerializer(rule, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        _log(request.user, None, AuditLog.Event.SETTINGS_CHANGED,
             f"Expiry threshold set to {rule.threshold_days} days")
        return Response(ser.data)


class DashboardView(APIView):
    """Summary stats for the welcome/dashboard screen."""

    def get(self, request):
        role = user_role(request.user)
        sessions = AuditSession.objects.all()
        pos = PurchaseOrder.objects.all()
        if role == Role.AUDITOR:
            store_id = getattr(getattr(request.user, "profile", None), "store_id", None)
            sessions = sessions.filter(store_id=store_id)
            pos = pos.filter(store_id=store_id)
        return Response({
            "active_sessions": sessions.filter(status=AuditSession.Status.ACTIVE).count(),
            "pending_pos": pos.exclude(status=PurchaseOrder.Status.AUDITED).count(),
            "total_items_audited": ScannedItem.objects.filter(session__in=sessions).aggregate(
                t=Sum("qty_verified")
            )["t"] or 0,
            "open_claims": Claim.objects.filter(
                session__in=sessions, status__in=[Claim.Status.DRAFT, Claim.Status.CONFIRMED]
            ).count(),
            "anomalies_today": Anomaly.objects.filter(
                session__in=sessions, created_at__date=timezone.localdate()
            ).count(),
        })
