from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(r"ws/audit/(?P<session_id>\d+)/$", consumers.AuditConsumer.as_asgi()),
]
