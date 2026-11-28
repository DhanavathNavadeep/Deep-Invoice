import calendar
from datetime import date, timedelta
from decimal import Decimal

from app.extensions import db
from app.models import Invoice, InvoiceItem
from app.utils.audit import log_audit
from app.utils.formatting import format_currency
from app.utils.inventory import apply_invoice_stock_deduction
from app.utils.invoice_calc import generate_invoice_number
from app.utils.notifications import create_notification


def advance_recurrence_date(current_dt: date, interval: str) -> date:
    interval = (interval or "monthly").lower()
    if interval == "weekly":
        return current_dt + timedelta(days=7)
    months = 1
    if interval == "quarterly":
        months = 3
    elif interval == "yearly":
        months = 12
    total_months = current_dt.month - 1 + months
    year = current_dt.year + total_months // 12
    month = total_months % 12 + 1
    day = min(current_dt.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def generate_due_recurring_invoices(business, user_id: int, force_invoice_id: int | None = None) -> int:
    """Create new invoice instances from active recurring invoice schedules whose next_recurrence_date <= today."""
    today = date.today()
    query = Invoice.query.filter_by(
        business_id=business.id,
        is_recurring=True,
        recurrence_active=True,
    )
    if force_invoice_id:
        query = query.filter(Invoice.id == force_invoice_id)
    else:
        query = query.filter(Invoice.next_recurrence_date <= today)

    templates = query.all()
    created_count = 0
    for src in templates:
        run_date = today if force_invoice_id else (src.next_recurrence_date or today)
        term_days = max(1, (src.due_date - src.invoice_date).days) if (src.due_date and src.invoice_date) else 14

        new_num = generate_invoice_number(business)
        while Invoice.query.filter_by(business_id=business.id, invoice_number=new_num).first():
            business.next_invoice_seq = int(business.next_invoice_seq or 1) + 1
            new_num = generate_invoice_number(business)

        clone = Invoice(
            business_id=business.id,
            customer_id=src.customer_id,
            invoice_number=new_num,
            invoice_date=run_date,
            due_date=run_date + timedelta(days=term_days),
            status="sent",
            template_name=src.template_name,
            currency=src.currency,
            document_type="invoice",
            accent_color=src.accent_color,
            is_recurring=False,
            seller_name=business.name,
            seller_address=business.address,
            seller_state=business.state,
            seller_email=business.email,
            seller_phone=business.phone,
            seller_gstin=business.gstin,
            seller_bank_instructions=business.bank_instructions,
            customer_name=src.customer_name,
            customer_business_name=src.customer_business_name,
            customer_address=src.customer_address,
            customer_phone=src.customer_phone,
            customer_email=src.customer_email,
            customer_state=src.customer_state,
            customer_gstin=src.customer_gstin,
            is_gst_enabled=src.is_gst_enabled,
            is_tax_verified=src.is_tax_verified,
            place_of_supply=src.place_of_supply,
            gst_supply_type=src.gst_supply_type,
            subtotal=src.subtotal,
            discount_total=src.discount_total,
            invoice_discount_amount=src.invoice_discount_amount,
            taxable_value=src.taxable_value,
            cgst_total=src.cgst_total,
            sgst_total=src.sgst_total,
            igst_total=src.igst_total,
            tax_total=src.tax_total,
            grand_total=src.grand_total,
            amount_paid=Decimal("0.00"),
            balance_due=src.grand_total,
            notes=src.notes,
            payment_instructions=src.payment_instructions,
            terms_conditions=src.terms_conditions,
        )
        db.session.add(clone)
        db.session.flush()

        for it in src.items:
            db.session.add(
                InvoiceItem(
                    invoice_id=clone.id,
                    product_id=it.product_id,
                    sort_order=it.sort_order,
                    product_code=it.product_code,
                    hsn_sac=it.hsn_sac,
                    description=it.description,
                    quantity=it.quantity,
                    unit_price=it.unit_price,
                    discount_percent=it.discount_percent,
                    tax_rate=it.tax_rate,
                    cgst_rate=it.cgst_rate,
                    sgst_rate=it.sgst_rate,
                    igst_rate=it.igst_rate,
                    discount_amount=it.discount_amount,
                    taxable_amount=it.taxable_amount,
                    cgst_amount=it.cgst_amount,
                    sgst_amount=it.sgst_amount,
                    igst_amount=it.igst_amount,
                    tax_amount=it.tax_amount,
                    line_total=it.line_total,
                )
            )
        db.session.flush()
        apply_invoice_stock_deduction(clone, user_id=user_id)

        business.next_invoice_seq = int(business.next_invoice_seq or 1) + 1
        src.next_recurrence_date = advance_recurrence_date(run_date, src.recurrence_interval or "monthly")

        create_notification(
            user_id=user_id,
            business_id=business.id,
            invoice_id=clone.id,
            notif_type="invoice_created",
            title=f"Recurring Invoice Generated: {clone.invoice_number}",
            message=f"Generated {clone.invoice_number} from recurring template {src.invoice_number} ({format_currency(clone.grand_total, clone.currency)}).",
        )
        log_audit(
            entity_type="invoice",
            action="recurring_generated",
            summary=f"Generated recurring invoice {clone.invoice_number} from {src.invoice_number}",
            business_id=business.id,
            user_id=user_id,
            entity_id=clone.id,
        )
        created_count += 1

    if created_count:
        db.session.commit()
    return created_count
