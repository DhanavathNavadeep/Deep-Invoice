import hashlib
import hmac
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

from app import create_app
from app.config import Config, TestConfig
from app.extensions import db
from app.models import Customer, Invoice, SubscriptionPlan, User, WebhookEventLog
from tests.conftest import extract_csrf, login_user, logout_user, register_user


def test_security_csrf_xss_sqli_headers_and_https_redirect(client, app):
    # Security headers present
    home = client.get("/")
    assert home.status_code == 200
    assert home.headers.get("X-Content-Type-Options") == "nosniff"
    assert home.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert home.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

    # CSRF rejection when token omitted
    register_user(client, "Sec User", "Sec Corp", "sec@example.com")
    bad_csrf = client.post("/customers/create", data={"name": "NoCSRF"})
    assert bad_csrf.status_code == 400

    # XSS payload safely escaped in rendered HTML
    dash = client.get("/customers/")
    csrf = extract_csrf(dash.data)
    xss_payload = "<script>window.__xss=1</script>"
    client.post(
        "/customers/create",
        data={"csrf_token": csrf, "name": xss_payload},
        follow_redirects=True,
    )
    listed = client.get("/customers/")
    assert b"<script>window.__xss=1</script>" not in listed.data
    assert b"&lt;script&gt;window.__xss=1&lt;/script&gt;" in listed.data

    # SQL injection payload in search is safely parameterized
    sqli = client.get("/invoices/?q=' OR '1'='1'; DROP TABLE invoices;--")
    assert sqli.status_code == 200

    # Production HTTPS enforcement check
    class HttpsTestConfig(TestConfig):
        TESTING = False
        FORCE_HTTPS = True

    https_app = create_app(HttpsTestConfig)
    h_client = https_app.test_client()
    # /health allowed over HTTP for internal load balancer probes
    assert h_client.get("/health").status_code == 200
    # Regular endpoint redirects HTTP -> HTTPS (301)
    redir = h_client.get("/", base_url="http://deepinvoice.in")
    assert redir.status_code == 301
    assert redir.headers["Location"].startswith("https://")


def test_payment_duplicate_guard_and_hmac_webhook(client, app):
    register_user(client, "Pay Owner", "Pay Biz", "pay@example.com")
    form = client.get("/invoices/create")
    csrf = extract_csrf(form.data)

    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf,
            "invoice_number": "PAY-SEC-01",
            "invoice_date": date.today().isoformat(),
            "due_date": date.today().isoformat(),
            "currency": "INR",
            "customer_name": "Pay Client",
            "item_description[]": ["Service"],
            "item_qty[]": ["1"],
            "item_price[]": ["1000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["0"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )
    with app.app_context():
        inv_id = Invoice.query.filter_by(invoice_number="PAY-SEC-01").first().id

    # Duplicate idempotency key blocked
    r1 = client.post(
        "/payments/record",
        data={
            "csrf_token": csrf,
            "invoice_id": str(inv_id),
            "amount": "200.00",
            "payment_date": date.today().isoformat(),
            "method": "UPI",
            "reference": "REF1",
            "idempotency_key": "idem-abc-123",
        },
        follow_redirects=True,
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/payments/record",
        data={
            "csrf_token": csrf,
            "invoice_id": str(inv_id),
            "amount": "200.00",
            "payment_date": date.today().isoformat(),
            "method": "UPI",
            "reference": "REF1",
            "idempotency_key": "idem-abc-123",
        },
        follow_redirects=True,
    )
    assert b"Duplicate payment" in r2.data

    # Unconfigured webhook returns 503
    wh_unconf = client.post("/webhooks/payment", json={"event_type": "payment.captured"})
    assert wh_unconf.status_code == 503

    # Configure webhook secret and verify signature enforcement
    app.config["PAYMENT_WEBHOOK_SECRET"] = "top-secret-webhook-key"
    bad_wh = client.post(
        "/webhooks/payment",
        data=json.dumps({"event_id": "evt_1", "event_type": "payment.captured"}),
        content_type="application/json",
        headers={"X-Webhook-Signature": "bad-sig"},
    )
    assert bad_wh.status_code == 401

    payload = json.dumps({
        "event_id": "evt_ok_1",
        "event_type": "payment.captured",
        "invoice_id": inv_id,
        "amount": "300.00",
        "reference": "GW-9988",
    }).encode("utf-8")
    good_sig = hmac.new(b"top-secret-webhook-key", payload, hashlib.sha256).hexdigest()

    good_wh = client.post(
        "/webhooks/payment",
        data=payload,
        content_type="application/json",
        headers={"X-Webhook-Signature": good_sig},
    )
    assert good_wh.status_code == 200

    # Replay ignored
    replay = client.post(
        "/webhooks/payment",
        data=payload,
        content_type="application/json",
        headers={"X-Webhook-Signature": good_sig},
    )
    assert replay.status_code == 200
    assert replay.get_json()["status"] == "duplicate_ignored"

    with app.app_context():
        inv = db.session.get(Invoice, inv_id)
        assert inv.amount_paid == Decimal("500.00")
        assert inv.balance_due == Decimal("500.00")
        assert WebhookEventLog.query.filter_by(status="rejected").count() >= 1


def test_health_seo_legal_support_onboarding_referrals_and_admin_pricing(client, app):
    # Health, SEO & Legal pages
    health = client.get("/health")
    assert health.status_code == 200
    assert health.get_json()["database"] == "connected"

    for route in ("/robots.txt", "/sitemap.xml", "/help", "/contact", "/cookies", "/refund-policy", "/data-protection"):
        res = client.get(route)
        assert res.status_code == 200, f"Route {route} failed"

    # Referral registration
    register_user(client, "Referrer", "Ref Biz One", "ref1@example.com")
    with app.app_context():
        ref_code = User.query.filter_by(email="ref1@example.com").first().referral_code
        assert ref_code

    logout_user(client)
    reg_page = client.get(f"/register?ref={ref_code}")
    reg_csrf = extract_csrf(reg_page.data)
    client.post(
        "/register",
        data={
            "csrf_token": reg_csrf,
            "full_name": "Invited User",
            "business_name": "Ref Biz Two",
            "email": "ref2@example.com",
            "currency": "INR",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
            "referral_code": ref_code,
        },
        follow_redirects=True,
    )
    with app.app_context():
        invited = User.query.filter_by(email="ref2@example.com").first()
        assert invited.referred_by_code == ref_code

    # 7-step onboarding renders on dashboard and dismisses cleanly
    dash = client.get("/dashboard")
    assert b"Getting Started Checklist" in dash.data
    d_csrf = extract_csrf(dash.data)
    dash_after = client.post("/dashboard/onboarding/toggle", data={"csrf_token": d_csrf}, follow_redirects=True)
    assert b"Getting Started Checklist" not in dash_after.data

    # Support ticket with bug type + public lookup
    sup_get = client.get("/support")
    s_csrf = extract_csrf(sup_get.data)
    sup_post = client.post(
        "/support",
        data={
            "csrf_token": s_csrf,
            "ticket_type": "bug",
            "name": "Invited User",
            "email": "ref2@example.com",
            "subject": "Sample Bug Report",
            "message": "Testing bug ticket tracking.",
        },
        follow_redirects=True,
    )
    assert sup_post.status_code == 200
    assert b"Sample Bug Report" in sup_post.data

    logout_user(client)

    # Admin updates PRO plan INR price -> reflects on /pricing
    with app.app_context():
        adm = User(full_name="Adm", email="adm_launch@deepgroups.local", role="admin", plan="BUSINESS")
        adm.set_password("AdmPass123!")
        db.session.add(adm)
        db.session.commit()
        pro_id = SubscriptionPlan.query.filter_by(code="PRO").first().id

    login_user(client, "adm_launch@deepgroups.local", "AdmPass123!")
    adm_page = client.get("/admin/")
    a_csrf = extract_csrf(adm_page.data)
    client.post(
        f"/admin/plans/{pro_id}/update",
        data={
            "csrf_token": a_csrf,
            "name": "Pro",
            "monthly_price_inr": "599.00",
            "annual_price_inr": "5990.00",
            "invoice_limit": "300",
            "tagline": "Updated Pro tagline",
            "features_summary": "All 5 templates\nCSV export",
            "is_featured": "on",
            "is_active": "on",
        },
        follow_redirects=True,
    )
    pricing_res = client.get("/pricing")
    assert "₹599".encode("utf-8") in pricing_res.data


def test_concurrency_and_sqlite_backup_restore_roundtrip():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = os.path.join(tmpdir, "test_backup.db")

        class FileSqliteConfig(TestConfig):
            SQLALCHEMY_DATABASE_URI = "sqlite:///" + db_file.replace("\\", "/")
            BACKUP_FOLDER = os.path.join(tmpdir, "backups")

        f_app = create_app(FileSqliteConfig)
        with f_app.app_context():
            adm = User(full_name="Backup Admin", email="bak@deepgroups.local", role="admin", plan="BUSINESS")
            adm.set_password("BakPass123!")
            db.session.add(adm)
            db.session.commit()

        f_client = f_app.test_client()
        login_user(f_client, "bak@deepgroups.local", "BakPass123!")
        adm_page = f_client.get("/admin/")
        csrf = extract_csrf(adm_page.data)

        # Concurrent health requests
        def hit_health(_):
            return f_app.test_client().get("/health").status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(pool.map(hit_health, range(12)))
        assert all(c == 200 for c in codes)

        # Download SQLite backup
        bak_res = f_client.post("/admin/backup", data={"csrf_token": csrf})
        assert bak_res.status_code == 200
        assert bak_res.data[:16] == b"SQLite format 3\x00"

        # Restore backup
        import io
        rest_res = f_client.post(
            "/admin/restore",
            data={"csrf_token": csrf, "backup_file": (io.BytesIO(bak_res.data), "restore.db")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert rest_res.status_code == 200
        assert b"Database restored from SQLite backup" in rest_res.data
        with f_app.app_context():
            db.session.remove()
            db.engine.dispose()
