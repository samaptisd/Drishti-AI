import os

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Profile, Store
from .throttles import AuthRateThrottle, LoginRateThrottle
from .serializers import (
    DemoLoginSerializer,
    StoreSerializer,
    UserSerializer,
)


def _user_payload(user):
    profile, _ = Profile.objects.get_or_create(user=user)
    return {
        "user": UserSerializer(user).data,
        "token": Token.objects.get_or_create(user=user)[0].key,
    }


class DemoLoginView(APIView):
    """Username/password login for auditors."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [LoginRateThrottle]

    def post(self, request):
        ser = DemoLoginSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = authenticate(
            username=ser.validated_data["username"],
            password=ser.validated_data["password"],
        )
        if not user:
            return Response({"detail": "Invalid credentials."}, status=status.HTTP_401_UNAUTHORIZED)
        # Role override is a demo convenience — never honor it outside DEBUG,
        # otherwise any valid login could self-assign admin/owner.
        if settings.DEBUG and ser.validated_data.get("role"):
            profile, _ = Profile.objects.get_or_create(user=user)
            profile.role = ser.validated_data["role"]
            profile.save()
        return Response(_user_payload(user))


class ConfigView(APIView):
    """Public client config (Google OAuth client id, feature flags)."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthRateThrottle]

    def get(self, request):
        return Response({
            "gemini_live_enabled": os.environ.get("GEMINI_LIVE_ENABLED", "0") == "1",
            "demo_mode": not bool(os.environ.get("GEMINI_API_KEY")),
        })


class MeView(APIView):
    def get(self, request):
        return Response(_user_payload(request.user))


class StoreListView(APIView):
    """GET: list stores (auditors see only their assigned store;
    manager/admin/owner see all). POST: create a store — manager+ only."""

    def get(self, request):
        profile = getattr(request.user, "profile", None)
        role = getattr(profile, "role", None)
        if role == "auditor":
            qs = Store.objects.filter(pk=getattr(profile, "store_id", None), is_active=True)
        else:
            qs = Store.objects.filter(is_active=True)
        return Response(StoreSerializer(qs, many=True).data)

    def post(self, request):
        profile = getattr(request.user, "profile", None)
        role = getattr(profile, "role", None)
        if role not in {"manager", "admin", "owner"}:
            return Response(
                {"detail": "Only Manager, Admin or Store Owner can add store locations."},
                status=status.HTTP_403_FORBIDDEN,
            )
        ser = StoreSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        store = ser.save()
        return Response(StoreSerializer(store).data, status=status.HTTP_201_CREATED)


class DemoUsersView(APIView):
    """List demo accounts (dev only) so the login screen can offer quick entry."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AuthRateThrottle]

    def get(self, request):
        if not settings.DEBUG or not request.query_params.get("dev"):
            return Response([], status=status.HTTP_200_OK)
        users = (
            User.objects.filter(is_active=True)
            .select_related("profile__store")
            .order_by("username")[:20]
        )
        return Response(
            [
                {
                    "username": u.username,
                    "role": getattr(u, "profile", None) and u.profile.role,
                    "store": getattr(getattr(u, "profile", None), "store", None)
                    and u.profile.store.name,
                }
                for u in users
            ]
        )
