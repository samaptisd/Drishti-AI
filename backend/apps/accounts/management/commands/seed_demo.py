"""Seed demo data: one store, four role users, one supplier, one PO with items.

Usage: python manage.py seed_demo
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from apps.accounts.models import Profile, Role, Store
from apps.audits.models import ExpiryRule, POItem, PurchaseOrder, Supplier


class Command(BaseCommand):
    help = "Create demo store, users (all roles), supplier and a sample PO."

    def handle(self, *args, **options):
        store, _ = Store.objects.get_or_create(
            hub="Hub 04",
            defaults={"name": "Ganesh Kirana Store", "city": "Kanpur"},
        )

        users = [
            ("auditor@drishti.demo", "auditor123", Role.AUDITOR, "Rajesh Kumar"),
            ("manager@drishti.demo", "manager123", Role.MANAGER, "Sunita Verma"),
            ("admin@drishti.demo", "admin123", Role.ADMIN, "Admin User"),
            ("owner@drishti.demo", "owner123", Role.OWNER, "Store Owner"),
        ]
        for email, pw, role, name in users:
            user, created = User.objects.get_or_create(
                username=email, defaults={"email": email, "first_name": name}
            )
            if created:
                user.set_password(pw)
                user.save()
            profile, _ = Profile.objects.get_or_create(user=user)
            profile.role = role
            profile.store = store
            profile.language = "hinglish"
            profile.save()
            self.stdout.write(f"  user {email} / {pw} -> {role}")

        supplier, _ = Supplier.objects.get_or_create(
            name="Shree Ganesh Distributors",
            defaults={"phone": "+919876543210", "email": "orders@ganeshdist.example"},
        )

        po, created = PurchaseOrder.objects.get_or_create(
            po_number="PO-2026-884",
            defaults={
                "supplier": supplier,
                "store": store,
                "uploaded_by": User.objects.get(username="auditor@drishti.demo"),
                "status": PurchaseOrder.Status.PARSED,
                "expected_total": 36,
            },
        )
        if created or not po.items.exists():
            for sku, name, qty, exp in [
                ("SKU-402", "Basmati Rice 5kg", 24, "08/2027"),
                ("SKU-109", "Mustard Oil 1L", 12, "12/2026"),
            ]:
                POItem.objects.get_or_create(
                    po=po,
                    sku_code=sku,
                    defaults={
                        "name": name,
                        "expected_qty": qty,
                        "unit": "units",
                        "expected_exp": exp,
                        "min_shelf_life_days": 90,
                    },
                )
            self.stdout.write("  PO-2026-884 with 2 items")

        ExpiryRule.objects.get_or_create(
            store=store, defaults={"threshold_days": 30, "applies_to": "All Inbound Shipments"}
        )
        self.stdout.write(self.style.SUCCESS("Seed complete."))
