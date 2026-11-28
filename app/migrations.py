from sqlalchemy import inspect, text


PHASE2_AND_LAUNCH_COLUMNS = {
    "users": [
        ("phone", "VARCHAR(40) NULL"),
        ("firebase_uid", "VARCHAR(128) NULL"),
        ("auth_provider", "VARCHAR(32) NOT NULL DEFAULT 'password'"),
        ("notify_invoice_created", "BOOLEAN NOT NULL DEFAULT 1"),
        ("notify_payment_recorded", "BOOLEAN NOT NULL DEFAULT 1"),
        ("notify_overdue_alerts", "BOOLEAN NOT NULL DEFAULT 1"),
        ("notify_low_stock", "BOOLEAN NOT NULL DEFAULT 1"),
        ("onboarding_dismissed", "BOOLEAN NOT NULL DEFAULT 0"),
        ("referral_code", "VARCHAR(24) NULL"),
        ("referred_by_code", "VARCHAR(24) NULL"),
    ],
    "businesses": [
        ("accent_color", "VARCHAR(16) NOT NULL DEFAULT '#087FE5'"),
        ("date_format", "VARCHAR(24) NOT NULL DEFAULT '%d %b %Y'"),
        ("quotation_prefix_format", "VARCHAR(60) NOT NULL DEFAULT 'QT-{YYYY}-{SEQ}'"),
        ("next_quotation_seq", "INTEGER NOT NULL DEFAULT 1"),
        ("allow_overselling", "BOOLEAN NOT NULL DEFAULT 0"),
        ("auto_send_email", "BOOLEAN NOT NULL DEFAULT 0"),
        ("auto_send_whatsapp", "BOOLEAN NOT NULL DEFAULT 0"),
        ("auto_send_sms", "BOOLEAN NOT NULL DEFAULT 0"),
    ],
    "products": [
        ("item_type", "VARCHAR(20) NOT NULL DEFAULT 'product'"),
        ("barcode_number", "VARCHAR(64) NULL"),
        ("barcode_format", "VARCHAR(24) NULL"),
        ("qr_identifier", "VARCHAR(80) NULL"),
        ("unit_of_measurement", "VARCHAR(32) NOT NULL DEFAULT 'pcs'"),
        ("image_filename", "VARCHAR(255) NULL"),
        ("purchase_price", "NUMERIC(12,2) NOT NULL DEFAULT 0.00"),
        ("track_inventory", "BOOLEAN NOT NULL DEFAULT 0"),
        ("stock_quantity", "NUMERIC(12,3) NOT NULL DEFAULT 0.000"),
        ("low_stock_threshold", "NUMERIC(12,3) NOT NULL DEFAULT 5.000"),
    ],
    "invoices": [
        ("document_type", "VARCHAR(24) NOT NULL DEFAULT 'invoice'"),
        ("parent_invoice_id", "INTEGER NULL"),
        ("accent_color", "VARCHAR(16) NOT NULL DEFAULT '#087FE5'"),
        ("stock_deducted", "BOOLEAN NOT NULL DEFAULT 0"),
        ("is_recurring", "BOOLEAN NOT NULL DEFAULT 0"),
        ("recurrence_interval", "VARCHAR(20) NULL"),
        ("next_recurrence_date", "DATE NULL"),
        ("recurrence_active", "BOOLEAN NOT NULL DEFAULT 0"),
    ],
    "payments": [
        ("idempotency_key", "VARCHAR(80) NULL"),
    ],
    "support_requests": [
        ("ticket_type", "VARCHAR(30) NOT NULL DEFAULT 'support'"),
    ],
    "platform_settings": [
        ("last_backup_at", "TIMESTAMP NULL"),
    ],
}

INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS ix_invoices_biz_date ON invoices (business_id, invoice_date)",
    "CREATE INDEX IF NOT EXISTS ix_invoices_biz_status ON invoices (business_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_payments_biz_date ON payments (business_id, payment_date)",
    "CREATE INDEX IF NOT EXISTS ix_expenses_biz_date ON expenses (business_id, expense_date)",
    "CREATE INDEX IF NOT EXISTS ix_audit_logs_biz_created ON audit_logs (business_id, created_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code ON users (referral_code)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone ON users (phone)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_firebase_uid ON users (firebase_uid)",
    "CREATE INDEX IF NOT EXISTS ix_products_biz_barcode ON products (business_id, barcode_number)",
    "CREATE INDEX IF NOT EXISTS ix_products_biz_qr ON products (business_id, qr_identifier)",
    "CREATE INDEX IF NOT EXISTS ix_scan_history_biz_created ON scan_history (business_id, created_at)",
]


def ensure_phase2_schema(db) -> None:
    """Safely create new tables, add missing columns, and create performance indexes without deleting data."""
    db.create_all()
    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())

    with db.engine.begin() as conn:
        for table_name, cols in PHASE2_AND_LAUNCH_COLUMNS.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_def in cols:
                if col_name not in existing_cols:
                    if db.engine.dialect.name == "postgresql" and "BOOLEAN" in col_def:
                        pg_def = col_def.replace("DEFAULT 1", "DEFAULT TRUE").replace("DEFAULT 0", "DEFAULT FALSE")
                        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {pg_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))

        for idx_sql in INDEX_STATEMENTS:
            try:
                with conn.begin_nested():
                    conn.execute(text(idx_sql))
            except Exception:
                pass

        if "platform_settings" in existing_tables:
            try:
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "UPDATE platform_settings SET support_email = 'deepgroupshq@gmail.com' "
                            "WHERE support_email IN ('support@deepinvoice.in', 'support@deepgroups.local') "
                            "OR support_email IS NULL OR TRIM(support_email) = ''"
                        )
                    )
            except Exception:
                pass
