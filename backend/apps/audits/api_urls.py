from django.urls import path

from . import views

urlpatterns = [
    # Purchase orders
    path("purchase-orders/", views.PurchaseOrderListCreateView.as_view(), name="po-list"),
    path("purchase-orders/<int:pk>/", views.PurchaseOrderDetailView.as_view(), name="po-detail"),
    # Audit sessions
    path("audit-sessions/", views.AuditSessionListCreateView.as_view(), name="session-list"),
    path("audit-sessions/<int:pk>/", views.AuditSessionDetailView.as_view(), name="session-detail"),
    path("audit-sessions/<int:pk>/count/", views.SessionCountView.as_view(), name="session-count"),
    path("audit-sessions/<int:pk>/scan/", views.SessionScanView.as_view(), name="session-scan"),
    path("audit-sessions/<int:pk>/anomalies/", views.SessionAnomalyView.as_view(), name="session-anomaly"),
    path("audit-sessions/<int:pk>/reconciliation/", views.SessionReconciliationView.as_view(), name="session-recon"),
    path("audit-sessions/<int:pk>/end/", views.SessionEndView.as_view(), name="session-end"),
    path("audit-sessions/<int:pk>/sync/", views.SessionSyncView.as_view(), name="session-sync"),
    path("audit-sessions/<int:pk>/voice/", views.VoiceTurnView.as_view(), name="session-voice"),
    path("audit-sessions/<int:pk>/frame/", views.FrameView.as_view(), name="session-frame"),
    path("audit-sessions/<int:pk>/claims/", views.ClaimCreateView.as_view(), name="session-claims"),
    # Claims
    path("claims/", views.ClaimListView.as_view(), name="claim-list"),
    path("claims/<int:claim_id>/confirm/", views.ClaimConfirmView.as_view(), name="claim-confirm"),
    path("claims/<int:claim_id>/send/", views.ClaimSendView.as_view(), name="claim-send"),
    path("claims/<int:claim_id>/cancel/", views.ClaimCancelView.as_view(), name="claim-cancel"),
    path("anomalies/", views.AnomalyListView.as_view(), name="anomaly-list"),
    # Logs, settings, dashboard
    path("audit-logs/", views.AuditLogListView.as_view(), name="audit-logs"),
    path("expiry-rule/", views.ExpiryRuleView.as_view(), name="expiry-rule"),
    path("dashboard/", views.DashboardView.as_view(), name="dashboard"),
]
