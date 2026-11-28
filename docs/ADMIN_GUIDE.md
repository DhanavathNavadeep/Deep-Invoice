# DEEP INVOICE — Administrator Guide

**Authorized Platform Administration (`/admin/`)**

## Access & Data Privacy Rules

- Only accounts with `role = 'admin'` can access `/admin/`, `/admin/backup`, `/admin/restore`, and pricing management endpoints. Non-admin users receive HTTP `403`.
- The Admin Panel displays **aggregate platform counts** and **user account metadata** only. Customer invoice contents, line items, and private financial figures are strictly isolated and never exposed in the Admin UI.
- Platform subscription revenue (`platform_subscriptions`) is tracked separately from customer invoice billing.

## Admin Capabilities

1. **User & Account Controls:** View registered/active users, switch user plans (`FREE`, `PRO`, `BUSINESS`), and suspend/reactivate accounts (admins cannot suspend themselves).
2. **Subscription Plan Pricing (INR):** Edit display name, monthly/annual INR pricing, invoice limits (`0` = unlimited), tagline, and feature lists directly from the **Subscription Plan Pricing Management** section. Changes immediately reflect on `/pricing` and `/`.
3. **Support, Feedback & Bug Tickets:** Filter incoming tickets by type (`support`, `feedback`, `bug`, `sales`), update status (`open`, `in_progress`, `resolved`), and post response notes visible on the user's ticket tracker.
4. **Platform Settings:** Toggle **Demo Mode**, toggle **Allow New Registrations**, set fallback limits, support email, and public announcement banner.
5. **Monitoring & Backups:**
   - Monitor `/health` JSON uptime status (`database: connected`, latency ms).
   - Inspect `WebhookEventLog` entries for verified, rejected, or failed payment gateway webhooks.
   - Download platform backups and restore verified local SQLite `.db` backups (for PostgreSQL production, use `pg_dump` / `pg_restore`).
