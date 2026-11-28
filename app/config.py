import os
from datetime import timedelta
from sqlalchemy.pool import NullPool


BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
RUNTIME_BASE = "/tmp/deep_invoice" if IS_VERCEL else BASE_DIR


def _resolve_database_uri() -> str:
    url = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_URL")
        or os.environ.get("POSTGRES_URL_NON_POOLING")
        or ""
    ).strip()
    if url:
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return url
    instance_dir = os.path.join(RUNTIME_BASE, "instance")
    os.makedirs(instance_dir, exist_ok=True)
    return "sqlite:///" + os.path.join(instance_dir, "deep_invoice.db").replace("\\", "/")


def _engine_options(uri: str) -> dict:
    opts: dict = {"pool_pre_ping": True}
    if uri.startswith("postgresql://"):
        if IS_VERCEL:
            # Serverless functions must not hold persistent connection pools across lambdas
            opts["poolclass"] = NullPool
        else:
            opts.update({
                "pool_size": int(os.environ.get("DB_POOL_SIZE", "5")),
                "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", "10")),
                "pool_recycle": 1800,
            })
    return opts


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or os.urandom(32).hex()
    SQLALCHEMY_DATABASE_URI = _resolve_database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = _engine_options(SQLALCHEMY_DATABASE_URI)

    # Security & Session Cookies
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600 * 4
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = (
        os.environ.get("SESSION_COOKIE_SECURE", "true" if IS_VERCEL else "false").lower() == "true"
    )
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)

    # Production HTTPS enforcement (enable behind TLS reverse proxy; Vercel Edge handles HTTPS redirect)
    FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "false").lower() == "true"
    PREFERRED_URL_SCHEME = "https" if (FORCE_HTTPS or IS_VERCEL) else "http"

    # Uploads, Receipts, Backups, Logs (uses /tmp when deployed on Vercel serverless)
    UPLOAD_FOLDER = (
        os.path.join(RUNTIME_BASE, "uploads")
        if IS_VERCEL
        else os.path.join(BASE_DIR, "app", "static", "uploads")
    )
    RECEIPT_FOLDER = (
        os.path.join(RUNTIME_BASE, "receipts")
        if IS_VERCEL
        else os.path.join(BASE_DIR, "instance", "receipts")
    )
    BACKUP_FOLDER = os.path.join(RUNTIME_BASE, "backups")
    LOG_FOLDER = os.path.join(RUNTIME_BASE, "logs")
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024  # 6 MB max request
    ALLOWED_LOGO_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
    ALLOWED_RECEIPT_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "pdf"}

    # Optional SMTP Mail
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587") or 587)
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "noreply@deepinvoice.in")
    SMS_WEBHOOK_URL = os.environ.get("SMS_WEBHOOK_URL", "")

    # Payment Webhook Secret (optional — required for verified online webhooks)
    PAYMENT_WEBHOOK_SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "")

    # Rate Limiting
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True

    # Brand & Domain Defaults
    APP_NAME = "DEEP INVOICE"
    TECH_COMPANY = "DEEP TECHNOLOGIES"
    PARENT_COMPANY = "DEEP GROUPS"
    TAGLINE = "Create Invoices. Manage Payments. Grow Business."
    PRIMARY_DOMAIN = os.environ.get("PRIMARY_DOMAIN", "deepinvoice.in")
    SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "deepgroupshq@gmail.com")

    # Official Google Identity Services (OAuth/OIDC) — configure via env vars only
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()

    # Firebase Web SDK (public client identifiers — overridable via env vars)
    FIREBASE_CONFIG = {
        "apiKey": os.environ.get("FIREBASE_API_KEY", "AIzaSyBr9xVmup0pYTe4w10EqbhWJBG9W04qflQ"),
        "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", "deep-invoice-2a841.firebaseapp.com"),
        "projectId": os.environ.get("FIREBASE_PROJECT_ID", "deep-invoice-2a841"),
        "storageBucket": os.environ.get("FIREBASE_STORAGE_BUCKET", "deep-invoice-2a841.firebasestorage.app"),
        "messagingSenderId": os.environ.get("FIREBASE_MESSAGING_SENDER_ID", "348858797924"),
        "appId": os.environ.get("FIREBASE_APP_ID", "1:348858797924:web:92f083f78bcced0eb17471"),
        "measurementId": os.environ.get("FIREBASE_MEASUREMENT_ID", "G-51YCQCC0WQ"),
    }


class ProductionConfig(Config):
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "true").lower() == "true"
    FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "true").lower() == "true"


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    WTF_CSRF_ENABLED = True
    RATELIMIT_ENABLED = False
    SESSION_COOKIE_SECURE = False
    FORCE_HTTPS = False
