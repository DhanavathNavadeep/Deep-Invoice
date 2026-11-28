from datetime import date, datetime, timezone
from decimal import Decimal
from flask_login import UserMixin
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash
from app.extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(40), unique=True, nullable=True, index=True)
    firebase_uid = db.Column(db.String(128), unique=True, nullable=True, index=True)
    auth_provider = db.Column(db.String(32), nullable=False, default="password")
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="user")
    plan = db.Column(db.String(20), nullable=False, default="FREE")
    is_active_account = db.Column("is_active", db.Boolean, nullable=False, default=True)
    active_business_id = db.Column(db.Integer, nullable=True)

    # Notification Preferences
    notify_invoice_created = db.Column(db.Boolean, nullable=False, default=True)
    notify_payment_recorded = db.Column(db.Boolean, nullable=False, default=True)
    notify_overdue_alerts = db.Column(db.Boolean, nullable=False, default=True)
    notify_low_stock = db.Column(db.Boolean, nullable=False, default=True)

    # Phase 6 Onboarding & Referral Tracking
    onboarding_dismissed = db.Column(db.Boolean, nullable=False, default=False)
    referral_code = db.Column(db.String(24), unique=True, nullable=True, index=True)
    referred_by_code = db.Column(db.String(24), nullable=True, index=True)

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    last_login_at = db.Column(db.DateTime, nullable=True)

    businesses = db.relationship(
        "Business", backref="owner", lazy="dynamic", cascade="all, delete-orphan"
    )
    notifications = db.relationship(
        "Notification", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    reset_tokens = db.relationship(
        "PasswordResetToken", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )

    @property
    def is_active(self) -> bool:
        return bool(self.is_active_account)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def get_active_business(self):
        if self.active_business_id:
            biz = Business.query.filter_by(id=self.active_business_id, owner_id=self.id).first()
            if biz:
                return biz
        biz = Business.query.filter_by(owner_id=self.id).order_by(Business.id.asc()).first()
        if biz and self.active_business_id != biz.id:
            self.active_business_id = biz.id
            db.session.commit()
        return biz


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash = db.Column(db.String(128), unique=True, nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > utcnow()


class Business(db.Model):
    __tablename__ = "businesses"

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = db.Column(db.String(160), nullable=False)
    logo_filename = db.Column(db.String(255), nullable=True)
    address = db.Column(db.Text, nullable=True)
    state = db.Column(db.String(80), nullable=True)
    email = db.Column(db.String(180), nullable=True)
    phone = db.Column(db.String(40), nullable=True)
    website = db.Column(db.String(200), nullable=True)
    gstin = db.Column(db.String(20), nullable=True)
    bank_instructions = db.Column(db.Text, nullable=True)
    currency = db.Column(db.String(10), nullable=False, default="INR")
    invoice_prefix_format = db.Column(db.String(60), nullable=False, default="INV-{YYYY}-{SEQ}")
    next_invoice_seq = db.Column(db.Integer, nullable=False, default=1)
    default_tax_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("18.00"))
    default_gst_enabled = db.Column(db.Boolean, nullable=False, default=False)
    default_payment_terms = db.Column(db.String(60), nullable=False, default="Net 14")
    default_notes = db.Column(db.Text, nullable=True)
    default_terms = db.Column(db.Text, nullable=True)
    default_template = db.Column(db.String(30), nullable=False, default="modern")

    accent_color = db.Column(db.String(16), nullable=False, default="#087FE5")
    date_format = db.Column(db.String(24), nullable=False, default="%d %b %Y")
    quotation_prefix_format = db.Column(db.String(60), nullable=False, default="QT-{YYYY}-{SEQ}")
    next_quotation_seq = db.Column(db.Integer, nullable=False, default=1)
    allow_overselling = db.Column(db.Boolean, nullable=False, default=False)
    auto_send_email = db.Column(db.Boolean, nullable=False, default=False)
    auto_send_whatsapp = db.Column(db.Boolean, nullable=False, default=False)
    auto_send_sms = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    customers = db.relationship("Customer", backref="business", lazy="dynamic", cascade="all, delete-orphan")
    products = db.relationship("Product", backref="business", lazy="dynamic", cascade="all, delete-orphan")
    invoices = db.relationship("Invoice", backref="business", lazy="dynamic", cascade="all, delete-orphan")
    quotations = db.relationship("Quotation", backref="business", lazy="dynamic", cascade="all, delete-orphan")
    expenses = db.relationship("Expense", backref="business", lazy="dynamic", cascade="all, delete-orphan")
    payments = db.relationship("Payment", backref="business", lazy="dynamic", cascade="all, delete-orphan")


class Customer(db.Model):
    __tablename__ = "customers"

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = db.Column(db.String(140), nullable=False)
    business_name = db.Column(db.String(160), nullable=True)
    phone = db.Column(db.String(40), nullable=True)
    email = db.Column(db.String(180), nullable=True)
    billing_address = db.Column(db.Text, nullable=True)
    state = db.Column(db.String(80), nullable=True)
    gstin = db.Column(db.String(20), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    invoices = db.relationship("Invoice", backref="customer", lazy="dynamic")
    quotations = db.relationship("Quotation", backref="customer", lazy="dynamic")


class Product(db.Model):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_type = db.Column(db.String(20), nullable=False, default="product")  # 'product' | 'service'
    name = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=True)
    product_code = db.Column(db.String(60), nullable=True, index=True)
    barcode_number = db.Column(db.String(64), nullable=True, index=True)
    barcode_format = db.Column(db.String(24), nullable=True)
    qr_identifier = db.Column(db.String(80), nullable=True, index=True)
    hsn_sac = db.Column(db.String(20), nullable=True)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    tax_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    category = db.Column(db.String(80), nullable=True)
    unit_of_measurement = db.Column(db.String(32), nullable=False, default="pcs")
    image_filename = db.Column(db.String(255), nullable=True)

    purchase_price = db.Column(db.Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    track_inventory = db.Column(db.Boolean, nullable=False, default=False)
    stock_quantity = db.Column(db.Numeric(12, 3), nullable=False, default=Decimal("0.000"))
    low_stock_threshold = db.Column(db.Numeric(12, 3), nullable=False, default=Decimal("5.000"))

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    stock_movements = db.relationship(
        "StockMovement", backref="product", lazy="dynamic", cascade="all, delete-orphan"
    )

    @property
    def is_low_stock(self) -> bool:
        if not self.track_inventory or self.item_type == "service":
            return False
        return Decimal(self.stock_quantity or 0) <= Decimal(self.low_stock_threshold or 0)


class ScanHistory(db.Model):
    __tablename__ = "scan_history"
    __table_args__ = (
        db.Index("ix_scan_history_biz_created", "business_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)
    scanned_code = db.Column(db.String(120), nullable=False, index=True)
    scan_mode = db.Column(db.String(30), nullable=False, default="product_qr")
    detected_format = db.Column(db.String(30), nullable=True)
    item_name = db.Column(db.String(160), nullable=True)
    scan_result = db.Column(db.String(30), nullable=False)  # found | not_found | invalid | created_item | added_to_invoice | stock_insufficient
    notes = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User")
    product = db.relationship("Product")
    invoice = db.relationship("Invoice")


class StockMovement(db.Model):
    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id = db.Column(
        db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invoice_id = db.Column(
        db.Integer, db.ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    movement_type = db.Column(db.String(30), nullable=False)
    quantity_change = db.Column(db.Numeric(12, 3), nullable=False)
    balance_after = db.Column(db.Numeric(12, 3), nullable=False)
    reference = db.Column(db.String(120), nullable=True)
    notes = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class Invoice(db.Model):
    __tablename__ = "invoices"
    __table_args__ = (
        db.UniqueConstraint("business_id", "invoice_number", name="uq_business_invoice_number"),
        db.Index("ix_invoices_biz_date", "business_id", "invoice_date"),
        db.Index("ix_invoices_biz_status", "business_id", "status"),
    )

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id = db.Column(
        db.Integer, db.ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_number = db.Column(db.String(64), nullable=False)
    invoice_date = db.Column(db.Date, nullable=False, default=date.today)
    due_date = db.Column(db.Date, nullable=False, default=date.today)
    status = db.Column(db.String(24), nullable=False, default="draft")
    template_name = db.Column(db.String(30), nullable=False, default="modern")
    currency = db.Column(db.String(10), nullable=False, default="INR")

    document_type = db.Column(db.String(24), nullable=False, default="invoice")
    parent_invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)
    accent_color = db.Column(db.String(16), nullable=False, default="#087FE5")
    stock_deducted = db.Column(db.Boolean, nullable=False, default=False)
    is_recurring = db.Column(db.Boolean, nullable=False, default=False)
    recurrence_interval = db.Column(db.String(20), nullable=True)
    next_recurrence_date = db.Column(db.Date, nullable=True)
    recurrence_active = db.Column(db.Boolean, nullable=False, default=False)

    seller_name = db.Column(db.String(160), nullable=False)
    seller_address = db.Column(db.Text, nullable=True)
    seller_state = db.Column(db.String(80), nullable=True)
    seller_email = db.Column(db.String(180), nullable=True)
    seller_phone = db.Column(db.String(40), nullable=True)
    seller_gstin = db.Column(db.String(20), nullable=True)
    seller_bank_instructions = db.Column(db.Text, nullable=True)

    customer_name = db.Column(db.String(140), nullable=False)
    customer_business_name = db.Column(db.String(160), nullable=True)
    customer_address = db.Column(db.Text, nullable=True)
    customer_phone = db.Column(db.String(40), nullable=True)
    customer_email = db.Column(db.String(180), nullable=True)
    customer_state = db.Column(db.String(80), nullable=True)
    customer_gstin = db.Column(db.String(20), nullable=True)

    is_gst_enabled = db.Column(db.Boolean, nullable=False, default=False)
    is_tax_verified = db.Column(db.Boolean, nullable=False, default=False)
    place_of_supply = db.Column(db.String(80), nullable=True)
    gst_supply_type = db.Column(db.String(24), nullable=False, default="non_gst")

    subtotal = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    discount_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    invoice_discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    taxable_value = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    cgst_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    sgst_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    igst_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tax_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    grand_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    amount_paid = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    balance_due = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))

    notes = db.Column(db.Text, nullable=True)
    payment_instructions = db.Column(db.Text, nullable=True)
    terms_conditions = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    items = db.relationship(
        "InvoiceItem", backref="invoice", lazy="select", order_by="InvoiceItem.sort_order", cascade="all, delete-orphan"
    )
    payments = db.relationship(
        "Payment", backref="invoice", lazy="select", order_by="Payment.payment_date.desc(), Payment.id.desc()", cascade="all, delete-orphan"
    )

    @property
    def is_issued_immutable(self) -> bool:
        return self.document_type != "proforma" and self.status in ("sent", "partially_paid", "paid")

    @property
    def is_overdue(self) -> bool:
        if self.document_type in ("proforma", "credit_note"):
            return False
        if self.status in ("paid", "cancelled", "draft"):
            return False
        return (
            self.due_date is not None
            and self.due_date < date.today()
            and Decimal(str(self.balance_due or 0)) > Decimal("0.00")
        )

    @property
    def effective_status(self) -> str:
        if self.is_overdue:
            return "overdue"
        return self.status

    @property
    def is_draft_document(self) -> bool:
        return self.status == "draft" or (self.is_gst_enabled and not self.is_tax_verified)

    @property
    def doc_type_label(self) -> str:
        labels = {
            "invoice": "Tax Invoice" if self.is_gst_enabled else "Invoice",
            "proforma": "Proforma Invoice",
            "credit_note": "Credit Note",
            "debit_note": "Debit Note",
        }
        return labels.get(self.document_type or "invoice", "Invoice")


class InvoiceItem(db.Model):
    __tablename__ = "invoice_items"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(
        db.Integer, db.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    product_code = db.Column(db.String(60), nullable=True)
    hsn_sac = db.Column(db.String(20), nullable=True)
    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Numeric(12, 3), nullable=False, default=Decimal("1.000"))
    unit_price = db.Column(db.Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    discount_percent = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    tax_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    cgst_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    sgst_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    igst_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    taxable_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    cgst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    sgst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    igst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tax_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    line_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))


class Quotation(db.Model):
    __tablename__ = "quotations"
    __table_args__ = (
        db.UniqueConstraint("business_id", "quotation_number", name="uq_business_quotation_number"),
    )

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id = db.Column(
        db.Integer, db.ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    quotation_number = db.Column(db.String(64), nullable=False)
    quotation_date = db.Column(db.Date, nullable=False, default=date.today)
    expiry_date = db.Column(db.Date, nullable=False, default=date.today)
    status = db.Column(db.String(24), nullable=False, default="draft")
    currency = db.Column(db.String(10), nullable=False, default="INR")
    accent_color = db.Column(db.String(16), nullable=False, default="#087FE5")
    converted_invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)

    seller_name = db.Column(db.String(160), nullable=False)
    seller_address = db.Column(db.Text, nullable=True)
    seller_state = db.Column(db.String(80), nullable=True)
    seller_email = db.Column(db.String(180), nullable=True)
    seller_phone = db.Column(db.String(40), nullable=True)
    seller_gstin = db.Column(db.String(20), nullable=True)

    customer_name = db.Column(db.String(140), nullable=False)
    customer_business_name = db.Column(db.String(160), nullable=True)
    customer_address = db.Column(db.Text, nullable=True)
    customer_phone = db.Column(db.String(40), nullable=True)
    customer_email = db.Column(db.String(180), nullable=True)
    customer_state = db.Column(db.String(80), nullable=True)
    customer_gstin = db.Column(db.String(20), nullable=True)

    is_gst_enabled = db.Column(db.Boolean, nullable=False, default=False)
    place_of_supply = db.Column(db.String(80), nullable=True)
    gst_supply_type = db.Column(db.String(24), nullable=False, default="non_gst")

    subtotal = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    discount_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    taxable_value = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    cgst_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    sgst_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    igst_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tax_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    grand_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))

    notes = db.Column(db.Text, nullable=True)
    terms_conditions = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    items = db.relationship(
        "QuotationItem", backref="quotation", lazy="select", order_by="QuotationItem.sort_order", cascade="all, delete-orphan"
    )

    @property
    def is_expired(self) -> bool:
        return self.status in ("draft", "sent") and self.expiry_date < date.today()

    @property
    def effective_status(self) -> str:
        if self.is_expired:
            return "expired"
        return self.status


class QuotationItem(db.Model):
    __tablename__ = "quotation_items"

    id = db.Column(db.Integer, primary_key=True)
    quotation_id = db.Column(
        db.Integer, db.ForeignKey("quotations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    product_code = db.Column(db.String(60), nullable=True)
    hsn_sac = db.Column(db.String(20), nullable=True)
    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Numeric(12, 3), nullable=False, default=Decimal("1.000"))
    unit_price = db.Column(db.Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    discount_percent = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    tax_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    cgst_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    sgst_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    igst_rate = db.Column(db.Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    taxable_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    cgst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    sgst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    igst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    tax_amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    line_total = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))


class Expense(db.Model):
    __tablename__ = "expenses"
    __table_args__ = (
        db.Index("ix_expenses_biz_date", "business_id", "expense_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title = db.Column(db.String(160), nullable=False)
    category = db.Column(db.String(80), nullable=False, default="Operations")
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    expense_date = db.Column(db.Date, nullable=False, default=date.today)
    payment_method = db.Column(db.String(50), nullable=False, default="Bank Transfer")
    description = db.Column(db.Text, nullable=True)
    receipt_filename = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class CustomerPortalToken(db.Model):
    __tablename__ = "customer_portal_tokens"

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id = db.Column(
        db.Integer, db.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    token_hash = db.Column(db.String(128), unique=True, nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    revoked_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    business = db.relationship("Business")
    customer = db.relationship("Customer")

    def is_valid(self) -> bool:
        return self.revoked_at is None and self.expires_at > utcnow()


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    __table_args__ = (
        db.Index("ix_audit_logs_biz_created", "business_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    entity_type = db.Column(db.String(40), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    action = db.Column(db.String(60), nullable=False)
    summary = db.Column(db.String(300), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class Payment(db.Model):
    __tablename__ = "payments"
    __table_args__ = (
        db.Index("ix_payments_biz_date", "business_id", "payment_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(
        db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invoice_id = db.Column(
        db.Integer, db.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    payment_date = db.Column(db.Date, nullable=False, default=date.today)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    method = db.Column(db.String(50), nullable=False, default="Bank Transfer")
    reference = db.Column(db.String(120), nullable=True)
    idempotency_key = db.Column(db.String(80), nullable=True, index=True)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class WebhookEventLog(db.Model):
    """Logs verified and failed payment webhook deliveries without storing card/UPI credentials."""
    __tablename__ = "webhook_event_logs"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.String(120), unique=True, nullable=True, index=True)
    provider = db.Column(db.String(40), nullable=False, default="generic")
    event_type = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(30), nullable=False)  # verified | rejected | failed | ignored
    detail = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    business_id = db.Column(db.Integer, db.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=True)
    notif_type = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    dedupe_key = db.Column(db.String(120), nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class SupportRequest(db.Model):
    __tablename__ = "support_requests"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    ticket_type = db.Column(db.String(30), nullable=False, default="support")  # support | feedback | bug | sales
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="open")
    admin_notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class SubscriptionPlan(db.Model):
    """Configurable INR pricing plans managed by authorized platform administrators."""
    __tablename__ = "subscription_plans"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)  # FREE | PRO | BUSINESS
    name = db.Column(db.String(60), nullable=False)
    tagline = db.Column(db.String(180), nullable=True)
    monthly_price_inr = db.Column(db.Numeric(10, 2), nullable=False, default=Decimal("0.00"))
    annual_price_inr = db.Column(db.Numeric(10, 2), nullable=False, default=Decimal("0.00"))
    invoice_limit = db.Column(db.Integer, nullable=False, default=15)  # 0 = unlimited
    features_summary = db.Column(db.Text, nullable=True)  # newline-separated features
    is_featured = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    @property
    def features_list(self) -> list[str]:
        return [line.strip() for line in (self.features_summary or "").splitlines() if line.strip()]

    @classmethod
    def ensure_defaults(cls):
        if cls.query.count() > 0:
            return
        defaults = [
            cls(
                code="FREE",
                name="Free",
                tagline="Ideal for freelancers and solo starters",
                monthly_price_inr=Decimal("0.00"),
                annual_price_inr=Decimal("0.00"),
                invoice_limit=15,
                features_summary="Basic invoice creation\nCustomer management\nStandard A4 PDF downloads\nGST & Non-GST billing",
                is_featured=False,
                sort_order=1,
            ),
            cls(
                code="PRO",
                name="Pro",
                tagline="Built for active shops and service providers",
                monthly_price_inr=Decimal("499.00"),
                annual_price_inr=Decimal("4990.00"),
                invoice_limit=250,
                features_summary="Higher invoice allowance (250+/profile)\nAll 5 A4 PDF templates + custom colors\nAdvanced sales & GST reports\nExpense management & CSV exports",
                is_featured=True,
                sort_order=2,
            ),
            cls(
                code="BUSINESS",
                name="Business",
                tagline="For agencies, teams, and multi-brand businesses",
                monthly_price_inr=Decimal("1499.00"),
                annual_price_inr=Decimal("14990.00"),
                invoice_limit=0,
                features_summary="Unlimited invoices\nMultiple business profiles\nInventory & stock management\nAdvanced analytics, portals & priority support",
                is_featured=False,
                sort_order=3,
            ),
        ]
        db.session.add_all(defaults)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()


class PlatformSubscription(db.Model):
    """Tracks platform-level subscription revenue separately from customer business invoices."""
    __tablename__ = "platform_subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_code = db.Column(db.String(20), nullable=False)
    billing_cycle = db.Column(db.String(20), nullable=False, default="monthly")
    amount_inr = db.Column(db.Numeric(10, 2), nullable=False, default=Decimal("0.00"))
    status = db.Column(db.String(24), nullable=False, default="demo")  # demo | active | cancelled
    payment_reference = db.Column(db.String(120), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class PlatformSetting(db.Model):
    __tablename__ = "platform_settings"

    id = db.Column(db.Integer, primary_key=True)
    demo_mode = db.Column(db.Boolean, nullable=False, default=True)
    allow_registration = db.Column(db.Boolean, nullable=False, default=True)
    free_invoice_limit = db.Column(db.Integer, nullable=False, default=15)
    pro_invoice_limit = db.Column(db.Integer, nullable=False, default=250)
    support_email = db.Column(db.String(180), nullable=False, default="deepgroupshq@gmail.com")
    announcement_banner = db.Column(db.String(300), nullable=True)
    last_backup_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    @classmethod
    def get_solo(cls):
        setting = cls.query.first()
        if not setting:
            setting = cls(demo_mode=True, allow_registration=True)
            db.session.add(setting)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                setting = cls.query.first() or setting
        return setting
