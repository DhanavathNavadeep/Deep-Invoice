import importlib.util
import os
import subprocess
import sys

from sqlalchemy.pool import NullPool

from app.extensions import db
from app.models import Business, Customer, Invoice, Product
from tests.conftest import extract_csrf, login_user, logout_user, register_user


def test_vercel_config_files_and_entrypoint_valid():
    assert os.path.isfile("vercel.json")
    assert os.path.isfile("api/index.py")

    import json
    with open("vercel.json", "r", encoding="utf-8") as f:
        cfg = json.load(f)
    assert "rewrites" in cfg
    assert any(r.get("destination") == "/api/index" for r in cfg["rewrites"])

    from api.index import app as vercel_wsgi_app
    assert vercel_wsgi_app is not None
    assert callable(vercel_wsgi_app)


def test_vercel_env_postgres_nullpool_and_app_py_circular_import_guard():
    # Simulate Vercel serverless environment cleanly in a fresh Python subprocess
    code = r'''
import importlib.util, os, sys
from sqlalchemy.pool import NullPool

os.environ["VERCEL"] = "1"
os.environ["POSTGRES_URL"] = "postgres://user:pass@ep-demo.aws.neon.tech/deep_invoice?sslmode=require"
os.environ["SECRET_KEY"] = "test-vercel-secret-key-for-ci-verification-only"

import app.config as cfg
assert cfg.IS_VERCEL is True
assert cfg.Config.SQLALCHEMY_DATABASE_URI.startswith("postgresql://")
assert cfg.Config.SQLALCHEMY_ENGINE_OPTIONS.get("poolclass") is NullPool
assert cfg.Config.SESSION_COOKIE_SECURE is True
assert cfg.Config.REMEMBER_COOKIE_SECURE is True
assert cfg.Config.PREFERRED_URL_SCHEME == "https"
assert cfg.Config.UPLOAD_FOLDER.replace("\\", "/").startswith("/tmp/deep_invoice")

# Also verify loading root app.py directly as module "app" does not raise circular ImportError
for k in list(sys.modules):
    if k == "app" or k.startswith("app."):
        del sys.modules[k]
spec = importlib.util.spec_from_file_location("app", os.path.abspath("app.py"))
mod = importlib.util.module_from_spec(spec)
sys.modules["app"] = mod
spec.loader.exec_module(mod)
assert callable(mod.app)
print("VERCEL_SIM_OK")
'''
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, f"STDERR: {res.stderr}\nOUT: {res.stdout}"
    assert "VERCEL_SIM_OK" in res.stdout


def test_production_like_e2e_routes_assets_invoice_edit_pdf_and_reports(client, app):
    https_headers = {"X-Forwarded-Proto": "https"}

    # 1. Homepage & static CSS/JS/Logo load cleanly (plus Firebase Analytics Web SDK)
    home = client.get("/", headers=https_headers)
    assert home.status_code == 200
    assert b"firebasejs/13.4.0/firebase-app.js" in home.data
    assert b"deep-invoice-2a841" in home.data
    assert b"deepTrackEvent" in home.data
    assert b'data-track-event="welcome_next_click"' in home.data
    assert client.get("/health", headers=https_headers).status_code == 200
    css = client.get("/static/css/style.css", headers=https_headers)
    assert css.status_code == 200 and b"--di-navy" in css.data
    js = client.get("/static/js/main.js", headers=https_headers)
    assert js.status_code == 200 and b"toggle-password-btn" in js.data
    logo = client.get("/static/assets/logo/deep-invoice-logo.png", headers=https_headers)
    assert logo.status_code == 200 and logo.data.startswith(b"\x89PNG")

    # 2. Registration, Logout, Login, Dashboard
    reg = register_user(client, "Vercel Owner", "Cloud Invoice Co", "vercel@example.com")
    assert reg.status_code == 200 and b"Dashboard" in reg.data

    logout_user(client)
    login = login_user(client, "vercel@example.com")
    assert login.status_code == 200 and b"Dashboard" in login.data

    # 3. Customer & Product creation
    cust_csrf = extract_csrf(client.get("/customers/").data)
    c_res = client.post(
        "/customers/create",
        data={"csrf_token": cust_csrf, "name": "Cloud Client", "email": "client@cloud.example", "state": "Karnataka"},
        follow_redirects=True,
    )
    assert c_res.status_code == 200 and b"Cloud Client" in c_res.data

    prod_csrf = extract_csrf(client.get("/products/").data)
    p_res = client.post(
        "/products/create",
        data={
            "csrf_token": prod_csrf,
            "item_type": "service",
            "name": "Cloud Architecture Audit",
            "product_code": "CLD-01",
            "unit_price": "15000.00",
            "tax_rate": "18",
        },
        follow_redirects=True,
    )
    assert p_res.status_code == 200 and b"Cloud Architecture Audit" in p_res.data

    with app.app_context():
        biz = Business.query.filter_by(name="Cloud Invoice Co").first()
        cust = Customer.query.filter_by(business_id=biz.id).first()
        prod = Product.query.filter_by(business_id=biz.id).first()
        cust_id, prod_id = cust.id, prod.id

    # 4. Create Draft Invoice -> Edit Draft -> Issue -> PDF Generation -> Reports
    inv_csrf = extract_csrf(client.get("/invoices/create").data)
    draft_res = client.post(
        "/invoices/create",
        data={
            "csrf_token": inv_csrf,
            "document_type": "invoice",
            "save_action": "draft",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-12",
            "customer_id": str(cust_id),
            "customer_name": "Cloud Client",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_product_id[]": [str(prod_id)],
            "item_code[]": ["CLD-01"],
            "item_description[]": ["Cloud Architecture Audit"],
            "item_qty[]": ["1"],
            "item_price[]": ["15000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
        },
        follow_redirects=True,
    )
    assert draft_res.status_code == 200

    with app.app_context():
        inv = Invoice.query.filter_by(customer_name="Cloud Client").first()
        assert inv is not None and inv.status == "draft"
        inv_id = inv.id

    edit_csrf = extract_csrf(client.get(f"/invoices/{inv_id}/edit").data)
    edit_res = client.post(
        f"/invoices/{inv_id}/edit",
        data={
            "csrf_token": edit_csrf,
            "document_type": "invoice",
            "save_action": "issue",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-12",
            "customer_id": str(cust_id),
            "customer_name": "Cloud Client",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_product_id[]": [str(prod_id)],
            "item_code[]": ["CLD-01"],
            "item_description[]": ["Cloud Architecture Audit Updated"],
            "item_qty[]": ["2"],
            "item_price[]": ["15000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
        },
        follow_redirects=True,
    )
    assert edit_res.status_code == 200 and b"Cloud Architecture Audit Updated" in edit_res.data
    assert b'data-track-event="pdf_downloaded"' in edit_res.data
    assert b'data-track-event="whatsapp_shared"' in edit_res.data
    assert b'data-track-event="sms_shared"' in edit_res.data

    pdf_res = client.get(f"/invoices/{inv_id}/pdf")
    assert pdf_res.status_code == 200 and pdf_res.data.startswith(b"%PDF")

    for page in ("/reports/", "/settings"):
        r = client.get(page, headers=https_headers)
        assert r.status_code == 200
