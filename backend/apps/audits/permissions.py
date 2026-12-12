from rest_framework.permissions import BasePermission

from apps.accounts.models import Role


def user_role(user):
    profile = getattr(user, "profile", None)
    return getattr(profile, "role", None)


class IsAuditorOrAbove(BasePermission):
    """Auditor, Manager, Admin, Owner can all perform audit actions."""

    def has_permission(self, request, view):
        return request.user and request.user.is_authenticated


class IsManagerOrAbove(BasePermission):
    """Managers approve/send claims; admins & owners too."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return user_role(request.user) in {
            Role.MANAGER,
            Role.ADMIN,
            Role.OWNER,
        }


class IsAdminOrAbove(BasePermission):
    """Only Admin/Owner can change system settings and rules."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return user_role(request.user) in {Role.ADMIN, Role.OWNER}


class CanViewAuditLog(BasePermission):
    """Everyone authenticated can view logs; filtered server-side by role."""

    def has_permission(self, request, view):
        return request.user and request.user.is_authenticated
