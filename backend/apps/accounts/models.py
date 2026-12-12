from django.contrib.auth.models import User
from django.db import models


class Role(models.TextChoices):
    AUDITOR = "auditor", "Auditor / Worker"
    MANAGER = "manager", "Store Manager"
    ADMIN = "admin", "Admin"
    OWNER = "owner", "Store Owner"


class Store(models.Model):
    name = models.CharField(max_length=255)
    hub = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} - {self.hub or self.city}"


class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.AUDITOR)
    store = models.ForeignKey(
        Store, on_delete=models.SET_NULL, null=True, blank=True, related_name="staff"
    )
    language = models.CharField(max_length=20, default="en")
    phone = models.CharField(max_length=20, blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.role})"
