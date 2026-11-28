import time
from decimal import Decimal

import jwt as pyjwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.oauth2 import id_token as google_id_token

from app.extensions import db
from app.models import Business, Customer, Invoice, Payment, PlatformSetting, Quotation, User
from tests.conftest import extract_csrf, logout_user, register_user


def test_google_identity_services_verified_login_and_account_linking(client, app, monkeypatch):
    # 1. Without GOOGLE_CLIENT_ID set, Google login endpoint rejects cleanly (no fake login)
    csrf0 = extract_csrf(client.get("/login").data)
    unconf = client.post("/auth/google", json={"credential": "dummy"}, headers={"X-CSRFToken": csrf0})
    assert unconf.status_code == 503

    # 2. Configure GOOGLE_CLIENT_ID and render official Google Identity Services widget
    test_cid = "348858797924-testclient.apps.googleusercontent.com"
    app.config["GOOGLE_CLIENT_ID"] = test_cid
    lg_html = client.get("/login").data
    assert b"accounts.google.com/gsi/client" in lg_html
    assert test_cid.encode("utf-8") in lg_html

    # Sign a real RS256 ID token and verify cryptographic validator + account creation & linking
    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_pem = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    def _verify_test_oauth(token, _req, audience=None):
        return pyjwt.decode(token, pub_pem, algorithms=["RS256"], audience=audience)

    monkeypatch.setattr(google_id_token, "verify_oauth2_token", _verify_test_oauth)

    now = int(time.time())
    tok_new = pyjwt.encode(
        {
            "iss": "https://accounts.google.com",
            "aud": test_cid,
            "sub": "google-sub-10001",
            "email": "gis.owner@gmail.com",
            "email_verified": True,
            "name": "GIS Business Owner",
            "iat": now - 10,
            "exp": now + 600,
        },
        priv_key,
        algorithm="RS256",
    )

    csrf1 = extract_csrf(client.get("/login").data)
    g1 = client.post("/auth/google", json={"credential": tok_new}, headers={"X-CSRFToken": csrf1})
    assert g1.status_code == 200 and g1.get_json()["ok"] is True
    assert client.get("/dashboard").status_code == 200

    with app.app_context():
        u = User.query.filter_by(email="gis.owner@gmail.com").first()
        assert u is not None and u.google_sub == "google-sub-10001" and u.auth_provider == "google"
        assert u.get_active_business() is not None

    # Tampered / invalid issuer token rejected with 401
    logout_user(client)
    bad_iss_tok = pyjwt.encode(
        {
            "iss": "https://evil.example.com",
            "aud": test_cid,
            "sub": "bad-sub",
            "email": "bad@example.com",
            "email_verified": True,
            "iat": now - 10,
            "exp": now + 600,
        },
        priv_key,
        algorithm="RS256",
    )
    csrf2 = extract_csrf(client.get("/login").data)
    g_bad = client.post("/auth/google", json={"credential": bad_iss_tok}, headers={"X-CSRFToken": csrf2})
    assert g_bad.status_code == 401

    # Secure account linking onto existing password user with matching verified email
    register_user(client, "Existing Owner", "Linked Biz", "linked.user@gmail.com")
    logout_user(client)
    tok_link = pyjwt.encode(
        {
            "iss": "accounts.google.com",
            "aud": test_cid,
            "sub": "google-sub-20002",
            "email": "linked.user@gmail.com",
            "email_verified": True,
            "name": "Existing Owner",
            "iat": now - 10,
            "exp": now + 600,
        },
        priv_key,
        algorithm="RS256",
    )
    csrf3 = extract_csrf(client.get("/login").data)
    g2 = client.post("/auth/google", json={"credential": tok_link}, headers={"X-CSRFToken": csrf3})
    assert g2.status_code == 200 and g2.get_json()["ok"] is True
    with app.app_context():
        u2 = User.query.filter_by(email="linked.user@gmail.com").first()
        assert u2.google_sub == "google-sub-20002"


def test_edit_quotation_payment_receipt_pdf_expense_pdf_and_plan_limits(client, app):
    register_user(client, "Master Tester", "Master Biz", "master@example.com")
    with app.app_context():
        biz = Business.query.filter_by(name="Master Biz").first()
        cust = Customer(business_id=biz.id, name="Priya Sharma", state="Karnataka", email="priya@example.com")
        db.session.add(cust)
        db.session.commit()
        cust_id = cust.id

    # 1. Create quotation -> Edit quotation -> Download PDF
    q_csrf = extract_csrf(client.get("/quotations/create").data)
    q_create = client.post(
        "/quotations/create",
        data={
            "csrf_token": q_csrf,
            "quotation_number": "QT-EDIT-001",
            "quotation_date": "2026-11-28",
            "expiry_date": "2026-12-12",
            "customer_id": str(cust_id),
            "customer_name": "Priya Sharma",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_description[]": ["Initial Scope"],
            "item_qty[]": ["1"],
            "item_price[]": ["4000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
        },
        follow_redirects=True,
    )
    assert q_create.status_code == 200

    with app.app_context():
        qt = Quotation.query.filter_by(quotation_number="QT-EDIT-001").first()
        assert qt is not None
        qid = qt.id

    q_edit_page = client.get(f"/quotations/{qid}/edit")
    assert q_edit_page.status_code == 200 and b"Initial Scope" in q_edit_page.data
    q_edit_csrf = extract_csrf(q_edit_page.data)
    q_edit = client.post(
        f"/quotations/{qid}/edit",
        data={
            "csrf_token": q_edit_csrf,
            "quotation_number": "QT-EDIT-001",
            "quotation_date": "2026-11-28",
            "expiry_date": "2026-12-20",
            "customer_id": str(cust_id),
            "customer_name": "Priya Sharma",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_description[]": ["Revised Scope"],
            "item_qty[]": ["2"],
            "item_price[]": ["4500.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
        },
        follow_redirects=True,
    )
    assert q_edit.status_code == 200 and b"Revised Scope" in q_edit.data

    # 2. Issue invoice -> record partial payment -> download Payment Receipt PDF
    inv_csrf = extract_csrf(client.get("/invoices/create").data)
    client.post(
        "/invoices/create",
        data={
            "csrf_token": inv_csrf,
            "document_type": "invoice",
            "save_action": "issue",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-12",
            "customer_id": str(cust_id),
            "customer_name": "Priya Sharma",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_description[]": ["Consulting Retainer"],
            "item_qty[]": ["1"],
            "item_price[]": ["10000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
        },
        follow_redirects=True,
    )
    with app.app_context():
        inv_id = Invoice.query.filter_by(customer_name="Priya Sharma").first().id

    pay_csrf = extract_csrf(client.get("/payments/").data)
    client.post(
        "/payments/record",
        data={
            "csrf_token": pay_csrf,
            "invoice_id": str(inv_id),
            "amount": "5000.00",
            "payment_date": "2026-11-28",
            "method": "UPI",
            "reference": "UTR-TEST-991",
        },
        follow_redirects=True,
    )
    with app.app_context():
        pm = Payment.query.filter_by(invoice_id=inv_id).first()
        assert pm is not None and pm.amount == Decimal("5000.00")
        pm_id = pm.id

    rec_pdf = client.get(f"/payments/{pm_id}/receipt")
    assert rec_pdf.status_code == 200 and rec_pdf.data.startswith(b"%PDF")

    # 3. Expense report PDF download
    exp_pdf = client.get("/reports/pdf?tab=expenses")
    assert exp_pdf.status_code == 200 and exp_pdf.data.startswith(b"%PDF")

    # 4. Plan limits enforcement when demo_mode is False (Free plan: 1 business limit)
    with app.app_context():
        ps = PlatformSetting.get_solo()
        ps.demo_mode = False
        db.session.commit()

    set_csrf = extract_csrf(client.get("/settings").data)
    biz_res = client.post(
        "/settings/businesses/create",
        data={"csrf_token": set_csrf, "new_business_name": "Second Branch Co", "new_currency": "INR"},
        follow_redirects=True,
    )
    assert biz_res.status_code == 200
    assert b"plan limit (1 businesses)" in biz_res.data
