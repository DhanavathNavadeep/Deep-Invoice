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
