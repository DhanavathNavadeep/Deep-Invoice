from decimal import Decimal
from app.extensions import db
from app.models import Customer, Invoice, Product
from tests.conftest import extract_csrf, register_user


def test_gst_calculations_intra_and_inter_state_and_snapshots(client, app):
    register_user(client, "Owner", "DeepTech", "owner@deeptech.com")

    # Configure business state = Karnataka and GSTIN
    s_get = client.get("/settings")
    csrf = extract_csrf(s_get.data)
    client.post(
        "/settings",
        data={
            "csrf_token": csrf,
            "name": "DeepTech",
            "state": "Karnataka",
            "gstin": "29ABCDE1234F1Z5",
            "currency": "INR",
            "invoice_prefix_format": "DT-{YYYY}-{SEQ}",
            "next_invoice_seq": "1",
            "default_tax_rate": "18.00",
        },
        follow_redirects=True,
    )

    # Create Customer & Product
    client.post(
        "/customers/create",
        data={
            "csrf_token": csrf,
            "name": "Original Customer Name",
            "business_name": "Original Co",
            "billing_address": "10 Original St",
            "state": "Karnataka",
            "gstin": "29AABCO1234F1Z1",
        },
        follow_redirects=True,
    )
    client.post(
        "/products/create",
        data={
            "csrf_token": csrf,
            "name": "Web Retainer",
            "description": "Monthly service",
            "product_code": "WEB-01",
            "hsn_sac": "998314",
            "unit_price": "1000.00",
            "tax_rate": "18.00",
        },
        follow_redirects=True,
    )

    with app.app_context():
        cust = Customer.query.first()
        prod = Product.query.first()
        cust_id, prod_id = cust.id, prod.id

    # 1) Intra-state GST invoice (Karnataka -> Karnataka => CGST 9% + SGST 9%)
    inv_form = client.get("/invoices/create")
    csrf_inv = extract_csrf(inv_form.data)
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf_inv,
            "invoice_number": "DT-2026-0001",
            "invoice_date": "2026-11-10",
            "due_date": "2026-11-24",
            "currency": "INR",
            "customer_id": str(cust_id),
            "customer_name": "Original Customer Name",
            "customer_business_name": "Original Co",
            "customer_address": "10 Original St",
            "customer_state": "Karnataka",
            "customer_gstin": "29AABCO1234F1Z1",
            "is_gst_enabled": "on",
            "place_of_supply": "Karnataka",
            "template_name": "gst",
            "item_product_id[]": [str(prod_id)],
            "item_code[]": ["WEB-01"],
            "item_hsn[]": ["998314"],
            "item_description[]": ["Web Retainer - Monthly service"],
            "item_qty[]": ["2"],
            "item_price[]": ["1000.00"],
            "item_discount[]": ["10"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )

    with app.app_context():
        inv1 = Invoice.query.filter_by(invoice_number="DT-2026-0001").first()
        assert inv1 is not None
        assert inv1.gst_supply_type == "intra_state"
        # 2 * 1000 = 2000; 10% disc = 200; taxable = 1800; 18% GST = 324 (162 CGST + 162 SGST); total = 2124
        assert inv1.subtotal == Decimal("2000.00")
        assert inv1.discount_total == Decimal("200.00")
        assert inv1.taxable_value == Decimal("1800.00")
        assert inv1.cgst_total == Decimal("162.00")
        assert inv1.sgst_total == Decimal("162.00")
        assert inv1.igst_total == Decimal("0.00")
        assert inv1.grand_total == Decimal("2124.00")
        assert inv1.is_draft_document is True  # GST unverified shows draft banner

    # Mutate Customer & Product and confirm saved invoice snapshot stays unchanged!
    client.post(
        f"/customers/{cust_id}/edit",
        data={"csrf_token": csrf, "name": "Mutated Customer Name", "state": "Maharashtra"},
        follow_redirects=True,
    )
    client.post(
        f"/products/{prod_id}/edit",
        data={"csrf_token": csrf, "name": "Web Retainer", "unit_price": "9999.00", "tax_rate": "5.00"},
        follow_redirects=True,
    )
    with app.app_context():
        inv1_reloaded = Invoice.query.filter_by(invoice_number="DT-2026-0001").first()
        assert inv1_reloaded.customer_name == "Original Customer Name"
        assert inv1_reloaded.items[0].unit_price == Decimal("1000.00")
        assert inv1_reloaded.grand_total == Decimal("2124.00")

    # 2) Inter-state GST invoice (Karnataka -> Maharashtra => IGST 18%)
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf_inv,
            "invoice_number": "DT-2026-0002",
            "invoice_date": "2026-11-11",
            "due_date": "2026-11-25",
            "currency": "INR",
            "customer_name": "Mumbai Client",
            "customer_state": "Maharashtra",
            "is_gst_enabled": "on",
            "is_tax_verified": "on",
            "place_of_supply": "Maharashtra",
            "template_name": "modern",
            "item_description[]": ["Consulting"],
            "item_qty[]": ["1"],
            "item_price[]": ["1000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )

    with app.app_context():
        inv2 = Invoice.query.filter_by(invoice_number="DT-2026-0002").first()
        assert inv2.gst_supply_type == "inter_state"
        assert inv2.igst_total == Decimal("180.00")
        assert inv2.cgst_total == Decimal("0.00")
        assert inv2.grand_total == Decimal("1180.00")
        assert inv2.is_draft_document is False
        inv1_id = inv1_reloaded.id
        inv2_id = inv2.id

    # 3) PDF generation across all 5 templates
    for tpl in ("classic", "modern", "minimal", "corporate", "gst"):
        pdf_res = client.get(f"/invoices/{inv1_id}/pdf?template={tpl}")
        assert pdf_res.status_code == 200
        assert pdf_res.mimetype == "application/pdf"
        assert pdf_res.data[:4] == b"%PDF"

    # 4) Partial & Full Payment Recording
    pay_res = client.post(
        "/payments/record",
        data={
            "csrf_token": csrf_inv,
            "invoice_id": str(inv2_id),
            "amount": "500.00",
            "payment_date": "2026-11-12",
            "method": "UPI",
            "reference": "UPI12345",
        },
        follow_redirects=True,
    )
    assert pay_res.status_code == 200
    with app.app_context():
        inv2_p = db.session.get(Invoice, inv2_id)
        assert inv2_p.status == "partially_paid"
        assert inv2_p.amount_paid == Decimal("500.00")
        assert inv2_p.balance_due == Decimal("680.00")

    # Overpayment rejected
    over_res = client.post(
        "/payments/record",
        data={
            "csrf_token": csrf_inv,
            "invoice_id": str(inv2_id),
            "amount": "900.00",
            "payment_date": "2026-11-12",
            "method": "Cash",
        },
        follow_redirects=True,
    )
    assert b"exceeds remaining balance" in over_res.data

    # Duplicate invoice creates a draft & draft deletion works
    dup_res = client.post(
        f"/invoices/{inv2_id}/duplicate",
        data={"csrf_token": csrf_inv},
        follow_redirects=True,
    )
    assert dup_res.status_code == 200
    with app.app_context():
        draft_inv = Invoice.query.filter_by(status="draft").first()
        assert draft_inv is not None
        draft_id = draft_inv.id

    del_res = client.post(
        f"/invoices/{draft_id}/delete",
        data={"csrf_token": csrf_inv},
        follow_redirects=True,
    )
    assert del_res.status_code == 200
    with app.app_context():
        assert db.session.get(Invoice, draft_id) is None
