"""Authenticate WebSocket connections via ?token=<DRF token> query param."""

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from django.contrib.auth.models import AnonymousUser
from rest_framework.authtoken.models import Token


@database_sync_to_async
def _get_user(token_key):
    try:
        return Token.objects.select_related("user").get(key=token_key).user
    except Token.DoesNotExist:
        return AnonymousUser()


class TokenAuthMiddleware:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        query = parse_qs(scope.get("query_string", b"").decode())
        token_key = (query.get("token") or [None])[0]
        if token_key:
            scope["user"] = await _get_user(token_key)
        else:
            scope.setdefault("user", AnonymousUser())
        return await self.inner(scope, receive, send)
