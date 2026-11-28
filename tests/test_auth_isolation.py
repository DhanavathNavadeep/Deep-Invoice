import re
from app.extensions import db
from app.models import Business, Customer, Invoice, Product, User
from tests.conftest import extract_csrf, login_user, logout_user, register_user


def test_register_login_logout_and_password_reset(client, app):
    res = register_user(client, "Alice Verma", "Alice Studio", "alice@example.com")
    assert res.status_code == 200
    assert b"Alice Studio" in res.data

    res_out = logout_user(client)
    assert res_out.status_code == 200
    assert b"Smart Invoicing Made Simple." in res_out.data

    # Protected route redirects to login
    unauth = client.get("/dashboard", follow_redirects=False)
    assert unauth.status_code == 302

    # Forgot password generates local dev reset link
    fp_get = client.get("/forgot-password")
    token = extract_csrf(fp_get.data)
    fp_post = client.post(
        "/forgot-password",
        data={"csrf_token": token, "email": "alice@example.com"},
        follow_redirects=True,
    )
    assert fp_post.status_code == 200
    html = fp_post.data.decode("utf-8")
    m = re.search(r"(/reset-password/[A-Za-z0-9_-]+)", html)
    assert m, "Reset URL should appear in test/local mode"
    reset_path = m.group(1)

    rp_get = client.get(reset_path)
    rp_token = extract_csrf(rp_get.data)
    rp_post = client.post(
        reset_path,
        data={
            "csrf_token": rp_token,
            "password": "NewPassword99!",
            "confirm_password": "NewPassword99!",
        },
        follow_redirects=True,
    )
    assert rp_post.status_code == 200
    assert b"Your password has been reset" in rp_post.data

    # Old password fails, new password succeeds
    bad = login_user(client, "alice@example.com", "StrongPass123!")
    assert b"Invalid email or password" in bad.data
    good = login_user(client, "alice@example.com", "NewPassword99!")
    assert b"Dashboard" in good.data


def test_user_data_isolation_idor_protection(client, app):
    # User A registers & creates customer, product, invoice
    register_user(client, "User A", "Biz Alpha", "a@example.com")
    dash = client.get("/customers/")
    csrf_a = extract_csrf(dash.data)

    client.post(
        "/customers/create",
        data={"csrf_token": csrf_a, "name": "Secret Client A", "state": "Karnataka"},
        follow_redirects=True,
    )
    client.post(
        "/products/create",
        data={"csrf_token": csrf_a, "name": "Secret Product A", "unit_price": "1000.00", "tax_rate": "18"},
        follow_redirects=True,
    )
    inv_form = client.get("/invoices/create")
    csrf_inv = extract_csrf(inv_form.data)
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf_inv,
            "invoice_number": "ALPHA-001",
            "invoice_date": "2026-11-01",
            "due_date": "2026-11-15",
            "currency": "INR",
            "customer_name": "Secret Client A",
            "item_description[]": ["Alpha Service"],
            "item_qty[]": ["1"],
            "item_price[]": ["1000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )

    with app.app_context():
        cust_a_id = Customer.query.filter_by(name="Secret Client A").first().id
        prod_a_id = Product.query.filter_by(name="Secret Product A").first().id
        inv_a_id = Invoice.query.filter_by(invoice_number="ALPHA-001").first().id

    logout_user(client)

    # User B registers and tries to access User A's records
    register_user(client, "User B", "Biz Beta", "b@example.com")
    assert client.get(f"/customers/{cust_a_id}").status_code == 404
    assert client.get(f"/invoices/{inv_a_id}").status_code == 404
    assert client.get(f"/invoices/{inv_a_id}/pdf").status_code == 404
    assert client.get(f"/invoices/{inv_a_id}/edit").status_code == 404

    dash_b = client.get("/dashboard")
    csrf_b = extract_csrf(dash_b.data)
    assert client.post(f"/products/{prod_a_id}/delete", data={"csrf_token": csrf_b}).status_code == 404
    assert client.post(
        "/payments/record",
        data={"csrf_token": csrf_b, "invoice_id": str(inv_a_id), "amount": "100"},
    ).status_code == 404


def test_mobile_phone_manual_login_profile_and_firebase_google_phone_login(client, app, monkeypatch):
    # 1. Login & register UI show Google Sign-In, manual Google ID/email/phone, and Mobile OTP tabs
    lg = client.get("/login")
    assert lg.status_code == 200
    assert b"Continue with Google" in lg.data
    assert b"Email, Google ID, or Mobile Number" in lg.data
    assert b"Mobile Phone OTP" in lg.data
    assert b"auth_firebase.js" in lg.data

    rg = client.get("/register")
    assert rg.status_code == 200
    assert b"Sign Up with Google" in rg.data
    assert b"Mobile Phone (Optional)" in rg.data

    # 2. Register with Gmail/Google ID + mobile phone number and sign in manually via mobile number
    csrf_reg = extract_csrf(rg.data)
    res_reg = client.post(
        "/register",
        data={
            "csrf_token": csrf_reg,
            "full_name": "Kiran Rao",
            "business_name": "Rao Enterprises",
            "email": "kiran.rao@gmail.com",
            "phone": "9876543210",
            "currency": "INR",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
        follow_redirects=True,
    )
    assert res_reg.status_code == 200 and b"Rao Enterprises" in res_reg.data

    with app.app_context():
        u = User.query.filter_by(email="kiran.rao@gmail.com").first()
        assert u is not None and u.phone == "+919876543210"

    # Update profile phone number
    prof_csrf = extract_csrf(client.get("/profile").data)
    prof_res = client.post(
        "/profile",
        data={
            "csrf_token": prof_csrf,
            "action": "update_profile",
            "full_name": "Kiran Rao",
            "email": "kiran.rao@gmail.com",
            "phone": "+91 91234 56789",
        },
        follow_redirects=True,
    )
    assert prof_res.status_code == 200 and b"Profile details updated." in prof_res.data

    logout_user(client)

    # Manual login using 10-digit mobile number + password
    csrf_lg = extract_csrf(client.get("/login").data)
    mob_login = client.post(
        "/login",
        data={"csrf_token": csrf_lg, "email": "9123456789", "password": "StrongPass123!"},
        follow_redirects=True,
    )
    assert mob_login.status_code == 200 and b"Dashboard" in mob_login.data
    logout_user(client)

    # 3. Cryptographic RS256 Firebase ID token verification for Google & Mobile Phone OTP
    import time
    import jwt as pyjwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from google.oauth2 import id_token as google_id_token

    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_pem = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    def _verify_with_test_rsa(token, _req, audience=None):
        return pyjwt.decode(
            token,
            pub_pem,
            algorithms=["RS256"],
            audience=audience,
            issuer=f"https://securetoken.google.com/{audience}",
        )

    monkeypatch.setattr(google_id_token, "verify_firebase_token", _verify_with_test_rsa)

    now = int(time.time())
    google_tok = pyjwt.encode(
        {
            "iss": "https://securetoken.google.com/deep-invoice-2a841",
            "aud": "deep-invoice-2a841",
            "sub": "fb_uid_google_101",
            "iat": now - 10,
            "exp": now + 600,
            "email": "navadeep.google@gmail.com",
            "email_verified": True,
            "name": "Navadeep Google",
            "firebase": {"sign_in_provider": "google.com"},
        },
        priv_key,
        algorithm="RS256",
    )

    csrf_fb = extract_csrf(client.get("/login").data)
    g_resp = client.post(
        "/auth/firebase",
        json={"id_token": google_tok},
        headers={"X-CSRFToken": csrf_fb},
    )
    assert g_resp.status_code == 200
    assert g_resp.get_json()["ok"] is True
    assert g_resp.get_json()["provider"] == "google"
    assert client.get("/dashboard").status_code == 200
    logout_user(client)

    phone_tok = pyjwt.encode(
        {
            "iss": "https://securetoken.google.com/deep-invoice-2a841",
            "aud": "deep-invoice-2a841",
            "sub": "fb_uid_phone_202",
            "iat": now - 10,
            "exp": now + 600,
            "phone_number": "+919988776655",
            "firebase": {"sign_in_provider": "phone"},
        },
        priv_key,
        algorithm="RS256",
    )

    csrf_fb2 = extract_csrf(client.get("/login").data)
    p_resp = client.post(
        "/auth/firebase",
        json={"id_token": phone_tok},
        headers={"X-CSRFToken": csrf_fb2},
    )
    assert p_resp.status_code == 200
    assert p_resp.get_json()["ok"] is True
    assert p_resp.get_json()["provider"] == "phone"

    with app.app_context():
        fb_user = User.query.filter_by(firebase_uid="fb_uid_phone_202").first()
        assert fb_user is not None and fb_user.phone == "+919988776655"
        assert fb_user.get_active_business() is not None

    # Invalid / forged token rejected cleanly with 401
    logout_user(client)
    csrf_fb3 = extract_csrf(client.get("/login").data)
    bad_fb = client.post(
        "/auth/firebase",
        json={"id_token": "not.a.valid.jwt"},
        headers={"X-CSRFToken": csrf_fb3},
    )
    assert bad_fb.status_code == 401

