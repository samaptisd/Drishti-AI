from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.audits.api_urls")),
    path("api/auth/", include("apps.accounts.api_urls")),
    # SPA entry — all frontend routes are client-side
    path("", TemplateView.as_view(template_name="index.html"), name="spa"),
    path("<path:route>", TemplateView.as_view(template_name="index.html"), name="spa_route"),
]
