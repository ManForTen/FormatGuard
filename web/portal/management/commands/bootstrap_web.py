import os
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create initial local accounts; never overwrite existing passwords or roles."

    def handle(self, *args, **options):
        User = get_user_model()
        for username, variable, staff in [("user", "WEB_USER_PASSWORD", False), ("admin", "WEB_ADMIN_PASSWORD", True)]:
            if User.objects.filter(username=username).exists():
                self.stdout.write(f"Account {username} already exists; unchanged")
                continue
            password = os.environ.get(variable, "")
            if not password:
                raise CommandError(f"Missing {variable}")
            validate_password(password, User(username=username))
            User.objects.create_user(username=username, password=password, is_staff=staff)
            self.stdout.write(f"Created {username}; password omitted")
