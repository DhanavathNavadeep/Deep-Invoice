"""Explicit Sample Demo Data Seeder for DEEP INVOICE (Phase 2).

Run manually during local development/evaluation:
    python seed_demo.py
"""

from datetime import date, timedelta
from decimal import Decimal

from app import create_app
from app.extensions import db
from app.models import (
    Business, Customer, Expense, Invoice, InvoiceItem, Payment,
    Product, Quotation, QuotationItem, ScanHistory, StockMovement, User
)
from app.utils.audit import log_audit
from app.utils.invoice_calc import compute_invoice_totals
from app.utils.notifications import create_notification, sync_due_and_overdue_notifications


def seed():
    app = create_app()
    with app.app_context():
        demo_email = "demo@deepgroups.local"
        admin_email = "admin@deepgroups.local"

        admin = User.query.filter_by(email=admin_email).first()
        if not admin:
            admin = User(
                full_name="DEEP GROUPS Platform Admin",
                email=admin_email,
                role="admin",
                plan="BUSINESS",
                is_active_account=True,
            )
            admin.set_password("Admin@Deep2026!")
            db.session.add(admin)
            db.session.flush()
            admin_biz = Business(
                owner_id=admin.id,
                name="DEEP GROUPS Operations",
                state="Karnataka",
                email=admin_email,
                currency="INR",
            )
            db.session.add(admin_biz)
            db.session.flush()
            admin.active_business_id = admin_biz.id

        user = User.query.filter_by(email=demo_email).first()
        if user:
            biz = user.get_active_business()
        else:
            user = User(
                full_name="Aarav Mehta (Sample)",
                email=demo_email,
                role="user",
                plan="PRO",
                is_active_account=True,
            )
            user.set_password("Demo@Deep2026!")
            db.session.add(user)
            db.session.flush()

            biz = Business(
                owner_id=user.id,
                name="DeepWave Creative Studio (Sample)",
                address="42 MG Road, Indiranagar, Bengaluru 560038",
                state="Karnataka",
                email="billing@deepwave.example",
                phone="+91 98765 43210",
                website="https://deepgroups.example",
                gstin="29ABCDE1234F1Z5",
                bank_instructions="HDFC Bank | A/C: 50200011223344 | IFSC: HDFC0000123 | UPI: deepwave@hdfcbank",
                currency="INR",
                invoice_prefix_format="INV-{YYYY}-{SEQ}",
                next_invoice_seq=5,
                default_tax_rate=Decimal("18.00"),
                default_gst_enabled=True,
                default_payment_terms="Net 14",
                default_notes="Thank you for partnering with DeepWave Creative Studio.",
                default_terms="Please quote the invoice number on bank transfers.",
                default_template="modern",
            )
            db.session.add(biz)
            db.session.flush()
            user.active_business_id = biz.id

        if Customer.query.filter_by(business_id=biz.id).count() == 0:
            c1 = Customer(
                business_id=biz.id, name="Rohan Kapoor", business_name="Kaveri Retail Pvt Ltd",
                phone="+91 98111 22334", email="accounts@kaveriretail.example",
                billing_address="18 Residency Road, Bengaluru 560025", state="Karnataka", gstin="29AABCK9911M1Z2",
            )
            c2 = Customer(
                business_id=biz.id, name="Priya Nair", business_name="Malabar Tech Labs",
                phone="+91 98222 33445", email="finance@malabartech.example",
                billing_address="7 Marine Drive, Kochi 682031", state="Kerala", gstin="32AABCM5544K1Z8",
            )
            c3 = Customer(
                business_id=biz.id, name="Daniel Reed", business_name="NorthStar Consulting",
                phone="+1 415 555 0199", email="ap@northstar.example",
                billing_address="450 Mission St, San Francisco, CA",
            )
            db.session.add_all([c1, c2, c3])
            db.session.flush()

            p1 = Product(
                business_id=biz.id, item_type="service", name="Web Application UI/UX Design", description="Complete responsive SaaS interface design",
                product_code="SRV-UI-01", qr_identifier="SRV-QR-UI-01", hsn_sac="998314", unit_price=Decimal("25000.00"), tax_rate=Decimal("18.00"), category="Design", unit_of_measurement="project",
            )
            p2 = Product(
                business_id=biz.id, item_type="service", name="Full-Stack Flask Development", description="Backend API, database & PDF automation",
                product_code="SRV-DEV-02", qr_identifier="SRV-QR-DEV-02", hsn_sac="998313", unit_price=Decimal("40000.00"), tax_rate=Decimal("18.00"), category="Engineering", unit_of_measurement="project",
            )
            p3 = Product(
                business_id=biz.id, item_type="product", name="POS Thermal Printer Kit", description="Hardware billing unit",
                product_code="HW-POS-03", barcode_number="8901234567890", barcode_format="EAN-13", qr_identifier="PRD-QR-POS-03", hsn_sac="844332", unit_price=Decimal("8500.00"), purchase_price=Decimal("5800.00"),
                tax_rate=Decimal("18.00"), category="Hardware", unit_of_measurement="pcs", track_inventory=True, stock_quantity=Decimal("14.000"), low_stock_threshold=Decimal("5.000"),
            )
            db.session.add_all([p1, p2, p3])
            db.session.flush()
            db.session.add(StockMovement(business_id=biz.id, product_id=p3.id, movement_type="stock_in", quantity_change=Decimal("14.000"), balance_after=Decimal("14.000"), reference="Opening Stock", notes="Initial warehouse stock"))
            db.session.add(ScanHistory(business_id=biz.id, user_id=user.id, product_id=p3.id, scanned_code="8901234567890", detected_format="EAN-13", scan_mode="invoice_scan", item_name=p3.name, scan_result="found", notes="Seeded sample barcode lookup"))

            today = date.today()
            sample_specs = [
                ("INV-2026-0001", c1, today - timedelta(days=40), today - timedelta(days=26), "paid", "gst", True, True, [p1, p3], Decimal("1.00")),
                ("INV-2026-0002", c2, today - timedelta(days=18), today - timedelta(days=4), "partially_paid", "modern", True, True, [p2], Decimal("0.40")),
                ("INV-2026-0003", c1, today - timedelta(days=5), today + timedelta(days=2), "sent", "corporate", True, True, [p3], Decimal("0.00")),
                ("INV-2026-0004", c3, today, today + timedelta(days=14), "draft", "minimal", False, False, [p1], Decimal("0.00")),
            ]

            for inv_num, cust, inv_dt, due_dt, status, tpl, gst_on, verified, prod_list, paid_ratio in sample_specs:
                raw_items = [
                    {"product_id": p.id, "product_code": p.product_code, "hsn_sac": p.hsn_sac, "description": f"{p.name} - {p.description}", "quantity": "1", "unit_price": str(p.unit_price), "discount_percent": "0", "tax_rate": str(p.tax_rate if gst_on else "0")}
                    for p in prod_list
                ]
                calc = compute_invoice_totals(raw_items=raw_items, is_gst_enabled=gst_on, seller_state=biz.state, place_of_supply=cust.state or biz.state, seller_gstin=biz.gstin, buyer_gstin=cust.gstin or "")
                paid_amt = (calc["grand_total"] * paid_ratio).quantize(Decimal("0.01"))
                inv = Invoice(
                    business_id=biz.id, customer_id=cust.id, invoice_number=inv_num, invoice_date=inv_dt, due_date=due_dt,
                    status=status, template_name=tpl, currency="INR", seller_name=biz.name, seller_address=biz.address,
                    seller_state=biz.state, seller_email=biz.email, seller_phone=biz.phone, seller_gstin=biz.gstin,
                    seller_bank_instructions=biz.bank_instructions, customer_name=cust.name, customer_business_name=cust.business_name,
                    customer_address=cust.billing_address, customer_phone=cust.phone, customer_email=cust.email, customer_state=cust.state,
                    customer_gstin=cust.gstin, is_gst_enabled=gst_on, is_tax_verified=verified, place_of_supply=cust.state or biz.state,
                    gst_supply_type=calc["supply_type"], subtotal=calc["subtotal"], discount_total=calc["discount_total"],
                    invoice_discount_amount=calc["invoice_discount_amount"], taxable_value=calc["taxable_value"],
                    cgst_total=calc["cgst_total"], sgst_total=calc["sgst_total"], igst_total=calc["igst_total"],
                    tax_total=calc["tax_total"], grand_total=calc["grand_total"], amount_paid=paid_amt,
                    balance_due=calc["grand_total"] - paid_amt, notes=biz.default_notes, payment_instructions=biz.bank_instructions,
                    terms_conditions=biz.default_terms,
                )
                db.session.add(inv)
                db.session.flush()
                for row in calc["items"]:
                    db.session.add(InvoiceItem(invoice_id=inv.id, **row))
                if paid_amt > 0:
                    db.session.add(Payment(business_id=biz.id, invoice_id=inv.id, payment_date=inv_dt + timedelta(days=2), amount=paid_amt, method="Bank Transfer", reference=f"UTR-{inv.id}88421"))

        # Phase 2 sample Quotation & Expenses
        if Quotation.query.filter_by(business_id=biz.id).count() == 0:
            c1 = Customer.query.filter_by(business_id=biz.id).first()
            p2 = Product.query.filter_by(business_id=biz.id).first()
            if c1 and p2:
                calc_q = compute_invoice_totals(
                    raw_items=[{"product_id": p2.id, "product_code": p2.product_code, "hsn_sac": p2.hsn_sac, "description": p2.name, "quantity": "1", "unit_price": str(p2.unit_price), "discount_percent": "0", "tax_rate": "18"}],
                    is_gst_enabled=True, seller_state=biz.state, place_of_supply=c1.state or biz.state,
                )
                qt = Quotation(
                    business_id=biz.id, customer_id=c1.id, quotation_number="QT-2026-0001",
                    quotation_date=date.today(), expiry_date=date.today() + timedelta(days=14),
                    status="sent", currency="INR", seller_name=biz.name, seller_address=biz.address,
                    seller_state=biz.state, seller_gstin=biz.gstin, customer_name=c1.name,
                    customer_business_name=c1.business_name, customer_email=c1.email, customer_phone=c1.phone,
                    customer_state=c1.state, is_gst_enabled=True, place_of_supply=c1.state,
                    gst_supply_type=calc_q["supply_type"], subtotal=calc_q["subtotal"], discount_total=calc_q["discount_total"],
                    taxable_value=calc_q["taxable_value"], cgst_total=calc_q["cgst_total"], sgst_total=calc_q["sgst_total"],
                    igst_total=calc_q["igst_total"], tax_total=calc_q["tax_total"], grand_total=calc_q["grand_total"],
                )
                db.session.add(qt)
                db.session.flush()
                for row in calc_q["items"]:
                    db.session.add(QuotationItem(quotation_id=qt.id, **row))
                biz.next_quotation_seq = 2

        if Expense.query.filter_by(business_id=biz.id).count() == 0:
            today = date.today()
            db.session.add_all([
                Expense(business_id=biz.id, title="Cloud Server Hosting", category="Software & SaaS", amount=Decimal("4200.00"), expense_date=today - timedelta(days=10), payment_method="Card (Corporate)", description="Monthly cloud infrastructure"),
                Expense(business_id=biz.id, title="Bengaluru Office Rent", category="Rent & Utilities", amount=Decimal("18000.00"), expense_date=today - timedelta(days=5), payment_method="Bank Transfer", description="Studio workspace rent"),
            ])
            log_audit(entity_type="system", action="demo_seeded", summary="Loaded Phase 2 sample demo data", business_id=biz.id, user_id=user.id)

        db.session.commit()
        sync_due_and_overdue_notifications(user.id, biz.id)

        print("Sample demo data seeded successfully!")
        print(f"  Demo User : {demo_email} / Demo@Deep2026!")
        print(f"  Admin User: {admin_email} / Admin@Deep2026!")


if __name__ == "__main__":
    seed()
