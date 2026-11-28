-- DEEP INVOICE Database Schema (Phase 2 — SQLite / PostgreSQL compatible reference)
-- Powered by DEEP GROUPS

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(180) NOT NULL UNIQUE,
    phone VARCHAR(40) NULL UNIQUE,
    firebase_uid VARCHAR(128) NULL UNIQUE,
    auth_provider VARCHAR(32) NOT NULL DEFAULT 'password',
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'user',
    plan VARCHAR(20) NOT NULL DEFAULT 'FREE',
    is_active BOOLEAN NOT NULL DEFAULT 1,
    active_business_id INTEGER NULL,
    notify_invoice_created BOOLEAN NOT NULL DEFAULT 1,
    notify_payment_recorded BOOLEAN NOT NULL DEFAULT 1,
    notify_overdue_alerts BOOLEAN NOT NULL DEFAULT 1,
    notify_low_stock BOOLEAN NOT NULL DEFAULT 1,
    onboarding_dismissed BOOLEAN NOT NULL DEFAULT 0,
    referral_code VARCHAR(24) NULL UNIQUE,
    referred_by_code VARCHAR(24) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login_at TIMESTAMP NULL
);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(128) NOT NULL UNIQUE,
    expires_at TIMESTAMP NOT NULL,
    used_at TIMESTAMP NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS businesses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(160) NOT NULL,
    logo_filename VARCHAR(255) NULL,
    address TEXT NULL,
    state VARCHAR(80) NULL,
    email VARCHAR(180) NULL,
    phone VARCHAR(40) NULL,
    website VARCHAR(200) NULL,
    gstin VARCHAR(20) NULL,
    bank_instructions TEXT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'INR',
    invoice_prefix_format VARCHAR(60) NOT NULL DEFAULT 'INV-{YYYY}-{SEQ}',
    next_invoice_seq INTEGER NOT NULL DEFAULT 1,
    default_tax_rate NUMERIC(5,2) NOT NULL DEFAULT 18.00,
    default_gst_enabled BOOLEAN NOT NULL DEFAULT 0,
    default_payment_terms VARCHAR(60) NOT NULL DEFAULT 'Net 14',
    default_notes TEXT NULL,
    default_terms TEXT NULL,
    default_template VARCHAR(30) NOT NULL DEFAULT 'modern',
    accent_color VARCHAR(16) NOT NULL DEFAULT '#087FE5',
    date_format VARCHAR(24) NOT NULL DEFAULT '%d %b %Y',
    quotation_prefix_format VARCHAR(60) NOT NULL DEFAULT 'QT-{YYYY}-{SEQ}',
    next_quotation_seq INTEGER NOT NULL DEFAULT 1,
    allow_overselling BOOLEAN NOT NULL DEFAULT 0,
    auto_send_email BOOLEAN NOT NULL DEFAULT 0,
    auto_send_whatsapp BOOLEAN NOT NULL DEFAULT 0,
    auto_send_sms BOOLEAN NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name VARCHAR(140) NOT NULL,
    business_name VARCHAR(160) NULL,
    phone VARCHAR(40) NULL,
    email VARCHAR(180) NULL,
    billing_address TEXT NULL,
    state VARCHAR(80) NULL,
    gstin VARCHAR(20) NULL,
    notes TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    item_type VARCHAR(20) NOT NULL DEFAULT 'product',
    name VARCHAR(160) NOT NULL,
    description TEXT NULL,
    product_code VARCHAR(60) NULL,
    barcode_number VARCHAR(64) NULL,
    barcode_format VARCHAR(24) NULL,
    qr_identifier VARCHAR(80) NULL,
    hsn_sac VARCHAR(20) NULL,
    unit_price NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    tax_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    category VARCHAR(80) NULL,
    unit_of_measurement VARCHAR(32) NOT NULL DEFAULT 'pcs',
    image_filename VARCHAR(255) NULL,
    purchase_price NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    track_inventory BOOLEAN NOT NULL DEFAULT 0,
    stock_quantity NUMERIC(12,3) NOT NULL DEFAULT 0.000,
    low_stock_threshold NUMERIC(12,3) NOT NULL DEFAULT 5.000,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS scan_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
    product_id INTEGER NULL REFERENCES products(id) ON DELETE SET NULL,
    invoice_id INTEGER NULL REFERENCES invoices(id) ON DELETE SET NULL,
    scanned_code VARCHAR(120) NOT NULL,
    scan_mode VARCHAR(30) NOT NULL DEFAULT 'product_qr',
    detected_format VARCHAR(30) NULL,
    item_name VARCHAR(160) NULL,
    scan_result VARCHAR(30) NOT NULL,
    notes VARCHAR(255) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    customer_id INTEGER NULL REFERENCES customers(id) ON DELETE SET NULL,
    invoice_number VARCHAR(64) NOT NULL,
    invoice_date DATE NOT NULL,
    due_date DATE NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'draft',
    template_name VARCHAR(30) NOT NULL DEFAULT 'modern',
    currency VARCHAR(10) NOT NULL DEFAULT 'INR',
    document_type VARCHAR(24) NOT NULL DEFAULT 'invoice',
    parent_invoice_id INTEGER NULL REFERENCES invoices(id) ON DELETE SET NULL,
    accent_color VARCHAR(16) NOT NULL DEFAULT '#2563EB',
    stock_deducted BOOLEAN NOT NULL DEFAULT 0,
    is_recurring BOOLEAN NOT NULL DEFAULT 0,
    recurrence_interval VARCHAR(20) NULL,
    next_recurrence_date DATE NULL,
    recurrence_active BOOLEAN NOT NULL DEFAULT 0,
    seller_name VARCHAR(160) NOT NULL,
    seller_address TEXT NULL,
    seller_state VARCHAR(80) NULL,
    seller_email VARCHAR(180) NULL,
    seller_phone VARCHAR(40) NULL,
    seller_gstin VARCHAR(20) NULL,
    seller_bank_instructions TEXT NULL,
    customer_name VARCHAR(140) NOT NULL,
    customer_business_name VARCHAR(160) NULL,
    customer_address TEXT NULL,
    customer_phone VARCHAR(40) NULL,
    customer_email VARCHAR(180) NULL,
    customer_state VARCHAR(80) NULL,
    customer_gstin VARCHAR(20) NULL,
    is_gst_enabled BOOLEAN NOT NULL DEFAULT 0,
    is_tax_verified BOOLEAN NOT NULL DEFAULT 0,
    place_of_supply VARCHAR(80) NULL,
    gst_supply_type VARCHAR(24) NOT NULL DEFAULT 'non_gst',
    subtotal NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    discount_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    invoice_discount_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    taxable_value NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    cgst_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    sgst_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    igst_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    tax_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    grand_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    amount_paid NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    balance_due NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    notes TEXT NULL,
    payment_instructions TEXT NULL,
    terms_conditions TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, invoice_number)
);

CREATE TABLE IF NOT EXISTS invoice_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    product_id INTEGER NULL REFERENCES products(id) ON DELETE SET NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    product_code VARCHAR(60) NULL,
    hsn_sac VARCHAR(20) NULL,
    description VARCHAR(500) NOT NULL,
    quantity NUMERIC(12,3) NOT NULL DEFAULT 1.000,
    unit_price NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    discount_percent NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    tax_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    cgst_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    sgst_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    igst_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    discount_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    taxable_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    cgst_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    sgst_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    igst_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    tax_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    line_total NUMERIC(14,2) NOT NULL DEFAULT 0.00
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    invoice_id INTEGER NULL REFERENCES invoices(id) ON DELETE SET NULL,
    movement_type VARCHAR(30) NOT NULL,
    quantity_change NUMERIC(12,3) NOT NULL,
    balance_after NUMERIC(12,3) NOT NULL,
    reference VARCHAR(120) NULL,
    notes VARCHAR(300) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS quotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    customer_id INTEGER NULL REFERENCES customers(id) ON DELETE SET NULL,
    quotation_number VARCHAR(64) NOT NULL,
    quotation_date DATE NOT NULL,
    expiry_date DATE NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'draft',
    currency VARCHAR(10) NOT NULL DEFAULT 'INR',
    accent_color VARCHAR(16) NOT NULL DEFAULT '#2563EB',
    converted_invoice_id INTEGER NULL REFERENCES invoices(id) ON DELETE SET NULL,
    seller_name VARCHAR(160) NOT NULL,
    seller_address TEXT NULL,
    seller_state VARCHAR(80) NULL,
    seller_email VARCHAR(180) NULL,
    seller_phone VARCHAR(40) NULL,
    seller_gstin VARCHAR(20) NULL,
    customer_name VARCHAR(140) NOT NULL,
    customer_business_name VARCHAR(160) NULL,
    customer_address TEXT NULL,
    customer_phone VARCHAR(40) NULL,
    customer_email VARCHAR(180) NULL,
    customer_state VARCHAR(80) NULL,
    customer_gstin VARCHAR(20) NULL,
    is_gst_enabled BOOLEAN NOT NULL DEFAULT 0,
    place_of_supply VARCHAR(80) NULL,
    gst_supply_type VARCHAR(24) NOT NULL DEFAULT 'non_gst',
    subtotal NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    discount_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    taxable_value NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    cgst_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    sgst_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    igst_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    tax_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    grand_total NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    notes TEXT NULL,
    terms_conditions TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(business_id, quotation_number)
);

CREATE TABLE IF NOT EXISTS quotation_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quotation_id INTEGER NOT NULL REFERENCES quotations(id) ON DELETE CASCADE,
    product_id INTEGER NULL REFERENCES products(id) ON DELETE SET NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    product_code VARCHAR(60) NULL,
    hsn_sac VARCHAR(20) NULL,
    description VARCHAR(500) NOT NULL,
    quantity NUMERIC(12,3) NOT NULL DEFAULT 1.000,
    unit_price NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    discount_percent NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    tax_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    cgst_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    sgst_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    igst_rate NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    discount_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    taxable_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    cgst_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    sgst_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    igst_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    tax_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    line_total NUMERIC(14,2) NOT NULL DEFAULT 0.00
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    title VARCHAR(160) NOT NULL,
    category VARCHAR(80) NOT NULL DEFAULT 'Operations',
    amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    expense_date DATE NOT NULL,
    payment_method VARCHAR(50) NOT NULL DEFAULT 'Bank Transfer',
    description TEXT NULL,
    receipt_filename VARCHAR(255) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_portal_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
    token_hash VARCHAR(128) NOT NULL UNIQUE,
    expires_at TIMESTAMP NOT NULL,
    revoked_at TIMESTAMP NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NULL REFERENCES businesses(id) ON DELETE CASCADE,
    user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
    entity_type VARCHAR(40) NOT NULL,
    entity_id INTEGER NULL,
    action VARCHAR(60) NOT NULL,
    summary VARCHAR(300) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    payment_date DATE NOT NULL,
    amount NUMERIC(14,2) NOT NULL,
    method VARCHAR(50) NOT NULL DEFAULT 'Bank Transfer',
    reference VARCHAR(120) NULL,
    idempotency_key VARCHAR(80) NULL,
    notes TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS webhook_event_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id VARCHAR(120) NULL UNIQUE,
    provider VARCHAR(40) NOT NULL DEFAULT 'generic',
    event_type VARCHAR(80) NOT NULL,
    status VARCHAR(30) NOT NULL,
    detail VARCHAR(300) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS subscription_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL UNIQUE,
    name VARCHAR(60) NOT NULL,
    tagline VARCHAR(180) NULL,
    monthly_price_inr NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    annual_price_inr NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    invoice_limit INTEGER NOT NULL DEFAULT 15,
    features_summary TEXT NULL,
    is_featured BOOLEAN NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS platform_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan_code VARCHAR(20) NOT NULL,
    billing_cycle VARCHAR(20) NOT NULL DEFAULT 'monthly',
    amount_inr NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    status VARCHAR(24) NOT NULL DEFAULT 'demo',
    payment_reference VARCHAR(120) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    business_id INTEGER NULL REFERENCES businesses(id) ON DELETE CASCADE,
    invoice_id INTEGER NULL REFERENCES invoices(id) ON DELETE CASCADE,
    notif_type VARCHAR(40) NOT NULL,
    title VARCHAR(160) NOT NULL,
    message TEXT NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT 0,
    dedupe_key VARCHAR(120) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS support_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
    ticket_type VARCHAR(30) NOT NULL DEFAULT 'support',
    name VARCHAR(120) NOT NULL,
    email VARCHAR(180) NOT NULL,
    subject VARCHAR(200) NOT NULL,
    message TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'open',
    admin_notes TEXT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS platform_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    demo_mode BOOLEAN NOT NULL DEFAULT 1,
    allow_registration BOOLEAN NOT NULL DEFAULT 1,
    free_invoice_limit INTEGER NOT NULL DEFAULT 15,
    pro_invoice_limit INTEGER NOT NULL DEFAULT 250,
    support_email VARCHAR(180) NOT NULL DEFAULT 'support@deepinvoice.in',
    announcement_banner VARCHAR(300) NULL,
    last_backup_at TIMESTAMP NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
