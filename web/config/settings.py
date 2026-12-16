import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
if len(SECRET_KEY) < 32:
    raise ValueError("DJANGO_SECRET_KEY must contain at least 32 characters")
DEBUG = False
ALLOWED_HOSTS = os.getenv("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
ROOT_URLCONF = "web.config.urls"
WSGI_APPLICATION = "web.config.wsgi.application"
INSTALLED_APPS = ["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
                  "django.contrib.staticfiles", "web.portal"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "web.portal.middleware.RequestSizeLimit", "whitenoise.middleware.WhiteNoiseMiddleware",
              "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware",
              "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware",
              "django.middleware.clickjacking.XFrameOptionsMiddleware", "web.portal.middleware.SecurityHeaders"]
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [BASE_DIR / "templates"],
              "APP_DIRS": True, "OPTIONS": {"context_processors": ["django.template.context_processors.request",
                                                                    "django.contrib.auth.context_processors.auth"]}}]
db = urlsplit(os.getenv("WEB_DATABASE_URL", "postgresql://localhost/formatguard"))
DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": db.path.lstrip("/"),
                          "USER": unquote(db.username or ""), "PASSWORD": unquote(db.password or ""),
                          "HOST": db.hostname, "PORT": db.port or 5432, "CONN_MAX_AGE": 0,
                          "OPTIONS": {"options": "-c search_path=formatguard_web", "connect_timeout": 3}}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Moscow"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = PROJECT_ROOT / ".runtime" / "static"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_SECURE = os.getenv("DJANGO_HTTPS", "false") == "true"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SECURE_SSL_REDIRECT = SESSION_COOKIE_SECURE
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 1_200_000
FILE_UPLOAD_MAX_MEMORY_SIZE = 1_100_000
DATA_UPLOAD_MAX_NUMBER_FILES = 1
DATA_UPLOAD_MAX_NUMBER_FIELDS = 20
INGESTION_URL = os.getenv("INGESTION_URL", "http://127.0.0.1:8101").rstrip("/")
APP_USER_TOKEN = os.getenv("APP_USER_TOKEN", "")
APP_ADMIN_TOKEN = os.getenv("APP_ADMIN_TOKEN", "")
SERVICE_HEALTH_URLS = {
    "Ingestion": INGESTION_URL + "/health",
    "Format Guard": os.getenv("GUARD_URL", "http://127.0.0.1:8102") + "/health",
    "Schema Validator": os.getenv("VALIDATOR_URL", "http://127.0.0.1:8103") + "/health",
    "Storage Router": os.getenv("ROUTER_URL", "http://127.0.0.1:8104") + "/health",
    "Audit & Alert": os.getenv("AUDIT_URL", "http://127.0.0.1:8105") + "/health",
}
AUDIT_SCAN_LIMIT = 50000
