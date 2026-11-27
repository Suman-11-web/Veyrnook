"""Copy a Flask marketplace snapshot into an empty migrated Django database."""
import base64
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import DatabaseError, connection, models, transaction

from commerce import models as shop
from commerce.migrations._initial_plans import INITIAL_PLANS


# Copy foreign keys after the referenced rows. Retain legacy PKs so that existing
# product URLs, order numbers, shipping labels and review relationships survive.
TABLES = (
    shop.User, shop.BuyerAccount, shop.Plan, shop.SellerProfile, shop.Product,
    shop.ProductVariant, shop.Coupon, shop.Order, shop.OrderEvent, shop.CartItem,
    shop.OrderItem, shop.ProductReview, shop.Wishlist, shop.ReturnRequest,
    shop.Expense, shop.LoginAttempt, shop.AuditEvent,
)


def django_password(encoded):
    """Both frameworks derive the same bytes; change only their serialization."""
    match = re.fullmatch(r"pbkdf2:sha256:(\d+)\$([^$]+)\$([0-9a-fA-F]{64})", encoded)
    if not match:
        raise CommandError("Unrecognized password hash. The source must use Flask's PBKDF2-SHA256 format.")
    iterations, salt, digest = match.groups()
    encoded_digest = base64.b64encode(bytes.fromhex(digest)).decode("ascii")
    return f"pbkdf2_sha256${iterations}${salt}${encoded_digest}"


def reset_sequences(model_list):
    # PostgreSQL sequences don't advance on inserts with explicitly supplied IDs.
    statements = connection.ops.sequence_reset_sql(no_style(), model_list)
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


def require_fresh_target():
    if any(model.objects.exists() for model in TABLES if model is not shop.Plan):
        raise CommandError("Import requires a fresh destination. Existing commerce records were found.")
    plans = list(shop.Plan.objects.values())
    if plans:
        originals = {plan["name"]: plan for plan in INITIAL_PLANS}
        if len(plans) != len(originals) or any(
            plan["name"] not in originals
            or plan["billing_interval"] != "monthly" or not plan["is_active"]
            or any(plan[key] != value for key, value in originals[plan["name"]].items())
            for plan in plans
        ):
            raise CommandError("The destination plan catalog has been edited. Import into a fresh database.")


def create_missing_variants():
    reset_sequences([shop.ProductVariant])
    for product in shop.Product.objects.filter(variants__isnull=True).iterator():
        sku = product.sku.strip() or f"BS-{product.pk:06d}-STD"
        suffix = 0
        while shop.ProductVariant.objects.filter(seller_id=product.seller_id, sku=sku).exists():
            suffix += 1
            sku = f"BS-{product.pk:06d}-STD-{suffix}"
        shop.ProductVariant.objects.create(
            product=product, seller_id=product.seller_id, label="Standard", sku=sku,
            price_paise=product.price_paise, inventory=product.inventory,
            created_at=product.created_at,
        )
        product.sku = sku
        product.save(update_fields=["sku"])


def backfill_variant(model, values):
    if values.get("variant_id") is not None:
        return
    variants = shop.ProductVariant.objects.filter(product_id=values["product_id"])
    if model is shop.CartItem:
        variants = variants.filter(is_active=True)
    variant = variants.order_by("pk").first()
    if not variant:
        raise CommandError(f"Missing legacy variant for {model._meta.db_table} row {values['id']}.")
    values["variant_id"] = variant.pk
    if model is shop.OrderItem:
        values.setdefault("variant_label", variant.label)
        values.setdefault("sku", variant.sku)


def copy_table(source, model):
    # Table identifiers are constants from Django model metadata. Values always
    # pass through ORM fields so dates, booleans and keys work on both engines.
    table = model._meta.db_table
    fields = {field.column: field for field in model._meta.concrete_fields}
    cursor = source.execute(f'SELECT * FROM "{table}"')
    copied = 0
    while rows := cursor.fetchmany(250):
        objects = []
        for row in rows:
            values = {}
            for column in row.keys() & fields.keys():
                field = fields[column]
                value = row[column]
                if column == "password_hash":
                    value = django_password(value)
                elif isinstance(field, models.BooleanField):
                    value = field.to_python(value)
                values[field.attname] = value
            if model in (shop.CartItem, shop.OrderItem):
                backfill_variant(model, values)
            objects.append(model(**values))
        model.objects.bulk_create(objects, batch_size=200)
        copied += len(objects)
    return copied


class Command(BaseCommand):
    help = "Copy a Flask SQLite database to the configured fresh Django database. Leaves the source untouched."

    def add_arguments(self, parser):
        parser.add_argument("source", type=Path, help="Path to the legacy instance/bizmate.db")

    def handle(self, *args, **options):
        path = options["source"].resolve()
        if not path.is_file():
            raise CommandError(f"Legacy SQLite file does not exist: {path}")
        if connection.vendor == "sqlite" and path == Path(connection.settings_dict["NAME"]).resolve():
            raise CommandError("Choose a destination separate from the Flask database.")

        try:
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as source:
                source.row_factory = sqlite3.Row
                source.execute("BEGIN")
                source_tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                product_columns = {row["name"] for row in source.execute("PRAGMA table_info(products)")}
                if "django_migrations" in source_tables or not {"users", "plans", "seller_profiles", "products"} <= source_tables or "seller_id" not in product_columns:
                    raise CommandError("Source must be a multi-seller Flask marketplace SQLite database.")
                if source.execute("PRAGMA foreign_key_check").fetchone():
                    raise CommandError("The source contains broken foreign keys. Repair a copy before importing.")
                with transaction.atomic():
                    require_fresh_target()
                    if source.execute("SELECT 1 FROM plans LIMIT 1").fetchone():
                        shop.Plan.objects.all().delete()
                    counts = {}
                    for model in TABLES:
                        if model._meta.db_table in source_tables:
                            counts[model._meta.db_table] = copy_table(source, model)
                        if model is shop.ProductVariant:
                            create_missing_variants()
                    reset_sequences(TABLES)
                    for order in shop.Order.objects.filter(events__isnull=True).iterator():
                        shop.OrderEvent.objects.create(
                            order=order, event_type=order.status, message="Order status at migration",
                            created_at=order.created_at,
                        )
                    connection.check_constraints()
        except (sqlite3.Error, DatabaseError, ValueError) as error:
            # Backend exceptions can include the full failing row (including customer details).
            raise CommandError(f"Import rolled back because of {type(error).__name__}. Check the source schema, values and database connection.") from error

        self.stdout.write(self.style.SUCCESS("Imported " + ", ".join(f"{key}={value}" for key, value in counts.items())))
