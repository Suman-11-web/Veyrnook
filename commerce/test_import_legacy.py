import hashlib
import sqlite3
from contextlib import closing
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .models import CartItem, Plan, Product, User


class LegacyImportTests(TestCase):
    """Exercise the public command using a small pre-variant Flask database."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "legacy.sqlite3"
        self.password = "FixturePassword42"
        salt = "fixture-salt"
        rounds = 600000
        digest = hashlib.pbkdf2_hmac("sha256", self.password.encode(), salt.encode(), rounds)
        encoded = f"pbkdf2:sha256:{rounds}${salt}${digest.hex()}"
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript("""
                CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT, password_hash TEXT, role TEXT, status TEXT);
                CREATE TABLE plans (id INTEGER PRIMARY KEY, name TEXT, price_paise INTEGER);
                CREATE TABLE seller_profiles (user_id INTEGER PRIMARY KEY, business_name TEXT, plan_id INTEGER);
                CREATE TABLE products (id INTEGER PRIMARY KEY, seller_id INTEGER, name TEXT, category TEXT,
                    description TEXT, price_paise INTEGER, inventory INTEGER);
                CREATE TABLE cart_items (id INTEGER PRIMARY KEY, cart_key TEXT, product_id INTEGER, quantity INTEGER);
                INSERT INTO plans VALUES (25, 'Legacy plan', 900);
                INSERT INTO seller_profiles VALUES (41, 'Fixture merchant', 25);
                INSERT INTO products VALUES (50, 41, 'Fixture mug', 'Home', 'Glazed mug', 12500, 4);
                INSERT INTO cart_items VALUES (99, 'legacy-cart-key', 50, 2);
            """)
            db.execute("INSERT INTO users VALUES (41, 'Fixture', 'seller@example.test', ?, 'seller', 'active')", (encoded,))
            db.commit()

    def run_import(self):
        call_command("import_legacy", str(self.source), stdout=StringIO())

    def test_original_password_and_product_relationships_survive(self):
        source_bytes = self.source.read_bytes()
        self.run_import()
        seller = User.objects.get(pk=41)
        self.assertTrue(seller.password_hash.startswith("pbkdf2_sha256$600000$"))
        self.assertTrue(seller.check_password(self.password))
        self.assertFalse(seller.check_password("incorrect"))
        self.assertEqual(seller.profile.plan.name, "Legacy plan")
        product = Product.objects.get(pk=50)
        variant = product.variants.get()
        self.assertEqual((variant.price_paise, variant.inventory), (12500, 4))
        self.assertEqual(CartItem.objects.get(pk=99).variant_id, variant.pk)
        self.assertEqual(self.source.read_bytes(), source_bytes)

    def test_invalid_later_table_rolls_back_accounts_and_seed_plans(self):
        initial_plans = list(Plan.objects.order_by("id").values_list("id", "name"))
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("UPDATE products SET price_paise=0")
            db.commit()
        with self.assertRaisesMessage(CommandError, "Import rolled back"):
            self.run_import()
        self.assertFalse(User.objects.exists())
        self.assertFalse(Product.objects.exists())
        self.assertEqual(list(Plan.objects.order_by("id").values_list("id", "name")), initial_plans)

    def test_reimport_preserves_subsequent_destination_changes(self):
        self.run_import()
        Product.objects.filter(pk=50).update(name="Edited after import")
        with self.assertRaisesMessage(CommandError, "fresh destination"):
            self.run_import()
        self.assertEqual(Product.objects.get(pk=50).name, "Edited after import")
        self.assertEqual(Product.objects.count(), 1)

    def test_rejects_replacing_owner_modified_plans(self):
        Plan.objects.create(name="Custom plan", price_paise=100, product_limit=50)
        with self.assertRaisesMessage(CommandError, "plan catalog has been edited"):
            self.run_import()
        self.assertTrue(Plan.objects.filter(name="Custom plan").exists())
        self.assertFalse(User.objects.exists())
