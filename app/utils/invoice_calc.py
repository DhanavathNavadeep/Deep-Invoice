from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from app.utils.gst import determine_gst_supply_type
from app.utils.validators import clean_str, parse_decimal


Q2 = Decimal("0.01")
Q3 = Decimal("0.001")


def round2(val: Decimal) -> Decimal:
    return Decimal(val).quantize(Q2, rounding=ROUND_HALF_UP)


def generate_invoice_number(business) -> str:
    fmt = (business.invoice_prefix_format or "INV-{YYYY}-{SEQ}").strip()
    today = date.today()
    seq = int(business.next_invoice_seq or 1)
    result = fmt.replace("{YYYY}", f"{today.year:04d}")
    result = result.replace("{YY}", f"{today.year % 100:02d}")
    result = result.replace("{MM}", f"{today.month:02d}")
    result = result.replace("{SEQ}", f"{seq:04d}")
    if "{SEQ}" not in fmt and result == fmt:
        result = f"{fmt}-{seq:04d}"
    return result


def generate_quotation_number(business) -> str:
    fmt = (getattr(business, "quotation_prefix_format", None) or "QT-{YYYY}-{SEQ}").strip()
    today = date.today()
    seq = int(getattr(business, "next_quotation_seq", 1) or 1)
    result = fmt.replace("{YYYY}", f"{today.year:04d}")
    result = result.replace("{YY}", f"{today.year % 100:02d}")
    result = result.replace("{MM}", f"{today.month:02d}")
    result = result.replace("{SEQ}", f"{seq:04d}")
    if "{SEQ}" not in fmt and result == fmt:
        result = f"{fmt}-{seq:04d}"
    return result


def default_due_date(invoice_date: date, payment_terms: str) -> date:
    terms = (payment_terms or "Net 14").lower()
    if "receipt" in terms or "immediate" in terms:
        return invoice_date
    for days in (7, 14, 15, 30, 45, 60, 90):
        if str(days) in terms:
            return invoice_date + timedelta(days=days)
    return invoice_date + timedelta(days=14)


def compute_invoice_totals(
    raw_items: list[dict],
    is_gst_enabled: bool,
    seller_state: str,
    place_of_supply: str,
    seller_gstin: str = "",
    buyer_gstin: str = "",
    invoice_discount_amount: Decimal = Decimal("0.00"),
    amount_paid: Decimal = Decimal("0.00"),
) -> dict:
    supply_type = determine_gst_supply_type(
        is_gst_enabled=is_gst_enabled,
        seller_state=seller_state,
        place_of_supply=place_of_supply,
        seller_gstin=seller_gstin,
        buyer_gstin=buyer_gstin,
    )

    computed_items = []
    subtotal = Decimal("0.00")
    line_discount_total = Decimal("0.00")
    raw_taxable_total = Decimal("0.00")

    for idx, row in enumerate(raw_items):
        desc = clean_str(row.get("description"), 500)
        if not desc:
            continue
        qty = parse_decimal(row.get("quantity"), "1", min_val="0.001").quantize(Q3, rounding=ROUND_HALF_UP)
        unit_price = round2(parse_decimal(row.get("unit_price"), "0.00", min_val="0"))
        disc_pct = round2(parse_decimal(row.get("discount_percent"), "0.00", min_val="0", max_val="100"))
        tax_rate = round2(parse_decimal(row.get("tax_rate"), "0.00", min_val="0", max_val="100"))

        line_gross = round2(qty * unit_price)
        disc_amt = round2(line_gross * disc_pct / Decimal("100"))
        taxable = round2(max(Decimal("0.00"), line_gross - disc_amt))

        subtotal += line_gross
        line_discount_total += disc_amt
        raw_taxable_total += taxable

        computed_items.append(
            {
                "sort_order": idx,
                "product_id": row.get("product_id") or None,
                "product_code": clean_str(row.get("product_code"), 60),
                "hsn_sac": clean_str(row.get("hsn_sac"), 20),
                "description": desc,
                "quantity": qty,
                "unit_price": unit_price,
                "discount_percent": disc_pct,
                "tax_rate": tax_rate,
                "discount_amount": disc_amt,
                "taxable_amount": taxable,
            }
        )

    inv_disc = round2(max(Decimal("0.00"), min(invoice_discount_amount, raw_taxable_total)))

    # Prorate invoice-level discount across items proportionally so taxable & GST stay exact
    cgst_total = Decimal("0.00")
    sgst_total = Decimal("0.00")
    igst_total = Decimal("0.00")
    tax_total = Decimal("0.00")
    taxable_value = Decimal("0.00")

    remaining_inv_disc = inv_disc
    for i, item in enumerate(computed_items):
        base_taxable = item["taxable_amount"]
        if inv_disc > 0 and raw_taxable_total > 0:
            if i == len(computed_items) - 1:
                share = remaining_inv_disc
            else:
                share = round2(inv_disc * base_taxable / raw_taxable_total)
                remaining_inv_disc -= share
            net_taxable = round2(max(Decimal("0.00"), base_taxable - share))
        else:
            net_taxable = base_taxable

        tax_rate = item["tax_rate"]
        if supply_type == "intra_state":
            cgst_rate = round2(tax_rate / Decimal("2"))
            sgst_rate = round2(tax_rate - cgst_rate)
            igst_rate = Decimal("0.00")
            cgst_amt = round2(net_taxable * cgst_rate / Decimal("100"))
            sgst_amt = round2(net_taxable * sgst_rate / Decimal("100"))
            igst_amt = Decimal("0.00")
            item_tax = cgst_amt + sgst_amt
        elif supply_type == "inter_state":
            cgst_rate = Decimal("0.00")
            sgst_rate = Decimal("0.00")
            igst_rate = tax_rate
            cgst_amt = Decimal("0.00")
            sgst_amt = Decimal("0.00")
            igst_amt = round2(net_taxable * igst_rate / Decimal("100"))
            item_tax = igst_amt
        else:
            cgst_rate = Decimal("0.00")
            sgst_rate = Decimal("0.00")
            igst_rate = Decimal("0.00")
            cgst_amt = Decimal("0.00")
            sgst_amt = Decimal("0.00")
            igst_amt = Decimal("0.00")
            item_tax = round2(net_taxable * tax_rate / Decimal("100"))

        item["taxable_amount"] = net_taxable
        item["cgst_rate"] = cgst_rate
        item["sgst_rate"] = sgst_rate
        item["igst_rate"] = igst_rate
        item["cgst_amount"] = cgst_amt
        item["sgst_amount"] = sgst_amt
        item["igst_amount"] = igst_amt
        item["tax_amount"] = item_tax
        item["line_total"] = round2(net_taxable + item_tax)

        taxable_value += net_taxable
        cgst_total += cgst_amt
        sgst_total += sgst_amt
        igst_total += igst_amt
        tax_total += item_tax

    discount_total = round2(line_discount_total + inv_disc)
    grand_total = round2(taxable_value + tax_total)
    paid = round2(max(Decimal("0.00"), amount_paid))
    balance_due = round2(max(Decimal("0.00"), grand_total - paid))

    return {
        "supply_type": supply_type,
        "items": computed_items,
        "subtotal": round2(subtotal),
        "discount_total": discount_total,
        "invoice_discount_amount": inv_disc,
        "taxable_value": round2(taxable_value),
        "cgst_total": round2(cgst_total),
        "sgst_total": round2(sgst_total),
        "igst_total": round2(igst_total),
        "tax_total": round2(tax_total),
        "grand_total": grand_total,
        "amount_paid": paid,
        "balance_due": balance_due,
    }
