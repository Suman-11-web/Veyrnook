from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from commerce.models import AuditEvent, User

from .create_owner import lock_owner_setup, owner_password


class Command(BaseCommand):
    help = "Convert an existing seller account to the first marketplace owner, retaining its records."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        if User.objects.filter(role="owner").exists():
            raise CommandError("A platform owner already exists.")
        account = User.objects.filter(email__iexact=email, role="seller").first()
        if not account:
            raise CommandError("No seller account matches that email.")
        if input(f"Convert {email} to the marketplace owner? Type yes to confirm: ").strip().lower() != "yes":
            raise CommandError("Promotion cancelled.")
        password = owner_password()
        with transaction.atomic():
            lock_owner_setup()
            account = User.objects.select_for_update().get(pk=account.pk)
            account.role, account.status, account.last_login = "owner", "active", None
            account.set_password(password)
            account.save(update_fields=["role", "status", "password_hash", "last_login"])
            AuditEvent.objects.create(action="seller.converted_to_owner", entity_type="user",
                                      entity_id=account.pk, details="Owner granted via management command.")
        self.stdout.write(self.style.SUCCESS("Account converted. Sign in at /login."))
