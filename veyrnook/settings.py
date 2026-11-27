"""Django settings for the Veyrnook marketplace."""
import os
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path):
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")

PRODUCTION = os.getenv("DJANGO_ENV", "development").lower() == "production"
DEBUG = not PRODUCTION and os.getenv("DJANGO_DEBUG", "0") == "1"
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "" if PRODUCTION else "development-only-veyrnook-test-key")
if not SECRET_KEY or (PRODUCTION and len(SECRET_KEY) < 50):
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a random secret of at least 50 characters in production.")


def env_list(name, default=""):
    return [value.strip() for value in os.getenv(name, default).split(",") if value.strip()]


_local_hosts = [] if PRODUCTION else ["localhost", "127.0.0.1", "[::1]", "testserver"]
ALLOWED_HOSTS = list(dict.fromkeys([
    *env_list("DJANGO_ALLOWED_HOSTS"),
    *_local_hosts,
    "veyrnook.pythonanywhere.com",
]))
if PRODUCTION and not ALLOWED_HOSTS:
    raise ImproperlyConfigured("Set DJANGO_ALLOWED_HOSTS to the public host name.")
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([
    *env_list("DJANGO_CSRF_TRUSTED_ORIGINS"),
    "https://veyrnook.pythonanywhere.com",
]))


def database():
    url = os.getenv("DATABASE_URL", "")
    engine = os.getenv("DB_ENGINE", "postgresql" if url or PRODUCTION else "sqlite").lower()
    if engine in {"sqlite", "sqlite3"}:
        if PRODUCTION:
            raise ImproperlyConfigured("Production requires a PostgreSQL database.")
        if url:
            raise ImproperlyConfigured("Unset DATABASE_URL to use local SQLite.")
        sqlite_env = os.getenv("SQLITE_PATH", "").strip()
        default_sqlite = str(BASE_DIR / "instance" / "veyrnook.sqlite3")
        sqlite_path = sqlite_env if sqlite_env and Path(sqlite_env).parent.is_dir() else default_sqlite
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_path,
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
        }
    if engine not in {"postgres", "postgresql"}:
        raise ImproperlyConfigured("DB_ENGINE must be sqlite or postgresql.")
    if url:
        parsed = urlsplit(url)
        if parsed.scheme not in {"postgres", "postgresql"} or not parsed.path.strip("/"):
            raise ImproperlyConfigured("DATABASE_URL must be a PostgreSQL URL with a database name.")
        config = {
            "NAME": unquote(parsed.path[1:]), "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""), "HOST": parsed.hostname or "",
            "PORT": parsed.port or "", "OPTIONS": dict(parse_qsl(parsed.query)),
        }
    else:
        if not os.getenv("PGDATABASE"):
            raise ImproperlyConfigured("Set DATABASE_URL or PGDATABASE for PostgreSQL.")
        config = {key: os.getenv(env, "") for key, env in (
            ("NAME", "PGDATABASE"), ("USER", "PGUSER"), ("PASSWORD", "PGPASSWORD"),
            ("HOST", "PGHOST"), ("PORT", "PGPORT"))}
        config["OPTIONS"] = {"sslmode": os.getenv("PGSSLMODE", "prefer")}
    return {"ENGINE": "django.db.backends.postgresql", **config, "CONN_MAX_AGE": 60, "CONN_HEALTH_CHECKS": True}


DATABASES = {"default": database()}
INSTALLED_APPS = [
    "django.contrib.contenttypes", "django.contrib.auth", "django.contrib.sessions",
    "django.contrib.messages", "django.contrib.staticfiles", "commerce",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "veyrnook.middleware.BrowserHeaders", "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "veyrnook.urls"
WSGI_APPLICATION = "veyrnook.wsgi.application"
ASGI_APPLICATION = "veyrnook.asgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.jinja2.Jinja2",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": False,
    "OPTIONS": {"environment": "veyrnook.jinja.environment", "context_processors": ["veyrnook.jinja.store_context"]},
}]
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True
APPEND_SLASH = False
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "instance" / "staticfiles"
WHITENOISE_USE_FINDERS = not PRODUCTION
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.getenv("DJANGO_MEDIA_ROOT", BASE_DIR / "media"))
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SECURE_SSL_REDIRECT = PRODUCTION
SESSION_COOKIE_SECURE = PRODUCTION
CSRF_COOKIE_SECURE = PRODUCTION
SECURE_HSTS_SECONDS = 31536000 if PRODUCTION else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = PRODUCTION
SECURE_HSTS_PRELOAD = False
SECURE_REFERRER_POLICY = "same-origin"
if os.getenv("DJANGO_TRUST_PROXY_SSL") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_FAILURE_VIEW = "veyrnook.errors.csrf_failure"
