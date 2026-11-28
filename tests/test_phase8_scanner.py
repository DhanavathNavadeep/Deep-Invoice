import io
from decimal import Decimal

from app.extensions import db
from app.models import Business, Customer, Invoice, Product, ScanHistory, User
from app.utils.scanner import parse_scanned_code, validate_barcode
from tests.conftest import extract_csrf, logout_user, register_user


def _csrf_headers(client, url="/scanner/"):
    resp = client.get(url)
    assert resp.status_code == 200
    return {"X-CSRFToken": extract_csrf(resp.data)}


def test_barcode_validation_and_xss_scan_rejection(client, app):
    # Direct utility checks across supported retail & industrial formats
    ok, code, fmt = validate_barcode("8901234567890", "EAN-13")
    assert ok is True and code == "8901234567890" and fmt == "EAN-13"

    ok_bad, _, err_bad = validate_barcode("8901234567899", "EAN-13")
    assert ok_bad is False and "check digit" in err_bad.lower()

    ok_ean8, _, fmt_ean8 = validate_barcode("96385074", "EAN-8")
    assert ok_ean8 is True and fmt_ean8 == "EAN-8"

    ok_upca, _, fmt_upca = validate_barcode("036000291452", "UPC-A")
    assert ok_upca is True and fmt_upca == "UPC-A"

    ok_upce, _, fmt_upce = validate_barcode("0123456", "UPC-E")
    assert ok_upce is True and fmt_upce == "UPC-E"

    ok_c39, c39_norm, fmt_c39 = validate_barcode("abc-123", "Code 39")
    assert ok_c39 is True and c39_norm == "ABC-123" and fmt_c39 == "Code 39"

    ok_c128, _, fmt_c128 = validate_barcode("SKU-9981-AB", "Code 128")
    assert ok_c128 is True and fmt_c128 == "Code 128"

    # Parse payloads safely without executing scripts
    assert parse_scanned_code("<script>alert(1)</script>")[0] is False
    assert parse_scanned_code("javascript:alert(1)")[0] is False
    ok_qr, tok_qr, _ = parse_scanned_code("DEEPINVOICE:ITEM:DI-PRD-ABC12345")
    assert ok_qr is True and tok_qr == "DI-PRD-ABC12345"
    ok_url, tok_url, _ = parse_scanned_code("https://app.deepinvoice.in/scanner/item/DI-SRV-99887766?ref=qr")
    assert ok_url is True and tok_url == "DI-SRV-99887766"

    # HTTP lookup rejects malicious payload with 400 and logs invalid scan in ScanHistory
    register_user(client, "Scanner Admin", "Scan Security Biz", "scansec@example.com")
    headers = _csrf_headers(client)
    bad_resp = client.post(
        "/scanner/api/lookup",
        json={"code": "<script>alert('xss')</script>", "scan_mode": "product_qr"},
        headers=headers,
    )
    assert bad_resp.status_code == 400
    bad_data = bad_resp.get_json()
    assert bad_data["valid"] is False
    assert bad_data["found"] is False

    with app.app_context():
        hist = ScanHistory.query.filter_by(scan_result="invalid").first()
        assert hist is not None


def test_quick_create_lookup_duplicates_and_search(client, app):
    register_user(client, "Priya Trader", "Priya Retail Mart", "priya@example.com")
    headers = _csrf_headers(client)

    # Create a tracked product via scanner quick-create
    p_resp = client.post(
        "/scanner/api/quick-create",
        json={
            "item_type": "product",
            "name": "Barcode Scanner USB",
            "product_code": "HW-USB-01",
            "barcode_number": "8901234567890",
            "barcode_format": "EAN-13",
            "description": "2D Laser Wired Scanner",
            "category": "POS Hardware",
            "unit_price": "2499.00",
            "purchase_price": "1650.00",
            "tax_rate": "18",
            "hsn_sac": "84719000",
            "track_inventory": True,
            "stock_quantity": "8",
            "unit_of_measurement": "pcs",
        },
        headers=headers,
    )
    assert p_resp.status_code == 201
    p_data = p_resp.get_json()
    assert p_data["ok"] is True
    prod_item = p_data["item"]
    assert prod_item["barcode_number"] == "8901234567890"
    assert prod_item["qr_identifier"].startswith("DI-PRD-")

    # Create a service via scanner quick-create
    s_resp = client.post(
        "/scanner/api/quick-create",
        json={
            "item_type": "service",
            "name": "Annual POS Maintenance",
            "product_code": "SRV-AMC-01",
            "qr_identifier": "DI-SRV-AMC001",
            "description": "On-site & remote support",
            "category": "Support",
            "unit_price": "5000.00",
            "tax_rate": "18",
            "hsn_sac": "998719",
            "unit_of_measurement": "year",
        },
        headers=headers,
    )
    assert s_resp.status_code == 201
    srv_item = s_resp.get_json()["item"]
    assert srv_item["item_type"] == "service"
    assert srv_item["track_inventory"] is False

    # Duplicate barcode, product code, and QR identifier are rejected with 409
    dup_bc = client.post(
        "/scanner/api/quick-create",
        json={"item_type": "product", "name": "Other", "barcode_number": "8901234567890", "unit_price": "100"},
        headers=headers,
    )
    assert dup_bc.status_code == 409

    dup_sku = client.post(
        "/scanner/api/quick-create",
        json={"item_type": "product", "name": "Other 2", "product_code": "HW-USB-01", "unit_price": "100"},
        headers=headers,
    )
    assert dup_sku.status_code == 409

    dup_qr = client.post(
        "/scanner/api/quick-create",
        json={"item_type": "service", "name": "Other Srv", "qr_identifier": "DI-SRV-AMC001", "unit_price": "100"},
        headers=headers,
    )
    assert dup_qr.status_code == 409

    # Lookup by raw EAN-13 barcode
    l_bc = client.post("/scanner/api/lookup", json={"code": "8901234567890"}, headers=headers)
    assert l_bc.status_code == 200 and l_bc.get_json()["found"] is True
    assert l_bc.get_json()["item"]["id"] == prod_item["id"]

    # Lookup service via DEEPINVOICE:ITEM QR format
    l_qr = client.post(
        "/scanner/api/lookup",
        json={"code": "DEEPINVOICE:ITEM:DI-SRV-AMC001", "item_type": "service"},
        headers=headers,
    )
    assert l_qr.status_code == 200 and l_qr.get_json()["found"] is True
    assert l_qr.get_json()["item"]["id"] == srv_item["id"]

    # Not-found valid code returns found=False, valid=True
    l_nf = client.post("/scanner/api/lookup", json={"code": "UNKNOWN-CODE-777"}, headers=headers)
    assert l_nf.status_code == 200
    assert l_nf.get_json()["valid"] is True and l_nf.get_json()["found"] is False

    # Manual search filtering by item_type
    sr_srv = client.get("/scanner/api/search?item_type=service&q=Maintenance")
    assert sr_srv.status_code == 200
    items = sr_srv.get_json()["items"]
    assert len(items) == 1 and items[0]["product_code"] == "SRV-AMC-01"


def test_qr_images_label_pdf_pages_and_csv_bulk_import(client, app):
    register_user(client, "Vikram Store", "Vikram Electronics", "vikram@example.com")
    resp = client.get("/products/")
    csrf = extract_csrf(resp.data)

    # CSV template endpoint
    tpl = client.get("/products/import-template")
    assert tpl.status_code == 200
    assert b"barcode_number" in tpl.data and b"item_type" in tpl.data

    # Bulk CSV import (2 valid rows + 1 duplicate SKU row)
    csv_body = (
        "item_type,name,product_code,barcode_number,barcode_format,description,category,unit_price,purchase_price,tax_rate,hsn_sac,stock_quantity,low_stock_threshold,unit_of_measurement\n"
        "product,Thermal Roll Pack,SKU-ROLL-1,8901234567890,EAN-13,80mm thermal paper,Consumables,450.00,280.00,18,4802,25,5,pack\n"
        "service,Printer Installation,SRV-INST-1,,,On-site configuration,Services,1200.00,0,18,998719,0,0,visit\n"
        "product,Duplicate SKU Row,SKU-ROLL-1,,,Should skip,Misc,100.00,50.00,18,1234,5,1,pcs\n"
    ).encode("utf-8")
    imp = client.post(
        "/products/import",
        data={"csrf_token": csrf, "csv_file": (io.BytesIO(csv_body), "catalogue.csv")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert imp.status_code == 200
    assert b"2 item(s) imported, 1 skipped" in imp.data

    with app.app_context():
        p = Product.query.filter_by(product_code="SKU-ROLL-1").first()
        assert p is not None and p.stock_quantity == Decimal("25.000")
        pid = p.id
        qr_id = p.qr_identifier

    # Render scanner pages
    for path in ("/scanner/", "/scanner/qr-generator", "/scanner/history"):
        r = client.get(path)
        assert r.status_code == 200, f"Failed page {path}"

    # Item QR PNG + SVG, Catalogue QR, Business QR, Label PDF, Item QR deep link
    png = client.get(f"/scanner/qr/item/{pid}.png")
    assert png.status_code == 200 and png.data.startswith(b"\x89PNG")

    svg = client.get(f"/scanner/qr/item/{pid}.svg")
    assert svg.status_code == 200 and b"<svg" in svg.data

    cat_png = client.get("/scanner/qr/catalogue.png")
    assert cat_png.status_code == 200 and cat_png.data.startswith(b"\x89PNG")

    biz_png = client.get("/scanner/qr/business.png")
    assert biz_png.status_code == 200 and biz_png.data.startswith(b"\x89PNG")

    pdf_labels = client.get(f"/scanner/labels/pdf?ids={pid}")
    assert pdf_labels.status_code == 200 and pdf_labels.data.startswith(b"%PDF")

    qr_redir = client.get(f"/scanner/item/{qr_id}", follow_redirects=False)
    assert qr_redir.status_code == 302


def test_invoice_scanner_ui_stock_guard_scan_history_and_isolation(client, app):
    # User A sets up customer & tracked inventory item (stock=3)
    register_user(client, "Alpha Owner", "Alpha Traders", "alpha8@example.com")
    headers_a = _csrf_headers(client, "/invoices/create")
    inv_page = client.get("/invoices/create")
    assert inv_page.status_code == 200
    assert b"Scan Product" in inv_page.data
    assert b"Scan Service" in inv_page.data
    assert b"Search Manually" in inv_page.data
    assert b"invPhotoScanBtn" in inv_page.data
    sc_hub = client.get("/scanner/")
    assert sc_hub.status_code == 200
    assert b"hubPhotoScanBtn" in sc_hub.data and b'capture="environment"' in sc_hub.data

    p_resp = client.post(
        "/scanner/api/quick-create",
        json={
            "item_type": "product",
            "name": "Wireless Receipt Printer",
            "product_code": "PRN-WL-01",
            "barcode_number": "8901234567890",
            "unit_price": "5000.00",
            "tax_rate": "18",
            "track_inventory": True,
            "stock_quantity": "3",
        },
        headers=headers_a,
    )
    assert p_resp.status_code == 201
    prod_a = p_resp.get_json()["item"]

    with app.app_context():
        biz_a = Business.query.filter_by(name="Alpha Traders").first()
        cust_a = Customer(business_id=biz_a.id, name="Kiran Buyer", state="Karnataka", email="kiran@example.com")
        db.session.add(cust_a)
        db.session.commit()
        cust_a_id = cust_a.id

    # Attempt issuing qty=5 when stock=3 and allow_overselling=False -> blocked with alert & stock preserved
    csrf_inv = extract_csrf(client.get("/invoices/create").data)
    fail_inv = client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf_inv,
            "document_type": "invoice",
            "save_action": "issue",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-12",
            "customer_id": str(cust_a_id),
            "customer_name": "Kiran Buyer",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_product_id[]": [str(prod_a["id"])],
            "item_code[]": [prod_a["product_code"]],
            "item_hsn[]": [""],
            "item_description[]": [prod_a["name"]],
            "item_qty[]": ["5"],
            "item_price[]": ["5000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "scanned_codes[]": ["8901234567890"],
        },
        follow_redirects=True,
    )
    assert fail_inv.status_code == 200
    assert b"Insufficient stock" in fail_inv.data

    with app.app_context():
        assert db.session.get(Product, prod_a["id"]).stock_quantity == Decimal("3.000")

    # Issue qty=2 with scanned_codes[] -> succeeds, deducts stock to 1, links ScanHistory to invoice, and serves invoice QR
    csrf_inv2 = extract_csrf(client.get("/invoices/create").data)
    ok_inv = client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf_inv2,
            "document_type": "invoice",
            "save_action": "issue",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-12",
            "customer_id": str(cust_a_id),
            "customer_name": "Kiran Buyer",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_product_id[]": [str(prod_a["id"])],
            "item_code[]": [prod_a["product_code"]],
            "item_hsn[]": [""],
            "item_description[]": [prod_a["name"]],
            "item_qty[]": ["2"],
            "item_price[]": ["5000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "scanned_codes[]": ["8901234567890"],
        },
        follow_redirects=True,
    )
    assert ok_inv.status_code == 200

    with app.app_context():
        prod_db = db.session.get(Product, prod_a["id"])
        assert prod_db.stock_quantity == Decimal("1.000")
        inv_db = Invoice.query.filter_by(business_id=prod_db.business_id).first()
        assert inv_db is not None
        inv_id = inv_db.id
        linked_scan = ScanHistory.query.filter_by(invoice_id=inv_id, scanned_code="8901234567890").first()
        assert linked_scan is not None

    inv_qr = client.get(f"/scanner/qr/invoice/{inv_id}.png")
    assert inv_qr.status_code == 200 and inv_qr.data.startswith(b"\x89PNG")

    # Multi-tenant isolation: User B cannot view User A's QR, lookup User A's barcode as found, or print User A's invoice QR
    logout_user(client)
    register_user(client, "Beta Owner", "Beta Traders", "beta8@example.com")
    headers_b = _csrf_headers(client)

    iso_lookup = client.post("/scanner/api/lookup", json={"code": "8901234567890"}, headers=headers_b)
    assert iso_lookup.status_code == 200 and iso_lookup.get_json()["found"] is False

    assert client.get(f"/scanner/qr/item/{prod_a['id']}.png").status_code == 404
    assert client.get(f"/scanner/item/{prod_a['qr_identifier']}").status_code == 404
    assert client.get(f"/scanner/qr/invoice/{inv_id}.png").status_code == 404


def test_cross_device_host_and_password_masking_controls(client):
    for auth_url in ("/login", "/register"):
        r = client.get(auth_url)
        assert r.status_code == 200
        assert b'type="password"' in r.data
        assert b'autocomplete="new-password"' in r.data
        assert b"toggle-password-btn" in r.data

    with open("app.py", "r", encoding="utf-8") as f:
        runner_src = f.read()
    assert 'os.environ.get("HOST", "0.0.0.0")' in runner_src

    for pub_url in ("/", "/contact", "/support"):
        pr = client.get(pub_url)
        assert pr.status_code == 200
        assert b"deepgroupshq@gmail.com" in pr.data

    home = client.get("/")
    assert b"logoWelcomeStage" in home.data
    assert b"logoWelcomeNextBtn" in home.data
    assert b"Next" in home.data
    assert "camera=(self)" in home.headers.get("Permissions-Policy", "")

    # Verify Vercel WSGI entrypoint exposes Flask app
    from api.index import app as vercel_app
    assert vercel_app is not None


def test_invoice_auto_send_mail_whatsapp_sms_and_portal(client, app):
    register_user(client, "Auto Owner", "Auto Send Co", "autosend@example.com")
    with app.app_context():
        biz = Business.query.filter_by(name="Auto Send Co").first()
        cust = Customer(
            business_id=biz.id,
            name="Meera Patel",
            email="meera@client.example",
            phone="9876543210",
            state="Karnataka",
        )
        db.session.add(cust)
        db.session.commit()
        cust_id = cust.id

    csrf = extract_csrf(client.get("/invoices/create").data)
    res = client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf,
            "document_type": "invoice",
            "save_action": "issue",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-12",
            "customer_id": str(cust_id),
            "customer_name": "Meera Patel",
            "customer_email": "meera@client.example",
            "customer_phone": "9876543210",
            "customer_state": "Karnataka",
            "currency": "INR",
            "item_description[]": ["Monthly Retainer"],
            "item_qty[]": ["1"],
            "item_price[]": ["3000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "auto_send_email": "on",
            "auto_send_whatsapp": "on",
            "auto_send_sms": "on",
            "auto_include_portal": "on",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    html = res.data.decode("utf-8", errors="ignore")
    assert "Customer Delivery Ready" in html
    assert "https://wa.me/919876543210" in html
    assert "sms:+919876543210?body=" in html
    assert "/portal/" in html

    with app.app_context():
        inv = Invoice.query.filter_by(customer_name="Meera Patel").first()
        assert inv is not None
        inv_id = inv.id

    # Extract generated portal URL from dispatch response and confirm customer can access it
    import re as _re
    m = _re.search(r'href="(https?://[^"]+/portal/[^"]+)"', html)
    assert m is not None
    portal_path = "/" + m.group(1).split("/", 3)[3]
    portal_resp = client.get(portal_path)
    assert portal_resp.status_code == 200
    assert b"Meera Patel" in portal_resp.data

    # Trigger send-all endpoint directly from detail page
    csrf2 = extract_csrf(client.get(f"/invoices/{inv_id}").data)
    send_all = client.post(
        f"/invoices/{inv_id}/send-all",
        data={
            "csrf_token": csrf2,
            "to_email": "meera@client.example",
            "channel_email": "1",
            "channel_whatsapp": "1",
            "channel_sms": "1",
            "include_portal": "1",
        },
        follow_redirects=True,
    )
    assert send_all.status_code == 200
    assert b"Customer delivery channels prepared and logged." in send_all.data



