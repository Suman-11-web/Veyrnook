"""Install an optional local catalog for exploring the storefront and checkout."""
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from commerce.models import Plan, Product, ProductVariant, SellerProfile, User


# Insert in reverse display order so the sound edit leads the newest-first shelf.
PRODUCTS = (
    ("Grid 68 Keyboard", "Workspace", "grid-keyboard", "Cream / Graphite", 549000,
     "A compact mechanical keyboard with tactile keys, a low-profile frame, and warm cream accents."),
    ("Field Canvas Tote", "Carry", "field-tote", "Olive", 185000,
     "Structured olive canvas, broad handles, and an open main compartment for everyday carry."),
    ("Dome Table Lamp", "Lighting", "dome-lamp", "Chalk", 429000,
     "A sculptural dome-shaped lamp with a matte ivory finish and a softly flared base."),
    ("Arc Studio Headphones", "Audio", "arc-headphones", "Graphite", 799000,
     "Over-ear headphones with cushioned ear cups, an adjustable headband, and brushed metal yokes."),
)


class Command(BaseCommand):
    help = "Add four sample listings to a development database for testing checkout."

    @transaction.atomic
    def handle(self, *args, **options):
        if settings.PRODUCTION:
            raise CommandError("The sample catalog is available only in development.")
        demo_email = "studio-catalog@example.invalid"
        seller, created = User.objects.get_or_create(
            email=demo_email,
            defaults={"name": "Studio catalog", "role": "seller", "status": "active",
                      "password_hash": make_password(None)},
        )
        if not created and (seller.role != "seller" or not seller.password_hash.startswith("!")):
            raise CommandError("The sample shop email belongs to an existing account.")
        plan = Plan.objects.filter(is_active=True, price_paise=0).first()
        SellerProfile.objects.get_or_create(
            user=seller,
            defaults={"business_name": "Veyrnook Studio", "description": "Sample shop for testing Veyrnook.",
                      "plan": plan, "requested_plan": plan, "approved_at": timezone.now()},
        )
        added = 0
        for name, category, slug, label, price, description in PRODUCTS:
            sku = "DEMO-" + slug.upper()
            product, new = Product.objects.get_or_create(
                seller=seller, sku=sku,
                defaults={"name": name, "category": category, "description": description,
                          "inventory": 20, "price_paise": price, "image_path": f"images/edit/{slug}.webp",
                          "status": "published"},
            )
            if new:
                ProductVariant.objects.create(product=product, seller=seller, label=label, sku=sku,
                                              price_paise=price, inventory=product.inventory)
                added += 1
        self.stdout.write(self.style.SUCCESS(f"Added {added} sample listings."))
