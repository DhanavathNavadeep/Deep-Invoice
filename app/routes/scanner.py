from decimal import Decimal

from flask import Blueprint, Response, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from app.extensions import db
from app.models import Invoice, Product, ScanHistory, StockMovement
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.formatting import format_currency
from app.utils.qr_generator import (
    build_business_qr_payload,
    build_catalogue_qr_payload,
    build_invoice_payment_qr_payload,
    build_item_qr_payload,
    generate_product_labels_pdf,
    make_qr_png_bytes,
    make_qr_svg_bytes,
)
from app.utils.scanner import (
    BARCODE_FORMATS,
    UNITS_OF_MEASUREMENT,
    generate_qr_identifier,
    parse_scanned_code,
    validate_barcode,
)
from app.utils.validators import clean_str, parse_decimal


scanner_bp = Blueprint("scanner", __name__, url_prefix="/scanner")


def _serialize_product(prod: Product, biz) -> dict:
    img_url = (
        url_for("static", filename=f"uploads/{prod.image_filename}")
        if prod.image_filename
        else None
    )
    return {
        "id": prod.id,
        "item_type": prod.item_type or "product",
        "name": prod.name,
        "description": prod.description or "",
        "product_code": prod.product_code or "",
        "barcode_number": prod.barcode_number or "",
        "barcode_format": prod.barcode_format or "",
        "qr_identifier": prod.qr_identifier or "",
        "hsn_sac": prod.hsn_sac or "",
        "category": prod.category or "",
        "unit_price": f"{Decimal(prod.unit_price or 0):.2f}",
        "unit_price_formatted": format_currency(prod.unit_price, biz.currency),
        "purchase_price": f"{Decimal(prod.purchase_price or 0):.2f}",
        "tax_rate": f"{Decimal(prod.tax_rate or 0):.2f}",
        "unit_of_measurement": prod.unit_of_measurement or "pcs",
        "track_inventory": bool(prod.track_inventory and prod.item_type != "service"),
        "stock_quantity": float(prod.stock_quantity or 0),
        "low_stock_threshold": float(prod.low_stock_threshold or 0),
        "is_low_stock": prod.is_low_stock,
        "allow_overselling": bool(biz.allow_overselling),
        "image_url": img_url,
        "qr_png_url": url_for("scanner.item_qr_image", product_id=prod.id, ext="png"),
    }


@scanner_bp.route("/")
@login_required
@active_business_required
def hub():
    biz = current_user.get_active_business()
    mode = clean_str(request.args.get("mode") or "product_qr", 30)
    recent_scans = (
        ScanHistory.query.filter_by(business_id=biz.id)
        .order_by(ScanHistory.created_at.desc(), ScanHistory.id.desc())
        .limit(10)
        .all()
    )
    return render_template(
        "app/scanner/hub.html",
        biz=biz,
        mode=mode,
        barcode_formats=BARCODE_FORMATS,
        units=UNITS_OF_MEASUREMENT,
        recent_scans=recent_scans,
    )


@scanner_bp.route("/history")
@login_required
@active_business_required
def history():
    biz = current_user.get_active_business()
    q = clean_str(request.args.get("q"), 120)
    result_filter = clean_str(request.args.get("result") or "all", 30)

    query = ScanHistory.query.filter_by(business_id=biz.id)
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                ScanHistory.scanned_code.ilike(like),
                ScanHistory.item_name.ilike(like),
                ScanHistory.notes.ilike(like),
            )
        )
    if result_filter != "all":
        query = query.filter(ScanHistory.scan_result == result_filter)

    scans = query.order_by(ScanHistory.created_at.desc(), ScanHistory.id.desc()).limit(200).all()
    return render_template(
        "app/scanner/history.html",
        biz=biz,
        scans=scans,
        q=q,
        result_filter=result_filter,
    )


@scanner_bp.route("/qr-generator")
@login_required
@active_business_required
def qr_generator():
    biz = current_user.get_active_business()
    items = Product.query.filter_by(business_id=biz.id).order_by(Product.item_type.asc(), Product.name.asc()).all()
    changed = False
    for it in items:
        if not it.qr_identifier:
            it.qr_identifier = generate_qr_identifier(it.item_type or "product")
            changed = True
    if changed:
        db.session.commit()

    invoices = (
        Invoice.query.filter(Invoice.business_id == biz.id, Invoice.status != "cancelled")
        .order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
        .limit(25)
        .all()
    )
    return render_template("app/scanner/qr_generator.html", biz=biz, items=items, invoices=invoices)


@scanner_bp.route("/api/lookup", methods=["POST"])
@login_required
@active_business_required
def api_lookup():
    biz = current_user.get_active_business()
    data = request.get_json(silent=True) or request.form
    raw_code = data.get("code") or ""
    scan_mode = clean_str(data.get("scan_mode") or "product_qr", 30)
    item_type_hint = clean_str(data.get("item_type"), 20)
    detected_format = clean_str(data.get("detected_format"), 30)

    ok, token, err = parse_scanned_code(raw_code)
    if not ok:
        db.session.add(
            ScanHistory(
                business_id=biz.id,
                user_id=current_user.id,
                scanned_code=clean_str(raw_code, 120) or "(empty)",
                scan_mode=scan_mode,
                detected_format=detected_format,
                scan_result="invalid",
                notes=err[:250],
            )
        )
        db.session.commit()
        return jsonify({"found": False, "valid": False, "error": err}), 400

    token_lower = token.lower()
    query = Product.query.filter(
        Product.business_id == biz.id,
        or_(
            func.lower(Product.qr_identifier) == token_lower,
            func.lower(Product.barcode_number) == token_lower,
            func.lower(Product.product_code) == token_lower,
        ),
    )
    if item_type_hint in ("product", "service"):
        exact_type_match = query.filter(Product.item_type == item_type_hint).first()
        prod = exact_type_match or query.first()
    else:
        prod = query.first()

    if prod:
        if not prod.qr_identifier:
            prod.qr_identifier = generate_qr_identifier(prod.item_type or "product")
        db.session.add(
            ScanHistory(
                business_id=biz.id,
                user_id=current_user.id,
                product_id=prod.id,
                scanned_code=token[:120],
                scan_mode=scan_mode,
                detected_format=detected_format or prod.barcode_format or "QR",
                item_name=prod.name,
                scan_result="found",
                notes=f"Matched {prod.item_type}: {prod.name}",
            )
        )
        db.session.commit()
        return jsonify({"found": True, "valid": True, "item": _serialize_product(prod, biz)})

    db.session.add(
        ScanHistory(
            business_id=biz.id,
            user_id=current_user.id,
            scanned_code=token[:120],
            scan_mode=scan_mode,
            detected_format=detected_format,
            scan_result="not_found",
            notes="No matching product or service in business catalogue",
        )
    )
    db.session.commit()
    return jsonify({"found": False, "valid": True, "code": token})


@scanner_bp.route("/api/search")
@login_required
@active_business_required
def api_search():
    biz = current_user.get_active_business()
    q = clean_str(request.args.get("q"), 100)
    item_type = clean_str(request.args.get("item_type"), 20)

    query = Product.query.filter_by(business_id=biz.id)
    if item_type in ("product", "service"):
        query = query.filter(Product.item_type == item_type)
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                Product.name.ilike(like),
                Product.product_code.ilike(like),
                Product.barcode_number.ilike(like),
                Product.qr_identifier.ilike(like),
                Product.category.ilike(like),
            )
        )
    items = query.order_by(Product.name.asc()).limit(25).all()
    return jsonify({"items": [_serialize_product(p, biz) for p in items]})


@scanner_bp.route("/api/quick-create", methods=["POST"])
@login_required
@active_business_required
def api_quick_create():
    biz = current_user.get_active_business()
    data = request.get_json(silent=True) or request.form

    item_type = clean_str(data.get("item_type") or "product", 20).lower()
    if item_type not in ("product", "service"):
        item_type = "product"

    name = clean_str(data.get("name"), 160)
    if not name:
        return jsonify({"ok": False, "error": "Product/Service name is required."}), 400

    product_code = clean_str(data.get("product_code"), 60)
    barcode_raw = clean_str(data.get("barcode_number"), 64)
    barcode_fmt = clean_str(data.get("barcode_format"), 24)
    qr_id = clean_str(data.get("qr_identifier"), 80)

    if barcode_raw:
        valid_bc, norm_bc, resolved_fmt = validate_barcode(barcode_raw, barcode_fmt)
        if not valid_bc:
            return jsonify({"ok": False, "error": resolved_fmt}), 400
        barcode_raw = norm_bc
        barcode_fmt = resolved_fmt
        if Product.query.filter_by(business_id=biz.id, barcode_number=barcode_raw).first():
            return jsonify({"ok": False, "error": f"Duplicate barcode '{barcode_raw}' already exists in your catalogue."}), 409

    if product_code and Product.query.filter_by(business_id=biz.id, product_code=product_code).first():
        return jsonify({"ok": False, "error": f"Duplicate code '{product_code}' already exists in your catalogue."}), 409

    if qr_id:
        ok_qr, clean_qr, err_qr = parse_scanned_code(qr_id)
        if not ok_qr:
            return jsonify({"ok": False, "error": err_qr}), 400
        qr_id = clean_qr
        if Product.query.filter_by(business_id=biz.id, qr_identifier=qr_id).first():
            return jsonify({"ok": False, "error": f"Duplicate QR identifier '{qr_id}' already exists."}), 409
    else:
        qr_id = generate_qr_identifier(item_type)

    unit_price = parse_decimal(data.get("unit_price"), "0.00", min_val="0")
    purchase_price = parse_decimal(data.get("purchase_price"), "0.00", min_val="0")
    tax_rate = parse_decimal(data.get("tax_rate"), "0.00", min_val="0", max_val="100")
    track_inv = bool(data.get("track_inventory")) and item_type == "product"
    init_stock = parse_decimal(data.get("stock_quantity"), "0.000", min_val="0") if track_inv else Decimal("0.000")
    low_thresh = parse_decimal(data.get("low_stock_threshold"), "5.000", min_val="0")

    prod = Product(
        business_id=biz.id,
        item_type=item_type,
        name=name,
        description=clean_str(data.get("description"), 1000),
        product_code=product_code or None,
        barcode_number=barcode_raw or None,
        barcode_format=barcode_fmt or None,
        qr_identifier=qr_id,
        hsn_sac=clean_str(data.get("hsn_sac"), 20),
        unit_price=unit_price,
        purchase_price=purchase_price,
        tax_rate=tax_rate,
        category=clean_str(data.get("category"), 80),
        unit_of_measurement=clean_str(data.get("unit_of_measurement") or ("hrs" if item_type == "service" else "pcs"), 32),
        track_inventory=track_inv,
        stock_quantity=init_stock,
        low_stock_threshold=low_thresh,
    )
    db.session.add(prod)
    db.session.flush()

    if track_inv and init_stock > 0:
        db.session.add(
            StockMovement(
                business_id=biz.id,
                product_id=prod.id,
                movement_type="stock_in",
                quantity_change=init_stock,
                balance_after=init_stock,
                reference="Scanner Quick Add",
                notes=f"Initial stock via scanner for {prod.name}",
            )
        )

    db.session.add(
        ScanHistory(
            business_id=biz.id,
            user_id=current_user.id,
            product_id=prod.id,
            scanned_code=barcode_raw or qr_id or product_code or prod.name[:60],
            scan_mode="service_qr" if item_type == "service" else "product_barcode",
            detected_format=barcode_fmt or "QR",
            item_name=prod.name,
            scan_result="created_item",
            notes=f"Added new {item_type} via scanner",
        )
    )
    log_audit(
        entity_type="product",
        action=f"{item_type}_created_via_scanner",
        summary=f"Created {item_type} '{prod.name}' via scanner",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=prod.id,
    )
    db.session.commit()
    return jsonify({"ok": True, "item": _serialize_product(prod, biz)}), 201


@scanner_bp.route("/item/<qr_identifier>")
@login_required
@active_business_required
def open_by_qr(qr_identifier: str):
    biz = current_user.get_active_business()
    prod = Product.query.filter_by(business_id=biz.id, qr_identifier=qr_identifier).first_or_404()
    return redirect(url_for("products.list_products", q=prod.qr_identifier or prod.name))


@scanner_bp.route("/qr/item/<int:product_id>.<ext>")
@login_required
@active_business_required
def item_qr_image(product_id: int, ext: str):
    biz = current_user.get_active_business()
    prod = Product.query.filter_by(id=product_id, business_id=biz.id).first_or_404()
    if not prod.qr_identifier:
        prod.qr_identifier = generate_qr_identifier(prod.item_type or "product")
        db.session.commit()

    payload = build_item_qr_payload(prod)
    fname = f"{prod.qr_identifier}.{ext}"
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    if ext == "svg":
        return Response(
            make_qr_svg_bytes(payload),
            mimetype="image/svg+xml",
            headers={"Content-Disposition": f'{disp}; filename="{fname}"'},
        )
    return Response(
        make_qr_png_bytes(payload),
        mimetype="image/png",
        headers={"Content-Disposition": f'{disp}; filename="{fname}"'},
    )


@scanner_bp.route("/qr/catalogue.<ext>")
@login_required
@active_business_required
def catalogue_qr_image(ext: str):
    biz = current_user.get_active_business()
    payload = build_catalogue_qr_payload(biz)
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    if ext == "svg":
        return Response(make_qr_svg_bytes(payload), mimetype="image/svg+xml", headers={"Content-Disposition": f'{disp}; filename="catalogue_qr.svg"'})
    return Response(make_qr_png_bytes(payload), mimetype="image/png", headers={"Content-Disposition": f'{disp}; filename="catalogue_qr.png"'})


@scanner_bp.route("/qr/business.<ext>")
@login_required
@active_business_required
def business_qr_image(ext: str):
    biz = current_user.get_active_business()
    payload = build_business_qr_payload(biz)
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    if ext == "svg":
        return Response(make_qr_svg_bytes(payload), mimetype="image/svg+xml", headers={"Content-Disposition": f'{disp}; filename="business_qr.svg"'})
    return Response(make_qr_png_bytes(payload), mimetype="image/png", headers={"Content-Disposition": f'{disp}; filename="business_qr.png"'})


@scanner_bp.route("/qr/invoice/<int:invoice_id>.<ext>")
@login_required
@active_business_required
def invoice_payment_qr(invoice_id: int, ext: str):
    biz = current_user.get_active_business()
    inv = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    payload = build_invoice_payment_qr_payload(inv)
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    if ext == "svg":
        return Response(make_qr_svg_bytes(payload), mimetype="image/svg+xml", headers={"Content-Disposition": f'{disp}; filename="invoice_{inv.id}_qr.svg"'})
    return Response(make_qr_png_bytes(payload), mimetype="image/png", headers={"Content-Disposition": f'{disp}; filename="invoice_{inv.id}_qr.png"'})


@scanner_bp.route("/labels/pdf")
@login_required
@active_business_required
def print_labels_pdf():
    biz = current_user.get_active_business()
    ids_raw = clean_str(request.args.get("ids"), 500)
    query = Product.query.filter_by(business_id=biz.id)
    if ids_raw:
        id_list = [int(x) for x in ids_raw.split(",") if x.strip().isdigit()]
        if id_list:
            query = query.filter(Product.id.in_(id_list))
    products = query.order_by(Product.name.asc()).all()

    changed = False
    for p in products:
        if not p.qr_identifier:
            p.qr_identifier = generate_qr_identifier(p.item_type or "product")
            changed = True
    if changed:
        db.session.commit()

    pdf_bytes = generate_product_labels_pdf(biz, products)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": 'inline; filename="deep_invoice_qr_labels.pdf"'},
    )
