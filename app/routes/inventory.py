from decimal import Decimal

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Product, StockMovement
from app.utils.decorators import active_business_required
from app.utils.inventory import adjust_product_stock
from app.utils.validators import clean_str, parse_decimal


inventory_bp = Blueprint("inventory", __name__, url_prefix="/inventory")


@inventory_bp.route("/")
@login_required
@active_business_required
def index():
    biz = current_user.get_active_business()
    filter_mode = clean_str(request.args.get("filter") or "all", 24)

    products = Product.query.filter_by(business_id=biz.id).order_by(Product.name.asc()).all()
    if filter_mode == "tracked":
        display_products = [p for p in products if p.track_inventory]
    elif filter_mode == "low_stock":
        display_products = [p for p in products if p.is_low_stock]
    else:
        display_products = products

    low_stock_products = [p for p in products if p.is_low_stock]
    movements = (
        StockMovement.query.filter_by(business_id=biz.id)
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        .limit(60)
        .all()
    )
    total_inventory_value = sum(
        (Decimal(p.stock_quantity or 0) * Decimal(p.purchase_price or 0) for p in products if p.track_inventory),
        Decimal("0.00"),
    )

    return render_template(
        "app/inventory/index.html",
        biz=biz,
        products=display_products,
        low_stock_count=len(low_stock_products),
        tracked_count=sum(1 for p in products if p.track_inventory),
        total_inventory_value=total_inventory_value,
        movements=movements,
        filter_mode=filter_mode,
    )


@inventory_bp.route("/<int:product_id>/adjust", methods=["POST"])
@login_required
@active_business_required
def adjust_stock(product_id: int):
    biz = current_user.get_active_business()
    prod = Product.query.filter_by(id=product_id, business_id=biz.id).first_or_404()

    mode = clean_str(request.form.get("movement_type") or "stock_in", 30)
    qty = parse_decimal(request.form.get("quantity"), "0", min_val="0")
    notes = clean_str(request.form.get("notes"), 300)
    reference = clean_str(request.form.get("reference"), 120)

    if "purchase_price" in request.form and request.form.get("purchase_price") != "":
        prod.purchase_price = parse_decimal(request.form.get("purchase_price"), "0.00", min_val="0")
    if "low_stock_threshold" in request.form and request.form.get("low_stock_threshold") != "":
        prod.low_stock_threshold = parse_decimal(request.form.get("low_stock_threshold"), "5.000", min_val="0")

    if mode == "stock_in":
        delta = qty
    elif mode == "stock_out":
        delta = -qty
    elif mode == "set_exact":
        delta = qty - Decimal(prod.stock_quantity or 0)
        mode = "adjustment"
    else:
        flash("Invalid stock movement type.", "danger")
        return redirect(url_for("inventory.index"))

    if delta == Decimal("0") and prod.track_inventory:
        db.session.commit()
        flash(f"Updated thresholds for '{prod.name}'.", "success")
        return redirect(url_for("inventory.index"))

    adjust_product_stock(
        product=prod,
        movement_type=mode,
        quantity_delta=delta,
        user_id=current_user.id,
        reference=reference,
        notes=notes or "Manual stock adjustment",
    )
    db.session.commit()
    flash(f"Stock updated for '{prod.name}'. Current quantity: {Decimal(prod.stock_quantity).normalize()}.", "success")
    return redirect(url_for("inventory.index"))
