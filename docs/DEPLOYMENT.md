# DEEP INVOICE — Production Deployment, Domain & Recovery Guide

**Product:** DEEP INVOICE  
**Developed by:** DEEP TECHNOLOGIES (`DEEP GROUPS`)  
**Target Domain:** `deepinvoice.in`

---

## 1. Hosting Architecture & Trade-Offs

DEEP INVOICE uses **Python Flask + Gunicorn** with **PostgreSQL** in production and **SQLite** for local development.

- **Important Storage Warning:** Free-tier PaaS dynos/containers (such as Render Free or Vercel serverless) typically use ephemeral filesystems and may sleep on inactivity. For commercial production:
  - Always attach a managed **PostgreSQL** database (`DATABASE_URL`).
  - Attach persistent object/volume storage for uploaded business logos (`app/static/uploads/`) and expense receipts (`instance/receipts/`), or migrate uploads to S3-compatible storage if scaling horizontally.
  - Note: Vercel is primarily serverless and does not support persistent local SQLite or long-lived local disk uploads cleanly; **Render** (`render.yaml`) or **Railway** (`railway.json`) with managed PostgreSQL is recommended.

---

## 2. Environment Variables (`.env`)

Configure these variables in your hosting dashboard before launching:

| Variable | Example / Value | Notes |
| --- | --- | --- |
| `FLASK_ENV` | `production` | Disables debug mode |
| `SECRET_KEY` | 64-char random hex | Required for session & CSRF signing |
| `DATABASE_URL` | `postgresql://user:pass@host:5432/deep_invoice` | Managed PostgreSQL URI |
| `SESSION_COOKIE_SECURE` | `true` | Requires HTTPS |
| `FORCE_HTTPS` | `true` | Enforces 301 HTTP → HTTPS redirect & HSTS |
| `PRIMARY_DOMAIN` | `deepinvoice.in` | Canonical domain metadata |
| `PAYMENT_WEBHOOK_SECRET` | strong secret | Optional; required only for `/webhooks/payment` |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD` | SMTP credentials | Optional outbound invoice/reset emails |

---

## 3. Deploying on Render or Railway

### Render (`render.yaml`)
1. Push repository to GitHub/GitLab.
2. Create a new **Blueprint** on Render pointing to the repo (`render.yaml` configures web service + PostgreSQL + `/health` probe).
3. Review paid database/disk pricing before provisioning production resources.

### Railway (`railway.json`)
1. Connect repository in Railway and provision a **PostgreSQL** plugin.
2. Set `SECRET_KEY`, `SESSION_COOKIE_SECURE=true`, `FORCE_HTTPS=true`, and link `DATABASE_URL`.
3. Railway uses `gunicorn -c gunicorn.conf.py app:app` and monitors `/health`.

### Vercel (`vercel.json` + `api/index.py`)
1. Import `https://github.com/DhanavathNavadeep/deep-invoice.git` at `https://vercel.com/new` (or run `npx vercel login && npx vercel --prod`).
2. `vercel.json` routes all requests to `api/index.py`, and `app/config.py` automatically uses `/tmp/deep_invoice` for writable paths on serverless.
3. Set `SECRET_KEY` and an external PostgreSQL `DATABASE_URL` in Vercel Environment Variables for persistent data across cold starts.

### Firebase Analytics & Authorized Domains (`deep-invoice-2a841`)
1. Client-side Firebase Web SDK (`13.4.0`) + Google Analytics (`G-51YCQCC0WQ`) are loaded automatically across public and dashboard templates (`app/templates/partials/firebase_analytics.html`), tracking billing events (`welcome_next_click`, `login_attempt`, `sign_up_attempt`, `invoice_saved`, `pdf_downloaded`, `whatsapp_shared`, `sms_shared`, `qr_barcode_scanned`).
2. Optionally override values with `FIREBASE_API_KEY`, `FIREBASE_PROJECT_ID`, `FIREBASE_MEASUREMENT_ID`, etc.
3. After deploying to Vercel, add your `*.vercel.app` and `deepinvoice.in` domains in Firebase Console if enabling Firebase Authentication later.

---

## 4. Custom Domain, DNS & SSL (`deepinvoice.in`)

1. Check availability of `deepinvoice.in` through an accredited `.in` registrar (NIXI registrar) before registering.
2. Add `deepinvoice.in` and `www.deepinvoice.in` as Custom Domains in Render/Railway.
3. Configure DNS at your registrar:
   - `CNAME` for `www` → your hosting provider target hostname
   - `A` / `ALIAS` / `ANAME` for apex `@` → provider apex IP/target
4. Wait for automatic **Let's Encrypt TLS/SSL** provisioning, then confirm `FORCE_HTTPS=true` and `SESSION_COOKIE_SECURE=true` are active.

---

## 5. Database Migrations, Backup & Recovery

- **Non-Destructive Startup Migration:** `app/migrations.py` (`ensure_phase2_schema`) automatically creates missing tables, adds missing columns, and builds indexes without deleting existing rows.
- **PostgreSQL Backup:**
  ```bash
  pg_dump "$DATABASE_URL" -Fc -f deep_invoice_$(date +%Y%m%d).dump
  ```
- **PostgreSQL Restore:**
  ```bash
  pg_restore --clean --if-exists -d "$DATABASE_URL" deep_invoice_YYYYMMDD.dump
  ```
- **Local SQLite Backup / Restore:**
  - CLI: `flask --app app backup-db`
  - Admin UI: `/admin/` → **Backup & Restore** (automatically creates a pre-restore safety copy before replacing the local `.db` file).
- **Per-Business JSON Export:** Available to every business owner at `/settings/backup`.
