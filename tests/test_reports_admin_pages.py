from datetime import date, timedelta
from app.extensions import db
from app.models import Notification, SupportRequest, User
from tests.conftest import extract_csrf, login_user, logout_user, register_user


def test_all_public_and_app_pages_render_and_reports_csv(client, app):
    public_routes = ["/", "/about", "/features", "/pricing", "/login", "/register", "/support", "/privacy", "/terms"]
    for route in public_routes:
        res = client.get(route)
        assert res.status_code == 200, f"Public route {route} failed"

    register_user(client, "Tester", "Test Corp", "tester@example.com")
    dash = client.get("/dashboard")
    csrf = extract_csrf(dash.data)

    # Create an overdue invoice to trigger overdue notification & reports data
    past_due = (date.today() - timedelta(days=5)).isoformat()
    past_inv = (date.today() - timedelta(days=15)).isoformat()
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf,
            "invoice_number": "TST-001",
            "invoice_date": past_inv,
            "due_date": past_due,
            "currency": "INR",
            "customer_name": "Acme Buyer",
            "is_gst_enabled": "on",
            "place_of_supply": "Karnataka",
            "item_description[]": ["Audit"],
            "item_qty[]": ["1"],
            "item_price[]": ["2500.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )

    app_routes = [
        "/dashboard",
        "/invoices/",
        "/invoices/create",
        "/customers/",
        "/products/",
        "/payments/",
        "/reports/",
        "/notifications",
        "/settings",
        "/profile",
        "/support",
    ]
    for route in app_routes:
        res = client.get(route)
        assert res.status_code == 200, f"App route {route} failed"

    # Overdue notification auto-generated
    with app.app_context():
        over_n = Notification.query.filter_by(notif_type="overdue").first()
        assert over_n is not None

    # CSV exports for all tabs
    for tab in ("daily", "weekly", "monthly", "annual", "customers", "paid", "pending", "gst"):
        rep = client.get(f"/reports/?tab={tab}")
        assert rep.status_code == 200
        csv_res = client.get(f"/reports/export?tab={tab}")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.mimetype

    # Workspace JSON backup
    bak = client.get("/settings/backup")
    assert bak.status_code == 200
    assert bak.mimetype == "application/json"
    assert b"TST-001" in bak.data


def test_admin_rbac_and_support_workflow(client, app):
    # Normal user cannot access /admin/
    register_user(client, "Regular", "Regular Co", "reg@example.com")
    assert client.get("/admin/").status_code == 403

    # Submit support request
    sup_get = client.get("/support")
    csrf = extract_csrf(sup_get.data)
    client.post(
        "/support",
        data={
            "csrf_token": csrf,
            "name": "Regular",
            "email": "reg@example.com",
            "subject": "Need help",
            "message": "Testing support ticket",
        },
        follow_redirects=True,
    )
    logout_user(client)

    # Create admin user
    with app.app_context():
        adm = User(full_name="Admin", email="admin@deepgroups.local", role="admin", plan="BUSINESS")
        adm.set_password("AdminPass123!")
        db.session.add(adm)
        db.session.commit()

    login_user(client, "admin@deepgroups.local", "AdminPass123!")
    adm_res = client.get("/admin/")
    assert adm_res.status_code == 200
    assert b"reg@example.com" in adm_res.data
    # Admin panel must NEVER expose private invoice numbers or customer amounts
    assert b"TST-001" not in adm_res.data
