import io
from xml.sax.saxutils import escape

import qrcode
import qrcode.image.svg
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.utils.formatting import format_currency


def make_qr_png_bytes(payload: str, box_size: int = 8, border: int = 2) -> bytes:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#062B59", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_qr_svg_bytes(payload: str, box_size: int = 10, border: int = 2) -> bytes:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
        image_factory=qrcode.image.svg.SvgPathImage,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image()
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


def build_item_qr_payload(product) -> str:
    return f"DEEPINVOICE:ITEM:{product.qr_identifier or product.product_code or product.id}"


def build_catalogue_qr_payload(business) -> str:
    return f"DEEPINVOICE:CATALOGUE:{business.id}:{(business.name or '').strip()[:40]}"


def build_business_qr_payload(business) -> str:
    """Standard vCard containing only the business owner's public business contact details."""
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"FN:{business.name or ''}",
        f"ORG:{business.name or ''}",
    ]
    if business.phone:
        lines.append(f"TEL:{business.phone}")
    if business.email:
        lines.append(f"EMAIL:{business.email}")
    if business.website:
        lines.append(f"URL:{business.website}")
    if business.address:
        lines.append(f"ADR:;;{business.address.replace(chr(10), ', ')};;;;")
    if business.gstin:
        lines.append(f"NOTE:GSTIN {business.gstin}")
    lines.append("END:VCARD")
    return "\n".join(lines)


def build_invoice_payment_qr_payload(invoice) -> str:
    """Safe payment reference QR payload without exposing unnecessary private customer PII."""
    return (
        f"DEEPINVOICE:PAY|INV:{invoice.invoice_number}"
        f"|AMT:{invoice.balance_due}|CUR:{invoice.currency}"
        f"|PAYEE:{invoice.seller_name}"
    )


def generate_product_labels_pdf(business, products: list) -> bytes:
    """Generate a printable A4 sheet of product/service QR code labels."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=f"{business.name} QR Labels",
    )
    usable_w = A4[0] - 20 * mm
    col_w = usable_w / 3.0
    styles = getSampleStyleSheet()
    s_biz = ParagraphStyle("LblBiz", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=7.2, alignment=TA_CENTER, textColor=colors.HexColor("#087FE5"))
    s_name = ParagraphStyle("LblName", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=10.5, alignment=TA_CENTER, textColor=colors.HexColor("#062B59"))
    s_meta = ParagraphStyle("LblMeta", parent=styles["Normal"], fontName="Helvetica", fontSize=7.2, leading=9.5, alignment=TA_CENTER, textColor=colors.HexColor("#475569"))
    s_price = ParagraphStyle("LblPrice", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9.2, alignment=TA_CENTER, textColor=colors.HexColor("#062B59"))

    cells = []
    for p in products:
        qr_bytes = make_qr_png_bytes(build_item_qr_payload(p), box_size=6, border=1)
        qr_img = RLImage(io.BytesIO(qr_bytes), width=26 * mm, height=26 * mm)
        code_bits = []
        if p.product_code:
            code_bits.append(f"Code: {escape(p.product_code)}")
        if p.barcode_number:
            code_bits.append(f"Bar: {escape(p.barcode_number)}")
        if p.qr_identifier:
            code_bits.append(f"QR: {escape(p.qr_identifier)}")
        price_str = format_currency(p.unit_price, business.currency or "INR", for_pdf=True)
        unit_str = p.unit_of_measurement or "pcs"

        inner = [
            Paragraph(escape((business.name or "DEEP INVOICE")[:32]), s_biz),
            Spacer(1, 1 * mm),
            qr_img,
            Spacer(1, 1 * mm),
            Paragraph(escape((p.name or "")[:44]), s_name),
            Paragraph(f"{escape(price_str)} / {escape(unit_str)}", s_price),
            Paragraph("<br/>".join(code_bits[:2]), s_meta),
        ]
        cells.append(inner)

    rows = []
    for i in range(0, len(cells), 3):
        chunk = cells[i : i + 3]
        while len(chunk) < 3:
            chunk.append("")
        rows.append(chunk)

    if not rows:
        rows = [[Paragraph("No products or services selected for labels.", s_meta), "", ""]]

    tbl = Table(rows, colWidths=[col_w, col_w, col_w])
    tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]))
    doc.build([tbl])
    out = buffer.getvalue()
    buffer.close()
    return out
