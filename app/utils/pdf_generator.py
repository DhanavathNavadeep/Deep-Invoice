import io
import os
from decimal import Decimal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.utils.formatting import amount_in_words, format_currency, format_date
from app.utils.validators import sanitize_hex_color


TEMPLATE_THEMES = {
    "classic": {
        "label": "Classic",
        "primary": colors.HexColor("#062B59"),
        "accent": colors.HexColor("#087FE5"),
        "tint": colors.HexColor("#F4F7FB"),
        "border": colors.HexColor("#CBD5E1"),
        "font": "Times-Roman",
        "font_bold": "Times-Bold",
    },
    "modern": {
        "label": "Modern",
        "primary": colors.HexColor("#062B59"),
        "accent": colors.HexColor("#087FE5"),
        "tint": colors.HexColor("#F4F7FB"),
        "border": colors.HexColor("#DBEAFE"),
        "font": "Helvetica",
        "font_bold": "Helvetica-Bold",
    },
    "minimal": {
        "label": "Minimal",
        "primary": colors.HexColor("#062B59"),
        "accent": colors.HexColor("#374151"),
        "tint": colors.HexColor("#F9FAFB"),
        "border": colors.HexColor("#E5E7EB"),
        "font": "Helvetica",
        "font_bold": "Helvetica-Bold",
    },
    "corporate": {
        "label": "Corporate",
        "primary": colors.HexColor("#062B59"),
        "accent": colors.HexColor("#00A8FF"),
        "tint": colors.HexColor("#F4F7FB"),
        "border": colors.HexColor("#94A3B8"),
        "font": "Helvetica",
        "font_bold": "Helvetica-Bold",
    },
    "gst": {
        "label": "GST Invoice",
        "primary": colors.HexColor("#062B59"),
        "accent": colors.HexColor("#087FE5"),
        "tint": colors.HexColor("#F4F7FB"),
        "border": colors.HexColor("#64748B"),
        "font": "Helvetica",
        "font_bold": "Helvetica-Bold",
    },
}

OFFICIAL_LOGO_PATH = os.path.abspath(
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "assets", "logo", "deep-invoice-logo.png")
)


def _platform_footer_block(usable_width: float, s_muted: ParagraphStyle):
    """Render official DEEP INVOICE platform attribution separate from customer business logo."""
    right_para = _p(
        "<b>DEEP INVOICE</b> &bull; Create Invoices. Manage Payments. Grow Business.<br/>Powered by <b>DEEP TECHNOLOGIES</b> | A DEEP GROUPS Product",
        ParagraphStyle("PlatFootR", parent=s_muted, fontSize=7.4, leading=10, alignment=TA_RIGHT),
    )
    if os.path.isfile(OFFICIAL_LOGO_PATH):
        try:
            plat_img = RLImage(OFFICIAL_LOGO_PATH, width=32 * mm, height=14.5 * mm, kind="proportional")
            tbl = Table([[plat_img, right_para]], colWidths=[usable_width * 0.28, usable_width * 0.72])
            tbl.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#CBD5E1")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]))
            return tbl
        except Exception:
            pass
    return _p(
        "Generated with DEEP INVOICE | Create Invoices. Manage Payments. Grow Business. | Powered by DEEP TECHNOLOGIES",
        ParagraphStyle("FootBrandFallback", parent=s_muted, alignment=TA_CENTER, fontSize=7.5),
    )


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    safe = escape(str(text or "")).replace("\n", "<br/>")
    return Paragraph(safe, style)


def _status_label(invoice) -> str:
    eff = invoice.effective_status.replace("_", " ").upper()
    if invoice.is_draft_document and invoice.status != "cancelled":
        return f"{eff} (DRAFT / UNVERIFIED)" if invoice.status != "draft" else "DRAFT"
    return eff


def _resolve_logo(biz, upload_folder: str | None):
    if biz and biz.logo_filename and upload_folder:
        logo_path = os.path.join(upload_folder, biz.logo_filename)
        if os.path.isfile(logo_path):
            try:
                return RLImage(logo_path, width=28 * mm, height=14 * mm, kind="proportional")
            except Exception:
                return None
    return None


def generate_invoice_pdf_bytes(invoice, template_override: str | None = None, upload_folder: str | None = None) -> bytes:
    tpl_key = (template_override or invoice.template_name or "modern").lower()
    if tpl_key not in TEMPLATE_THEMES:
        tpl_key = "modern"
    base_theme = TEMPLATE_THEMES[tpl_key]
    custom_hex = sanitize_hex_color(getattr(invoice, "accent_color", None) or "", "")
    accent_color = colors.HexColor(custom_hex) if custom_hex else base_theme["accent"]
    theme = dict(base_theme)
    theme["accent"] = accent_color

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"{invoice.doc_type_label} {invoice.invoice_number}",
        author=invoice.seller_name or "DEEP INVOICE",
    )

    usable_width = A4[0] - 28 * mm
    base_styles = getSampleStyleSheet()
    f_reg = theme["font"]
    f_bold = theme["font_bold"]

    s_title = ParagraphStyle("InvTitle", parent=base_styles["Normal"], fontName=f_bold, fontSize=20, leading=24, textColor=theme["primary"])
    s_title_white = ParagraphStyle("InvTitleWhite", parent=s_title, textColor=colors.white)
    s_h2 = ParagraphStyle("InvH2", parent=base_styles["Normal"], fontName=f_bold, fontSize=10, leading=13, textColor=theme["primary"])
    s_body = ParagraphStyle("InvBody", parent=base_styles["Normal"], fontName=f_reg, fontSize=8.8, leading=12.5, textColor=colors.HexColor("#1E293B"))
    s_body_right = ParagraphStyle("InvBodyR", parent=s_body, alignment=TA_RIGHT)
    s_body_bold = ParagraphStyle("InvBodyB", parent=s_body, fontName=f_bold)
    s_body_bold_right = ParagraphStyle("InvBodyBR", parent=s_body_bold, alignment=TA_RIGHT)
    s_muted = ParagraphStyle("InvMuted", parent=base_styles["Normal"], fontName=f_reg, fontSize=8, leading=11, textColor=colors.HexColor("#64748B"))
    s_muted_white = ParagraphStyle("InvMutedW", parent=s_muted, textColor=colors.HexColor("#CBD5E1"))
    s_th = ParagraphStyle("InvTH", parent=base_styles["Normal"], fontName=f_bold, fontSize=8.2, leading=10.5, textColor=colors.white if tpl_key in ("modern", "corporate", "gst") else theme["primary"])
    s_th_right = ParagraphStyle("InvTHR", parent=s_th, alignment=TA_RIGHT)
    s_draft = ParagraphStyle("InvDraft", parent=base_styles["Normal"], fontName=f_bold, fontSize=8.5, leading=11, textColor=colors.HexColor("#92400E"), alignment=TA_CENTER)

    story = []

    if invoice.is_draft_document:
        banner_text = (
            "DRAFT DOCUMENT — Please verify applicable tax rules, HSN/SAC codes, and document details before final issuance."
            if invoice.is_gst_enabled
            else "DRAFT DOCUMENT — Subject to business owner verification prior to final issuance."
        )
        banner_tbl = Table([[_p(banner_text, s_draft)]], colWidths=[usable_width])
        banner_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FEF3C7")),
            ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#F59E0B")),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(banner_tbl)
        story.append(Spacer(1, 4 * mm))

    biz = getattr(invoice, "business", None)
    logo_flowable = _resolve_logo(biz, upload_folder)

    seller_lines = [f"<b>{escape(invoice.seller_name or '')}</b>"]
    if invoice.seller_address:
        seller_lines.append(escape(invoice.seller_address).replace("\n", "<br/>"))
    if invoice.seller_state:
        seller_lines.append(f"State: {escape(invoice.seller_state)}")
    contact_bits = []
    if invoice.seller_phone:
        contact_bits.append(f"Ph: {escape(invoice.seller_phone)}")
    if invoice.seller_email:
        contact_bits.append(escape(invoice.seller_email))
    if contact_bits:
        seller_lines.append(" | ".join(contact_bits))
    if invoice.seller_gstin:
        seller_lines.append(f"<b>GSTIN:</b> {escape(invoice.seller_gstin)}")

    doc_type = getattr(invoice, "document_type", "invoice") or "invoice"
    if doc_type == "proforma":
        doc_heading = "PROFORMA INVOICE"
    elif doc_type == "credit_note":
        doc_heading = "CREDIT NOTE"
    elif doc_type == "debit_note":
        doc_heading = "DEBIT NOTE"
    elif tpl_key == "gst" or invoice.is_gst_enabled:
        doc_heading = "TAX INVOICE"
    else:
        doc_heading = "INVOICE"

    if tpl_key == "corporate":
        left_cell = []
        if logo_flowable:
            left_cell.append(logo_flowable)
            left_cell.append(Spacer(1, 2 * mm))
        s_seller_w = ParagraphStyle("SelW", parent=s_body, textColor=colors.white)
        left_cell.append(Paragraph("<br/>".join(seller_lines), s_seller_w))
        right_cell = [
            Paragraph(doc_heading, ParagraphStyle("CorpDoc", parent=s_title_white, alignment=TA_RIGHT)),
            Paragraph(f"#{escape(invoice.invoice_number)}", ParagraphStyle("CorpNum", parent=s_muted_white, alignment=TA_RIGHT, fontSize=10)),
            Paragraph(f"Status: {escape(_status_label(invoice))}", ParagraphStyle("CorpSt", parent=s_muted_white, alignment=TA_RIGHT)),
        ]
        hdr = Table([[left_cell, right_cell]], colWidths=[usable_width * 0.6, usable_width * 0.4])
        hdr.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), theme["primary"]),
            ("LINEBELOW", (0, 0), (-1, -1), 3, theme["accent"]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ]))
        story.append(hdr)
    else:
        left_cell = []
        if logo_flowable:
            left_cell.append(logo_flowable)
            left_cell.append(Spacer(1, 2 * mm))
        left_cell.append(Paragraph("<br/>".join(seller_lines), s_body))
        right_cell = [
            Paragraph(doc_heading, ParagraphStyle("DocH", parent=s_title, alignment=TA_RIGHT, textColor=theme["accent"] if tpl_key != "minimal" else theme["primary"])),
            Spacer(1, 1.5 * mm),
            Paragraph(f"<b>Number #:</b> {escape(invoice.invoice_number)}", s_body_right),
            Paragraph(f"<b>Date:</b> {escape(format_date(invoice.invoice_date, biz.date_format if biz else None))}", s_body_right),
            Paragraph(f"<b>Due Date:</b> {escape(format_date(invoice.due_date, biz.date_format if biz else None))}", s_body_right),
            Paragraph(f"<b>Status:</b> {escape(_status_label(invoice))}", s_body_right),
        ]
        hdr = Table([[left_cell, right_cell]], colWidths=[usable_width * 0.58, usable_width * 0.42])
        hdr_styles = [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ]
        if tpl_key == "classic":
            hdr_styles.append(("LINEBELOW", (0, 0), (-1, -1), 1.5, theme["primary"]))
        elif tpl_key == "modern":
            hdr_styles.append(("LINEBELOW", (0, 0), (-1, -1), 2.5, theme["accent"]))
        elif tpl_key == "gst":
            hdr_styles.append(("BOX", (0, 0), (-1, -1), 0.75, theme["border"]))
            hdr_styles.append(("LEFTPADDING", (0, 0), (-1, -1), 8))
            hdr_styles.append(("RIGHTPADDING", (0, 0), (-1, -1), 8))
            hdr_styles.append(("TOPPADDING", (0, 0), (-1, -1), 8))
        else:
            hdr_styles.append(("LINEBELOW", (0, 0), (-1, -1), 0.5, theme["border"]))
        hdr.setStyle(TableStyle(hdr_styles))
        story.append(hdr)

    story.append(Spacer(1, 5 * mm))

    bill_lines = [f"<b>{escape(invoice.customer_name or '')}</b>"]
    if invoice.customer_business_name:
        bill_lines.append(escape(invoice.customer_business_name))
    if invoice.customer_address:
        bill_lines.append(escape(invoice.customer_address).replace("\n", "<br/>"))
    if invoice.customer_state:
        bill_lines.append(f"State: {escape(invoice.customer_state)}")
    cust_c = []
    if invoice.customer_phone:
        cust_c.append(f"Ph: {escape(invoice.customer_phone)}")
    if invoice.customer_email:
        cust_c.append(escape(invoice.customer_email))
    if cust_c:
        bill_lines.append(" | ".join(cust_c))
    if invoice.customer_gstin:
        bill_lines.append(f"<b>Buyer GSTIN:</b> {escape(invoice.customer_gstin)}")

    meta_lines = [
        f"<b>Document Type:</b> {escape(doc_heading.title())}",
        f"<b>Currency:</b> {escape(invoice.currency)}",
        f"<b>Date:</b> {escape(format_date(invoice.invoice_date, biz.date_format if biz else None))}",
        f"<b>Due Date:</b> {escape(format_date(invoice.due_date, biz.date_format if biz else None))}",
    ]
    if invoice.is_gst_enabled:
        supply_lbl = "Intra-State (CGST + SGST)" if invoice.gst_supply_type == "intra_state" else "Inter-State (IGST)"
        meta_lines.append(f"<b>Place of Supply:</b> {escape(invoice.place_of_supply or invoice.customer_state or invoice.seller_state or 'N/A')}")
        meta_lines.append(f"<b>Supply Type:</b> {supply_lbl}")

    info_tbl = Table(
        [
            [_p("BILL TO", s_h2), _p("DOCUMENT DETAILS", s_h2)],
            [Paragraph("<br/>".join(bill_lines), s_body), Paragraph("<br/>".join(meta_lines), s_body)],
        ],
        colWidths=[usable_width * 0.56, usable_width * 0.44],
    )
    info_styles = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
    if tpl_key in ("modern", "corporate", "gst"):
        info_styles.extend([
            ("BACKGROUND", (0, 0), (-1, 0), theme["tint"]),
            ("BOX", (0, 0), (-1, -1), 0.6, theme["border"]),
            ("INNERGRID", (0, 0), (-1, -1), 0.4, theme["border"]),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ])
    else:
        info_styles.extend([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("LINEBELOW", (0, 0), (-1, 0), 0.5, theme["border"])])
    info_tbl.setStyle(TableStyle(info_styles))
    story.append(info_tbl)
    story.append(Spacer(1, 5 * mm))

    cur = invoice.currency or "INR"
    show_gst_cols = bool(invoice.is_gst_enabled or tpl_key == "gst")

    if show_gst_cols:
        headers = [_p("#", s_th), _p("Description", s_th), _p("HSN/SAC", s_th), _p("Qty", s_th_right), _p("Rate", s_th_right), _p("Taxable", s_th_right), _p("GST", s_th_right), _p("Total", s_th_right)]
        col_widths = [usable_width * 0.05, usable_width * 0.30, usable_width * 0.10, usable_width * 0.08, usable_width * 0.12, usable_width * 0.12, usable_width * 0.11, usable_width * 0.12]
    else:
        headers = [_p("#", s_th), _p("Description", s_th), _p("Qty", s_th_right), _p("Unit Price", s_th_right), _p("Disc %", s_th_right), _p("Tax %", s_th_right), _p("Amount", s_th_right)]
        col_widths = [usable_width * 0.05, usable_width * 0.37, usable_width * 0.09, usable_width * 0.14, usable_width * 0.09, usable_width * 0.10, usable_width * 0.16]

    rows = [headers]
    for idx, item in enumerate(invoice.items, start=1):
        desc_text = item.description
        if item.product_code:
            desc_text = f"{desc_text} ({item.product_code})"
        qty_str = f"{Decimal(item.quantity).normalize()}"
        if show_gst_cols:
            if invoice.gst_supply_type == "intra_state":
                gst_cell = f"{format_currency(item.tax_amount, cur, for_pdf=True)}\n({item.cgst_rate}%+{item.sgst_rate}%)"
            elif invoice.gst_supply_type == "inter_state":
                gst_cell = f"{format_currency(item.tax_amount, cur, for_pdf=True)}\n(IGST {item.igst_rate}%)"
            else:
                gst_cell = f"{format_currency(item.tax_amount, cur, for_pdf=True)}\n({item.tax_rate}%)"
            rows.append([
                _p(str(idx), s_body), _p(desc_text, s_body), _p(item.hsn_sac or "—", s_body),
                _p(qty_str, s_body_right), _p(format_currency(item.unit_price, cur, for_pdf=True), s_body_right),
                _p(format_currency(item.taxable_amount, cur, for_pdf=True), s_body_right),
                _p(gst_cell, s_body_right), _p(format_currency(item.line_total, cur, for_pdf=True), s_body_bold_right),
            ])
        else:
            rows.append([
                _p(str(idx), s_body), _p(desc_text, s_body), _p(qty_str, s_body_right),
                _p(format_currency(item.unit_price, cur, for_pdf=True), s_body_right),
                _p(f"{item.discount_percent}%", s_body_right), _p(f"{item.tax_rate}%", s_body_right),
                _p(format_currency(item.line_total, cur, for_pdf=True), s_body_bold_right),
            ])

    item_tbl = Table(rows, colWidths=col_widths, repeatRows=1)
    header_bg = theme["accent"] if tpl_key == "modern" else theme["primary"]
    item_styles = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if tpl_key in ("modern", "corporate", "gst"):
        item_styles.extend([
            ("BACKGROUND", (0, 0), (-1, 0), header_bg),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, theme["tint"]]),
            ("BOX", (0, 0), (-1, -1), 0.6, theme["border"]),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, theme["border"]),
        ])
    elif tpl_key == "classic":
        item_styles.extend([
            ("BACKGROUND", (0, 0), (-1, 0), theme["tint"]),
            ("BOX", (0, 0), (-1, -1), 0.75, theme["primary"]),
            ("INNERGRID", (0, 0), (-1, -1), 0.4, theme["border"]),
        ])
    else:
        item_styles.extend([
            ("LINEABOVE", (0, 0), (-1, 0), 0.8, theme["primary"]),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, theme["primary"]),
            ("LINEBELOW", (0, 1), (-1, -1), 0.35, theme["border"]),
        ])
    item_tbl.setStyle(TableStyle(item_styles))
    story.append(item_tbl)
    story.append(Spacer(1, 5 * mm))

    totals_rows = [[_p("Subtotal", s_body), _p(format_currency(invoice.subtotal, cur, for_pdf=True), s_body_right)]]
    if Decimal(invoice.discount_total or 0) > 0:
        totals_rows.append([_p("Discount", s_body), _p(f"-{format_currency(invoice.discount_total, cur, for_pdf=True)}", s_body_right)])
    if invoice.is_gst_enabled:
        totals_rows.append([_p("Taxable Value", s_body), _p(format_currency(invoice.taxable_value, cur, for_pdf=True), s_body_right)])
        if invoice.gst_supply_type == "intra_state":
            totals_rows.append([_p("CGST", s_body), _p(format_currency(invoice.cgst_total, cur, for_pdf=True), s_body_right)])
            totals_rows.append([_p("SGST", s_body), _p(format_currency(invoice.sgst_total, cur, for_pdf=True), s_body_right)])
        elif invoice.gst_supply_type == "inter_state":
            totals_rows.append([_p("IGST", s_body), _p(format_currency(invoice.igst_total, cur, for_pdf=True), s_body_right)])
        totals_rows.append([_p("Total GST", s_body_bold), _p(format_currency(invoice.tax_total, cur, for_pdf=True), s_body_bold_right)])
    else:
        totals_rows.append([_p("Tax", s_body), _p(format_currency(invoice.tax_total, cur, for_pdf=True), s_body_right)])

    totals_rows.append([
        _p("Grand Total", ParagraphStyle("GTL", parent=s_h2, fontSize=10.5)),
        _p(format_currency(invoice.grand_total, cur, for_pdf=True), ParagraphStyle("GTR", parent=s_h2, fontSize=10.5, alignment=TA_RIGHT)),
    ])
    if Decimal(invoice.amount_paid or 0) > 0:
        totals_rows.append([_p("Amount Paid", s_body), _p(format_currency(invoice.amount_paid, cur, for_pdf=True), s_body_right)])
        totals_rows.append([_p("Balance Due", s_body_bold), _p(format_currency(invoice.balance_due, cur, for_pdf=True), s_body_bold_right)])

    gt_row_idx = -1 if Decimal(invoice.amount_paid or 0) == 0 else -3
    totals_tbl = Table(totals_rows, colWidths=[usable_width * 0.24, usable_width * 0.18])
    totals_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LINEABOVE", (0, gt_row_idx), (-1, gt_row_idx), 0.9, theme["accent"]),
        ("BACKGROUND", (0, gt_row_idx), (-1, gt_row_idx), theme["tint"]),
    ]))

    words_block = [_p("<b>Amount in Words:</b>", s_body), _p(amount_in_words(invoice.grand_total, cur), s_body)]
    if invoice.payment_instructions:
        words_block.append(Spacer(1, 3 * mm))
        words_block.append(_p("<b>Payment Instructions:</b>", s_body))
        words_block.append(_p(invoice.payment_instructions, s_muted))

    summary_tbl = Table([[words_block, totals_tbl]], colWidths=[usable_width * 0.56, usable_width * 0.44])
    summary_tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(summary_tbl)

    if invoice.notes or invoice.terms_conditions:
        story.append(Spacer(1, 5 * mm))
        footer_notes = []
        if invoice.notes:
            footer_notes.append([_p("<b>Notes:</b>", s_body), _p(invoice.notes, s_muted)])
        if invoice.terms_conditions:
            footer_notes.append([_p("<b>Terms & Conditions:</b>", s_body), _p(invoice.terms_conditions, s_muted)])
        nt_tbl = Table(footer_notes, colWidths=[usable_width * 0.22, usable_width * 0.78])
        nt_tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (0, 0), (-1, 0), 0.5, theme["border"]), ("TOPPADDING", (0, 0), (-1, -1), 4), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(nt_tbl)

    story.append(Spacer(1, 6 * mm))
    story.append(_platform_footer_block(usable_width, s_muted))

    doc.build(story)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


def generate_quotation_pdf_bytes(quotation, upload_folder: str | None = None) -> bytes:
    """Render an A4 PDF for a Quotation using ReportLab."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"Quotation {quotation.quotation_number}",
        author=quotation.seller_name or "DEEP INVOICE",
    )
    usable_width = A4[0] - 28 * mm
    styles = getSampleStyleSheet()
    accent = colors.HexColor(sanitize_hex_color(quotation.accent_color or "#2563EB"))
    navy = colors.HexColor("#0B162C")

    s_title = ParagraphStyle("QTTitle", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=accent)
    s_body = ParagraphStyle("QTBody", parent=styles["Normal"], fontName="Helvetica", fontSize=8.8, leading=12.5, textColor=colors.HexColor("#1E293B"))
    s_right = ParagraphStyle("QTRight", parent=s_body, alignment=TA_RIGHT)
    s_bold_r = ParagraphStyle("QTBR", parent=s_right, fontName="Helvetica-Bold")
    s_th = ParagraphStyle("QTTH", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.2, textColor=colors.white)
    s_th_r = ParagraphStyle("QTTHR", parent=s_th, alignment=TA_RIGHT)
    s_muted = ParagraphStyle("QTM", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=11, textColor=colors.HexColor("#64748B"))

    story = []
    biz = getattr(quotation, "business", None)
    logo = _resolve_logo(biz, upload_folder)

    seller_lines = [f"<b>{escape(quotation.seller_name or '')}</b>"]
    if quotation.seller_address:
        seller_lines.append(escape(quotation.seller_address).replace("\n", "<br/>"))
    if quotation.seller_gstin:
        seller_lines.append(f"<b>GSTIN:</b> {escape(quotation.seller_gstin)}")

    left_hdr = []
    if logo:
        left_hdr.append(logo)
        left_hdr.append(Spacer(1, 2 * mm))
    left_hdr.append(Paragraph("<br/>".join(seller_lines), s_body))

    right_hdr = [
        Paragraph("QUOTATION", s_title),
        Spacer(1, 1.5 * mm),
        Paragraph(f"<b>Quote #:</b> {escape(quotation.quotation_number)}", s_right),
        Paragraph(f"<b>Date:</b> {escape(format_date(quotation.quotation_date))}", s_right),
        Paragraph(f"<b>Valid Until:</b> {escape(format_date(quotation.expiry_date))}", s_right),
        Paragraph(f"<b>Status:</b> {escape(quotation.effective_status.upper())}", s_right),
    ]
    hdr = Table([[left_hdr, right_hdr]], colWidths=[usable_width * 0.58, usable_width * 0.42])
    hdr.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 2, accent), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story.append(hdr)
    story.append(Spacer(1, 5 * mm))

    bill_lines = [f"<b>Prepared For:</b> {escape(quotation.customer_name or '')}"]
    if quotation.customer_business_name:
        bill_lines.append(escape(quotation.customer_business_name))
    if quotation.customer_address:
        bill_lines.append(escape(quotation.customer_address).replace("\n", "<br/>"))
    if quotation.customer_email or quotation.customer_phone:
        bill_lines.append(" | ".join([x for x in (quotation.customer_phone, quotation.customer_email) if x]))
    story.append(Paragraph("<br/>".join(bill_lines), s_body))
    story.append(Spacer(1, 5 * mm))

    cur = quotation.currency or "INR"
    rows = [[_p("#", s_th), _p("Description", s_th), _p("Qty", s_th_r), _p("Unit Price", s_th_r), _p("Disc %", s_th_r), _p("Tax %", s_th_r), _p("Total", s_th_r)]]
    for idx, it in enumerate(quotation.items, start=1):
        rows.append([
            _p(str(idx), s_body),
            _p(it.description, s_body),
            _p(str(Decimal(it.quantity).normalize()), s_right),
            _p(format_currency(it.unit_price, cur, for_pdf=True), s_right),
            _p(f"{it.discount_percent}%", s_right),
            _p(f"{it.tax_rate}%", s_right),
            _p(format_currency(it.line_total, cur, for_pdf=True), s_bold_r),
        ])
    tbl = Table(rows, colWidths=[usable_width * 0.05, usable_width * 0.37, usable_width * 0.09, usable_width * 0.14, usable_width * 0.09, usable_width * 0.10, usable_width * 0.16], repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#CBD5E1")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 5 * mm))

    totals_tbl = Table([
        [_p("Subtotal", s_body), _p(format_currency(quotation.subtotal, cur, for_pdf=True), s_right)],
        [_p("Tax Total", s_body), _p(format_currency(quotation.tax_total, cur, for_pdf=True), s_right)],
        [_p("<b>Quoted Total</b>", s_body), _p(format_currency(quotation.grand_total, cur, for_pdf=True), s_bold_r)],
    ], colWidths=[usable_width * 0.25, usable_width * 0.20])
    totals_tbl.setStyle(TableStyle([("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EFF6FF")), ("LINEABOVE", (0, -1), (-1, -1), 1, accent)]))
    story.append(Table([[_p(f"<b>Amount in Words:</b><br/>{escape(amount_in_words(quotation.grand_total, cur))}", s_body), totals_tbl]], colWidths=[usable_width * 0.55, usable_width * 0.45]))

    if quotation.notes or quotation.terms_conditions:
        story.append(Spacer(1, 4 * mm))
        if quotation.notes:
            story.append(_p(f"<b>Notes:</b> {quotation.notes}", s_muted))
        if quotation.terms_conditions:
            story.append(_p(f"<b>Terms & Conditions:</b> {quotation.terms_conditions}", s_muted))

    story.append(Spacer(1, 6 * mm))
    story.append(_platform_footer_block(usable_width, s_muted))
    doc.build(story)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


def generate_report_pdf_bytes(title: str, business, headers: list[str], rows: list[list], summary: dict) -> bytes:
    """Export any financial report table as a clean landscape A4 PDF."""
    buffer = io.BytesIO()
    page_size = landscape(A4)
    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=title,
    )
    usable_width = page_size[0] - 24 * mm
    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("RepTitle", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=16, textColor=colors.HexColor("#0B162C"))
    s_sub = ParagraphStyle("RepSub", parent=styles["Normal"], fontName="Helvetica", fontSize=9, textColor=colors.HexColor("#64748B"))
    s_th = ParagraphStyle("RepTH", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8, textColor=colors.white)
    s_td = ParagraphStyle("RepTD", parent=styles["Normal"], fontName="Helvetica", fontSize=8, textColor=colors.HexColor("#1E293B"))

    story = [
        _p(f"{business.name} — {title}", s_title),
        Spacer(1, 1.5 * mm),
        _p(f"Generated by DEEP INVOICE | A DEEP GROUPS Product | Currency: {business.currency}", s_sub),
        Spacer(1, 4 * mm),
    ]

    if headers and rows:
        col_w = usable_width / len(headers)
        table_data = [[_p(h, s_th) for h in headers]]
        for r in rows:
            table_data.append([_p(str(c), s_td) for c in r])
        tbl = Table(table_data, colWidths=[col_w] * len(headers), repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B162C")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#CBD5E1")),
            ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#E2E8F0")),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(tbl)
    else:
        story.append(_p("No data rows available for this report period.", s_sub))

    story.append(Spacer(1, 6 * mm))
    story.append(_platform_footer_block(usable_width, s_sub))
    doc.build(story)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


def generate_payment_receipt_pdf_bytes(payment, upload_folder: str | None = None) -> bytes:
    """Generate a professional A4 PDF Payment Receipt for any recorded manual payment."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"Payment Receipt REC-{payment.id}",
    )
    usable_width = A4[0] - 32 * mm
    styles = getSampleStyleSheet()
    navy = colors.HexColor("#062B59")
    accent = colors.HexColor("#087FE5")
    s_title = ParagraphStyle("RecTitle", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=18, textColor=accent)
    s_body = ParagraphStyle("RecBody", parent=styles["Normal"], fontName="Helvetica", fontSize=9.2, leading=13, textColor=colors.HexColor("#1E293B"))
    s_bold = ParagraphStyle("RecBold", parent=s_body, fontName="Helvetica-Bold")
    s_right = ParagraphStyle("RecRight", parent=s_body, alignment=TA_RIGHT)
    s_muted = ParagraphStyle("RecMuted", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=11, textColor=colors.HexColor("#64748B"))

    inv = payment.invoice
    biz = getattr(payment, "business", None) or getattr(inv, "business", None)
    cur = inv.currency if inv else (biz.currency if biz else "INR")
    logo = _resolve_logo(biz, upload_folder)

    left_hdr = []
    if logo:
        left_hdr.append(logo)
        left_hdr.append(Spacer(1, 2 * mm))
    left_hdr.append(Paragraph(f"<b>{escape((inv.seller_name if inv else '') or (biz.name if biz else 'DEEP INVOICE'))}</b>", s_body))
    if inv and inv.seller_address:
        left_hdr.append(Paragraph(escape(inv.seller_address).replace("\n", "<br/>"), s_muted))

    right_hdr = [
        Paragraph("PAYMENT RECEIPT", s_title),
        Spacer(1, 1.5 * mm),
        Paragraph(f"<b>Receipt #:</b> REC-{payment.id:05d}", s_right),
        Paragraph(f"<b>Date:</b> {escape(format_date(payment.payment_date))}", s_right),
        Paragraph(f"<b>Invoice #:</b> {escape(inv.invoice_number if inv else '-')}", s_right),
    ]
    hdr = Table([[left_hdr, right_hdr]], colWidths=[usable_width * 0.56, usable_width * 0.44])
    hdr.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 2, accent), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))

    details_tbl = Table(
        [
            [_p("Received From", s_bold), _p(inv.customer_name if inv else "-", s_body)],
            [_p("Payment Method", s_bold), _p(payment.method or "-", s_body)],
            [_p("Reference #", s_bold), _p(payment.reference or "N/A", s_body)],
            [_p("Amount Received", s_bold), _p(f"<b>{format_currency(payment.amount, cur, for_pdf=True)}</b>", s_body)],
            [_p("Amount in Words", s_bold), _p(amount_in_words(payment.amount, cur), s_body)],
            [_p("Remaining Invoice Balance", s_bold), _p(format_currency(inv.balance_due, cur, for_pdf=True) if inv else "0.00", s_body)],
        ],
        colWidths=[usable_width * 0.34, usable_width * 0.66],
    )
    details_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F8FAFC")),
        ("BOX", (0, 0), (-1, -1), 0.7, navy),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))

    story = [hdr, Spacer(1, 6 * mm), details_tbl]
    if payment.notes:
        story.append(Spacer(1, 4 * mm))
        story.append(_p(f"<b>Notes:</b> {payment.notes}", s_muted))
    story.append(Spacer(1, 8 * mm))
    story.append(_platform_footer_block(usable_width, s_muted))
    doc.build(story)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes
