from getpass import getpass

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from commerce.models import LoginAttempt, User
from commerce.values import valid_email, valid_password


def owner_password():
    password = getpass("New owner password (12+ characters, including a letter and a number): ")
    if not valid_password(password) or password != getpass("Confirm owner password: "):
        raise CommandError("Enter matching passwords of at least 12 characters with a letter and a number.")
    return password


def lock_owner_setup():
    # Serialize first-owner setup, including a concurrent promotion, on either database.
    LoginAttempt.objects.select_for_update().get_or_create(attempt_key="first_owner_setup")
    if User.objects.filter(role="owner").exists():
        raise CommandError("A platform owner already exists.")


class Command(BaseCommand):
    help = "Create the first marketplace owner, who can sign in at /login."

    def add_arguments(self, parser):
        parser.add_argument("--name")
        parser.add_argument("--email")

    def handle(self, *args, **options):
        if User.objects.filter(role="owner").exists():
            raise CommandError("A platform owner already exists.")
        name = (options["name"] or input("Owner name: ")).strip()
        email = (options["email"] or input("Owner email: ")).strip().lower()
        if not name or len(name) > 100 or not valid_email(email):
            raise CommandError("Enter a valid owner name and email address.")
        owner = User(name=name, email=email, role="owner", status="active")
        owner.set_password(owner_password())
        try:
            with transaction.atomic():
                lock_owner_setup()
                owner.save()
        except IntegrityError:
            raise CommandError("An account already uses that email.") from None
        self.stdout.write(self.style.SUCCESS("Owner created. Sign in at /login."))
