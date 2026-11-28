import csv
import io
from decimal import Decimal

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.models import Product, StockMovement
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.plans import check_resource_limit
from app.utils.scanner import (
    BARCODE_FORMATS,
    UNITS_OF_MEASUREMENT,
    generate_qr_identifier,
    save_uploaded_product_image,
    validate_barcode,
)
from app.utils.validators import clean_str, parse_decimal


products_bp = Blueprint("products", __name__, url_prefix="/products")


@products_bp.route("/")
@login_required
@active_business_required
def list_products():
    biz = current_user.get_active_business()
    q = clean_str(request.args.get("q"), 120)
    category = clean_str(request.args.get("category"), 80)
    item_type = clean_str(request.args.get("item_type"), 20)

    query = Product.query.filter_by(business_id=biz.id)
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                Product.name.ilike(like),
                Product.description.ilike(like),
                Product.product_code.ilike(like),
                Product.barcode_number.ilike(like),
                Product.qr_identifier.ilike(like),
                Product.hsn_sac.ilike(like),
                Product.category.ilike(like),
            )
        )
    if category:
        query = query.filter(Product.category == category)
    if item_type in ("product", "service"):
        query = query.filter(Product.item_type == item_type)

    products = query.order_by(Product.created_at.desc()).all()
    changed = False
    for p in products:
        if not p.qr_identifier:
            p.qr_identifier = generate_qr_identifier(p.item_type or "product")
            changed = True
    if changed:
        db.session.commit()

    categories = sorted(
        {p.category for p in Product.query.filter_by(business_id=biz.id).all() if p.category}
    )
    return render_template(
        "app/products/list.html",
        products=products,
        categories=categories,
        q=q,
        selected_category=category,
        selected_type=item_type,
        barcode_formats=BARCODE_FORMATS,
        units=UNITS_OF_MEASUREMENT,
        biz=biz,
    )


@products_bp.route("/create", methods=["POST"])
@login_required
@active_business_required
def create_product():
    biz = current_user.get_active_business()
    limit_err = check_resource_limit(current_user, biz, "products")
    if limit_err:
        flash(limit_err, "warning")
        return redirect(url_for("public.pricing"))
    name = clean_str(request.form.get("name"), 160)
    if not name:
        flash("Product or service name is required.", "danger")
        return redirect(url_for("products.list_products"))

    item_type = clean_str(request.form.get("item_type") or "product", 20).lower()
    if item_type not in ("product", "service"):
        item_type = "product"

    product_code = clean_str(request.form.get("product_code"), 60)
    barcode_raw = clean_str(request.form.get("barcode_number"), 64)
    barcode_fmt = clean_str(request.form.get("barcode_format"), 24)
    qr_id = clean_str(request.form.get("qr_identifier"), 80)

    if barcode_raw:
        valid_bc, norm_bc, resolved_fmt = validate_barcode(barcode_raw, barcode_fmt)
        if not valid_bc:
            flash(resolved_fmt, "danger")
            return redirect(url_for("products.list_products"))
        barcode_raw = norm_bc
        barcode_fmt = resolved_fmt
        if Product.query.filter_by(business_id=biz.id, barcode_number=barcode_raw).first():
            flash(f"Duplicate barcode '{barcode_raw}' already exists in your catalogue.", "danger")
            return redirect(url_for("products.list_products"))

    if product_code and Product.query.filter_by(business_id=biz.id, product_code=product_code).first():
        flash(f"Duplicate product/service code '{product_code}' already exists.", "danger")
        return redirect(url_for("products.list_products"))

    if not qr_id:
        qr_id = generate_qr_identifier(item_type)
    elif Product.query.filter_by(business_id=biz.id, qr_identifier=qr_id).first():
        flash(f"Duplicate QR identifier '{qr_id}' already exists.", "danger")
        return redirect(url_for("products.list_products"))

    img_filename = None
    img_file = request.files.get("image")
    if img_file and img_file.filename:
        img_filename, img_err = save_uploaded_product_image(
            img_file,
            current_app.config["UPLOAD_FOLDER"],
            current_app.config["ALLOWED_LOGO_EXTENSIONS"],
        )
        if img_err:
            flash(img_err, "danger")
            return redirect(url_for("products.list_products"))

    track_inv = bool(request.form.get("track_inventory")) and item_type == "product"
    init_stock = parse_decimal(request.form.get("stock_quantity"), "0.000", min_val="0")
    product = Product(
        business_id=biz.id,
        item_type=item_type,
        name=name,
        description=clean_str(request.form.get("description"), 1000),
        product_code=product_code or None,
        barcode_number=barcode_raw or None,
        barcode_format=barcode_fmt or None,
        qr_identifier=qr_id,
        hsn_sac=clean_str(request.form.get("hsn_sac"), 20),
        unit_price=parse_decimal(request.form.get("unit_price"), "0.00", min_val="0"),
        purchase_price=parse_decimal(request.form.get("purchase_price"), "0.00", min_val="0"),
        tax_rate=parse_decimal(request.form.get("tax_rate"), "0.00", min_val="0", max_val="100"),
        category=clean_str(request.form.get("category"), 80),
        unit_of_measurement=clean_str(request.form.get("unit_of_measurement") or ("hrs" if item_type == "service" else "pcs"), 32),
        image_filename=img_filename,
        track_inventory=track_inv,
        stock_quantity=init_stock if track_inv else Decimal("0.000"),
        low_stock_threshold=parse_decimal(request.form.get("low_stock_threshold"), "5.000", min_val="0"),
    )
    db.session.add(product)
    db.session.flush()
    if track_inv and init_stock > 0:
        db.session.add(
            StockMovement(
                business_id=biz.id,
                product_id=product.id,
                movement_type="stock_in",
                quantity_change=init_stock,
                balance_after=init_stock,
                reference="Initial Stock",
                notes=f"Opening stock for {product.name}",
            )
        )
    db.session.commit()
    flash(f"{item_type.title()} '{product.name}' added.", "success")
    return redirect(url_for("products.list_products"))


@products_bp.route("/<int:product_id>/edit", methods=["POST"])
@login_required
@active_business_required
def edit_product(product_id: int):
    biz = current_user.get_active_business()
    product = Product.query.filter_by(id=product_id, business_id=biz.id).first_or_404()

    name = clean_str(request.form.get("name"), 160)
    if not name:
        flash("Product or service name is required.", "danger")
        return redirect(url_for("products.list_products"))

    product_code = clean_str(request.form.get("product_code"), 60)
    if product_code:
        dup_code = Product.query.filter(
            Product.business_id == biz.id,
            Product.product_code == product_code,
            Product.id != product.id,
        ).first()
        if dup_code:
            flash(f"Code '{product_code}' is already assigned to another item.", "danger")
            return redirect(url_for("products.list_products"))

    barcode_raw = clean_str(request.form.get("barcode_number"), 64)
    barcode_fmt = clean_str(request.form.get("barcode_format"), 24)
    if barcode_raw:
        valid_bc, norm_bc, resolved_fmt = validate_barcode(barcode_raw, barcode_fmt)
        if not valid_bc:
            flash(resolved_fmt, "danger")
            return redirect(url_for("products.list_products"))
        dup_bc = Product.query.filter(
            Product.business_id == biz.id,
            Product.barcode_number == norm_bc,
            Product.id != product.id,
        ).first()
        if dup_bc:
            flash(f"Barcode '{norm_bc}' is already assigned to another item.", "danger")
            return redirect(url_for("products.list_products"))
        product.barcode_number = norm_bc
        product.barcode_format = resolved_fmt
    elif "barcode_number" in request.form:
        product.barcode_number = None
        product.barcode_format = None

    img_file = request.files.get("image")
    if img_file and img_file.filename:
        saved_img, img_err = save_uploaded_product_image(
            img_file,
            current_app.config["UPLOAD_FOLDER"],
            current_app.config["ALLOWED_LOGO_EXTENSIONS"],
        )
        if img_err:
            flash(img_err, "danger")
            return redirect(url_for("products.list_products"))
        product.image_filename = saved_img

    product.name = name
    if "item_type" in request.form:
        it = clean_str(request.form.get("item_type"), 20).lower()
        if it in ("product", "service"):
            product.item_type = it
    product.description = clean_str(request.form.get("description"), 1000)
    product.product_code = product_code or None
    product.hsn_sac = clean_str(request.form.get("hsn_sac"), 20)
    product.unit_price = parse_decimal(request.form.get("unit_price"), "0.00", min_val="0")
    if "purchase_price" in request.form:
        product.purchase_price = parse_decimal(request.form.get("purchase_price"), "0.00", min_val="0")
    product.tax_rate = parse_decimal(request.form.get("tax_rate"), "0.00", min_val="0", max_val="100")
    product.category = clean_str(request.form.get("category"), 80)
    if "unit_of_measurement" in request.form:
        product.unit_of_measurement = clean_str(request.form.get("unit_of_measurement") or "pcs", 32)
    if "track_inventory_present" in request.form:
        product.track_inventory = bool(request.form.get("track_inventory")) and product.item_type == "product"
    if "low_stock_threshold" in request.form:
        product.low_stock_threshold = parse_decimal(request.form.get("low_stock_threshold"), "5.000", min_val="0")
    if not product.qr_identifier:
        product.qr_identifier = generate_qr_identifier(product.item_type or "product")

    db.session.commit()
    flash(f"'{product.name}' updated. Existing saved invoices remain unchanged.", "success")
    return redirect(url_for("products.list_products"))


@products_bp.route("/import-template")
@login_required
def import_template():
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "name", "item_type", "product_code", "barcode_number", "barcode_format",
        "description", "category", "unit_price", "purchase_price", "tax_rate",
        "hsn_sac", "stock_quantity", "low_stock_threshold", "unit_of_measurement"
    ])
    writer.writerow([
        "Sample Wireless Mouse", "product", "SKU-101", "8901234567893", "EAN-13",
        "Ergonomic USB Mouse", "Electronics", "799.00", "450.00", "18.00",
        "847160", "25", "5", "pcs"
    ])
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="deep_invoice_product_import_template.csv"'},
    )


@products_bp.route("/import", methods=["POST"])
@login_required
@active_business_required
def import_csv():
    biz = current_user.get_active_business()
    csv_file = request.files.get("csv_file")
    if not csv_file or not csv_file.filename or not csv_file.filename.lower().endswith(".csv"):
        flash("Please upload a valid .csv file.", "danger")
        return redirect(url_for("products.list_products"))

    raw = csv_file.read().decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    imported = 0
    skipped = 0

    for row in reader:
        name = clean_str(row.get("name"), 160)
        if not name:
            skipped += 1
            continue
        item_type = clean_str(row.get("item_type") or "product", 20).lower()
        if item_type not in ("product", "service"):
            item_type = "product"

        code = clean_str(row.get("product_code"), 60)
        bc_raw = clean_str(row.get("barcode_number"), 64)
        bc_fmt = clean_str(row.get("barcode_format"), 24)
        if bc_raw:
            ok_bc, norm_bc, res_fmt = validate_barcode(bc_raw, bc_fmt)
            if not ok_bc or Product.query.filter_by(business_id=biz.id, barcode_number=norm_bc).first():
                skipped += 1
                continue
            bc_raw = norm_bc
            bc_fmt = res_fmt
        if code and Product.query.filter_by(business_id=biz.id, product_code=code).first():
            skipped += 1
            continue

        qty = parse_decimal(row.get("stock_quantity"), "0", min_val="0")
        track = item_type == "product" and qty > 0
        prod = Product(
            business_id=biz.id,
            item_type=item_type,
            name=name,
            product_code=code or None,
            barcode_number=bc_raw or None,
            barcode_format=bc_fmt or None,
            qr_identifier=generate_qr_identifier(item_type),
            description=clean_str(row.get("description"), 1000),
            category=clean_str(row.get("category"), 80),
            unit_price=parse_decimal(row.get("unit_price"), "0.00", min_val="0"),
            purchase_price=parse_decimal(row.get("purchase_price"), "0.00", min_val="0"),
            tax_rate=parse_decimal(row.get("tax_rate"), "0.00", min_val="0", max_val="100"),
            hsn_sac=clean_str(row.get("hsn_sac"), 20),
            track_inventory=track,
            stock_quantity=qty if track else Decimal("0.000"),
            low_stock_threshold=parse_decimal(row.get("low_stock_threshold"), "5.000", min_val="0"),
            unit_of_measurement=clean_str(row.get("unit_of_measurement") or "pcs", 32),
        )
        db.session.add(prod)
        db.session.flush()
        if track and qty > 0:
            db.session.add(
                StockMovement(
                    business_id=biz.id,
                    product_id=prod.id,
                    movement_type="stock_in",
                    quantity_change=qty,
                    balance_after=qty,
                    reference="CSV Bulk Import",
                    notes=f"Imported {prod.name}",
                )
            )
        imported += 1

    log_audit(
        entity_type="product",
        action="csv_bulk_import",
        summary=f"CSV bulk import: {imported} imported, {skipped} skipped",
        business_id=biz.id,
        user_id=current_user.id,
    )
    db.session.commit()
    flash(f"CSV Import complete: {imported} item(s) imported, {skipped} skipped (duplicates/invalid).", "success")
    return redirect(url_for("products.list_products"))


@products_bp.route("/<int:product_id>/delete", methods=["POST"])
@login_required
@active_business_required
def delete_product(product_id: int):
    biz = current_user.get_active_business()
    product = Product.query.filter_by(id=product_id, business_id=biz.id).first_or_404()
    db.session.delete(product)
    db.session.commit()
    flash(f"'{product.name}' deleted.", "success")
    return redirect(url_for("products.list_products"))
