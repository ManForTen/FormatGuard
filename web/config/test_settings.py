"""Isolated database for Django unit tests only; e2e runs PostgreSQL settings."""
import os
import secrets
os.environ.setdefault("DJANGO_SECRET_KEY", secrets.token_hex(32))
from .settings import *  # noqa: F403

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
ALLOWED_HOSTS = ["testserver", "127.0.0.1", "localhost"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
