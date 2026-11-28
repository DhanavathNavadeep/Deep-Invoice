from decimal import Decimal
from app.extensions import db
from app.models import Product, StockMovement, User
from app.utils.audit import log_audit
from app.utils.notifications import create_notification


def _notify_if_low_stock(product: Product, user_id: int | None) -> None:
    if not product.is_low_stock or not user_id:
        return
    user = db.session.get(User, user_id)
    if user and not user.notify_low_stock:
        return
    dedupe = f"low_stock:{product.id}:{Decimal(product.stock_quantity).normalize()}"
    create_notification(
        user_id=user_id,
        business_id=product.business_id,
        notif_type="low_stock",
        title=f"Low Stock Alert: {product.name}",
        message=(
            f"Available stock for {product.name}"
            f"{' (' + product.product_code + ')' if product.product_code else ''} "
            f"is {Decimal(product.stock_quantity).normalize()} (threshold: {Decimal(product.low_stock_threshold).normalize()})."
        ),
        dedupe_key=dedupe,
    )


def apply_invoice_stock_deduction(invoice, user_id: int | None = None) -> None:
    """Deduct stock once when a standard invoice is issued."""
    if invoice.document_type != "invoice" or invoice.status in ("draft", "cancelled") or invoice.stock_deducted:
        return
    for item in invoice.items:
        if not item.product_id:
            continue
        prod = Product.query.filter_by(id=item.product_id, business_id=invoice.business_id).first()
        if not prod or not prod.track_inventory:
            continue
        qty = Decimal(item.quantity or 0)
        if qty <= 0:
            continue
        prod.stock_quantity = Decimal(prod.stock_quantity or 0) - qty
        db.session.add(
            StockMovement(
                business_id=invoice.business_id,
                product_id=prod.id,
                invoice_id=invoice.id,
                movement_type="sale",
                quantity_change=-qty,
                balance_after=prod.stock_quantity,
                reference=invoice.invoice_number,
                notes=f"Issued invoice {invoice.invoice_number}",
            )
        )
        _notify_if_low_stock(prod, user_id)
    invoice.stock_deducted = True


def restore_invoice_stock(invoice, user_id: int | None = None, reason: str = "Cancelled invoice") -> None:
    """Restore stock when an issued invoice that deducted stock is cancelled."""
    if not invoice.stock_deducted:
        return
    for item in invoice.items:
        if not item.product_id:
            continue
        prod = Product.query.filter_by(id=item.product_id, business_id=invoice.business_id).first()
        if not prod or not prod.track_inventory:
            continue
        qty = Decimal(item.quantity or 0)
        if qty <= 0:
            continue
        prod.stock_quantity = Decimal(prod.stock_quantity or 0) + qty
        db.session.add(
            StockMovement(
                business_id=invoice.business_id,
                product_id=prod.id,
                invoice_id=invoice.id,
                movement_type="cancel_restore",
                quantity_change=qty,
                balance_after=prod.stock_quantity,
                reference=invoice.invoice_number,
                notes=f"{reason} {invoice.invoice_number}",
            )
        )
    invoice.stock_deducted = False


def adjust_product_stock(
    product: Product,
    movement_type: str,
    quantity_delta: Decimal,
    user_id: int | None,
    reference: str = "",
    notes: str = "",
) -> StockMovement:
    product.track_inventory = True
    product.stock_quantity = Decimal(product.stock_quantity or 0) + Decimal(quantity_delta)
    mv = StockMovement(
        business_id=product.business_id,
        product_id=product.id,
        movement_type=movement_type,
        quantity_change=Decimal(quantity_delta),
        balance_after=product.stock_quantity,
        reference=reference[:120] if reference else None,
        notes=notes[:300] if notes else None,
    )
    db.session.add(mv)
    log_audit(
        entity_type="product",
        action="stock_adjusted",
        summary=f"Adjusted stock for {product.name} by {quantity_delta} (new balance: {product.stock_quantity})",
        business_id=product.business_id,
        user_id=user_id,
        entity_id=product.id,
    )
    _notify_if_low_stock(product, user_id)
    return mv
