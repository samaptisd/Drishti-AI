"""DRF throttles for authentication endpoints.

Scoped narrowly: the audit pipeline posts ~1 frame/second per session, so a
global throttle would break live scanning. Only login endpoints are limited.
"""

from rest_framework.throttling import AnonRateThrottle


class LoginRateThrottle(AnonRateThrottle):
    """Per-IP throttle on credential/token login attempts."""

    scope = "login"


class AuthRateThrottle(AnonRateThrottle):
    """Looser throttle for other unauthenticated auth endpoints (config, etc.)."""

    scope = "auth"
