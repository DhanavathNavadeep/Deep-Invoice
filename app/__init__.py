import logging
import os
import shutil
from datetime import datetime
from logging.handlers import RotatingFileHandler

from dotenv import load_dotenv
from flask import Flask, redirect, render_template, request, send_from_directory
from flask_login import current_user
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config, IS_VERCEL
from app.extensions import csrf, db, limiter, login_manager
from app.migrations import ensure_phase2_schema
from app.models import Business, Notification, PlatformSetting, SubscriptionPlan, User
from app.utils.formatting import amount_in_words, format_currency, format_date, get_currency_symbol


def _configure_logging(app: Flask) -> None:
    if app.testing:
        return
    if IS_VERCEL:
        if not any(isinstance(h, logging.StreamHandler) for h in app.logger.handlers):
            stream_handler = logging.StreamHandler()
            stream_handler.setLevel(logging.INFO)
            stream_handler.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
            app.logger.addHandler(stream_handler)
        app.logger.setLevel(logging.INFO)
        return
    try:
        os.makedirs(app.config["LOG_FOLDER"], exist_ok=True)
        log_path = os.path.join(app.config["LOG_FOLDER"], "deep_invoice.log")
        if not any(isinstance(h, RotatingFileHandler) for h in app.logger.handlers):
            handler = RotatingFileHandler(log_path, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8")
            handler.setLevel(logging.INFO)
            handler.setFormatter(
                logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
            )
            app.logger.addHandler(handler)
    except OSError:
        pass
    app.logger.setLevel(logging.INFO)


def create_app(config_class=Config):
    load_dotenv()

    app = Flask(__name__)
    app.config.from_object(config_class)

    # Support TLS-terminating reverse proxies (Render, Railway, Nginx)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    for folder in (app.config["UPLOAD_FOLDER"], app.config["RECEIPT_FOLDER"], app.config["BACKUP_FOLDER"]):
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            pass
    _configure_logging(app)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    @login_manager.user_loader
    def load_user(user_id: str):
        if user_id and str(user_id).isdigit():
            return db.session.get(User, int(user_id))
        return None

    # Jinja Filters
    app.jinja_env.filters["currency"] = format_currency
    app.jinja_env.filters["date_fmt"] = format_date
    app.jinja_env.filters["amount_words"] = amount_in_words
    app.jinja_env.filters["currency_symbol"] = get_currency_symbol

    # Register Blueprints
    from app.routes.public import public_bp
    from app.routes.auth import auth_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.invoices import invoices_bp
    from app.routes.quotations import quotations_bp
    from app.routes.customers import customers_bp
    from app.routes.products import products_bp
    from app.routes.inventory import inventory_bp
    from app.routes.expenses import expenses_bp
    from app.routes.payments import payments_bp
    from app.routes.reports import reports_bp
    from app.routes.settings import settings_bp
    from app.routes.admin import admin_bp
    from app.routes.portal import portal_bp
    from app.routes.monitoring import monitoring_bp
    from app.routes.scanner import scanner_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(invoices_bp)
    app.register_blueprint(quotations_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(portal_bp)
    app.register_blueprint(monitoring_bp)
    app.register_blueprint(scanner_bp)

    @app.route("/static/uploads/<path:filename>")
    def serve_uploaded_asset(filename: str):
        primary = app.config["UPLOAD_FOLDER"]
        if os.path.isfile(os.path.join(primary, filename)):
            return send_from_directory(primary, filename)
        fallback = os.path.join(app.static_folder, "uploads")
        return send_from_directory(fallback, filename)

    @app.before_request
    def ensure_runtime_db_ready():
        if not app.extensions.get("deep_db_ready") and request.path != "/health" and not request.path.startswith("/static/"):
            try:
                ensure_phase2_schema(db)
                PlatformSetting.get_solo()
                SubscriptionPlan.ensure_defaults()
                app.extensions["deep_db_ready"] = True
            except Exception:
                app.logger.exception("Deferred database initialization failed")

    @app.before_request
    def enforce_https_in_production():
        if (
            app.config.get("FORCE_HTTPS")
            and not app.testing
            and request.path != "/health"
            and not request.is_secure
        ):
            url = request.url.replace("http://", "https://", 1)
            return redirect(url, code=301)

    @app.context_processor
    def inject_globals():
        active_biz = None
        user_businesses = []
        unread_count = 0
        if current_user.is_authenticated:
            active_biz = current_user.get_active_business()
            user_businesses = Business.query.filter_by(owner_id=current_user.id).order_by(Business.id.asc()).all()
            unread_count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        try:
            platform = PlatformSetting.query.first()
        except Exception:
            platform = None

        return {
            "app_name": app.config["APP_NAME"],
            "tech_company": app.config["TECH_COMPANY"],
            "parent_company": app.config["PARENT_COMPANY"],
            "app_tagline": app.config["TAGLINE"],
            "primary_domain": app.config.get("PRIMARY_DOMAIN", "deepinvoice.in"),
            "support_email": (
                platform.support_email
                if platform and platform.support_email
                else app.config.get("SUPPORT_EMAIL", "deepgroupshq@gmail.com")
            ),
            "active_biz": active_biz,
            "user_businesses": user_businesses,
            "unread_notif_count": unread_count,
            "platform_settings": platform,
            "firebase_config": app.config.get("FIREBASE_CONFIG"),
            "google_client_id": app.config.get("GOOGLE_CLIENT_ID", ""),
            "current_year": datetime.now().year,
        }

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        if app.config.get("FORCE_HTTPS"):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.errorhandler(403)
    def err_403(e):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def err_404(e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(429)
    def err_429(e):
        return render_template("errors/429.html"), 429

    @app.errorhandler(500)
    def err_500(e):
        app.logger.exception("Unhandled 500 server error")
        return render_template("errors/500.html"), 500

    @app.cli.command("init-db")
    def init_db_cmd():
        ensure_phase2_schema(db)
        PlatformSetting.get_solo()
        SubscriptionPlan.ensure_defaults()
        print("DEEP INVOICE database initialized & migrated.")

    @app.cli.command("backup-db")
    def backup_db_cmd():
        uri = app.config["SQLALCHEMY_DATABASE_URI"]
        if not uri.startswith("sqlite:///"):
            print("Automated file backup is for local SQLite; use pg_dump for PostgreSQL.")
            return
        db_path = uri.replace("sqlite:///", "", 1)
        if not os.path.isfile(db_path):
            print("SQLite database file not found:", db_path)
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = os.path.join(app.config["BACKUP_FOLDER"], f"deep_invoice_{stamp}.db")
        shutil.copy2(db_path, dest)
        platform = PlatformSetting.get_solo()
        platform.last_backup_at = datetime.now()
        db.session.commit()
        print("Database backed up to:", dest)

    if IS_VERCEL and not os.environ.get("SECRET_KEY"):
        app.logger.warning(
            "SECRET_KEY is not set in Vercel Environment Variables; serverless cold starts will invalidate sessions/CSRF."
        )

    app.extensions["deep_db_ready"] = False
    with app.app_context():
        try:
            ensure_phase2_schema(db)
            PlatformSetting.get_solo()
            SubscriptionPlan.ensure_defaults()
            app.extensions["deep_db_ready"] = True
        except Exception:
            if not IS_VERCEL:
                raise
            app.logger.exception("Database schema setup deferred on Vercel cold start")

    return app
