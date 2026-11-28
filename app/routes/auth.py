import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import or_

from app.extensions import db, limiter
from app.models import Business, PasswordResetToken, PlatformSetting, User, utcnow
from app.utils.audit import log_audit
from app.utils.firebase_auth import normalize_phone_e164, verify_firebase_id_token
from app.utils.notifications import create_notification, send_optional_email
from app.utils.validators import clean_str, is_valid_email


auth_bp = Blueprint("auth", __name__)


def _is_safe_next_url(target: str) -> bool:
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/")


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("12 per minute")
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    platform = PlatformSetting.get_solo()
    if request.method == "POST":
        if not platform.allow_registration:
            flash("New user registration is currently paused by the platform administrator.", "warning")
            return render_template("auth/register.html", ref_code=clean_str(request.args.get("ref"), 24).upper())

        full_name = clean_str(request.form.get("full_name"), 120)
        business_name = clean_str(request.form.get("business_name"), 160)
        email = clean_str(request.form.get("email"), 180).lower()
        raw_phone = clean_str(request.form.get("phone"), 40)
        phone_norm = normalize_phone_e164(raw_phone) if raw_phone else ""
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""
        currency = clean_str(request.form.get("currency") or "INR", 10).upper()
        if currency not in ("INR", "USD", "EUR", "GBP"):
            currency = "INR"
        ref_in = clean_str(request.form.get("referral_code") or request.args.get("ref"), 24).upper()

        errors = []
        if len(full_name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if len(business_name) < 2:
            errors.append("Business name must be at least 2 characters.")
        if not is_valid_email(email):
            errors.append("Please enter a valid email address.")
        if raw_phone and not phone_norm:
            errors.append("Please enter a valid mobile phone number (8-15 digits, optional +country code).")
        if len(password) < 8:
            errors.append("Password must be at least 8 characters long.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if User.query.filter_by(email=email).first():
            errors.append("An account with this email already exists.")
        if phone_norm and User.query.filter_by(phone=phone_norm).first():
            errors.append("An account with this mobile phone number already exists.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("auth/register.html", ref_code=ref_in)

        my_ref_code = "DEEP" + secrets.token_hex(3).upper()
        while User.query.filter_by(referral_code=my_ref_code).first():
            my_ref_code = "DEEP" + secrets.token_hex(3).upper()

        valid_referrer = ref_in if (ref_in and User.query.filter_by(referral_code=ref_in).first()) else None

        user = User(
            full_name=full_name,
            email=email,
            phone=phone_norm or None,
            auth_provider="password",
            role="user",
            plan="FREE",
            is_active_account=True,
            referral_code=my_ref_code,
            referred_by_code=valid_referrer,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()

        biz = Business(
            owner_id=user.id,
            name=business_name,
            email=email,
            currency=currency,
            default_notes="Thank you for your business.",
            default_terms="Payment is due within the specified payment terms.",
        )
        db.session.add(biz)
        db.session.flush()

        user.active_business_id = biz.id
        create_notification(
            user_id=user.id,
            business_id=biz.id,
            notif_type="system",
            title="Welcome to DEEP INVOICE",
            message=f"Your business workspace '{biz.name}' is ready. Create your first invoice or configure GST settings anytime.",
        )
        db.session.commit()

        login_user(user)
        flash(f"Welcome to DEEP INVOICE, {user.full_name}! Your business '{biz.name}' has been created.", "success")
        return redirect(url_for("dashboard.index"))

    return render_template("auth/register.html", ref_code=clean_str(request.args.get("ref"), 24).upper())


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("15 per minute")
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    if request.method == "POST":
        identifier = clean_str(request.form.get("email") or request.form.get("identifier"), 180)
        password = request.form.get("password") or ""
        remember = bool(request.form.get("remember"))

        ident_lower = identifier.lower()
        phone_norm = normalize_phone_e164(identifier) if ("@" not in identifier) else ""
        if phone_norm:
            user = User.query.filter(or_(User.phone == phone_norm, User.email == ident_lower)).first()
        else:
            user = User.query.filter_by(email=ident_lower).first()
        if not user or not user.check_password(password):
            flash("Invalid email or password (or mobile number).", "danger")
            return render_template("auth/login.html")

        if not user.is_active:
            flash("Your account has been deactivated. Contact DEEP GROUPS support.", "danger")
            return render_template("auth/login.html")

        user.last_login_at = utcnow()
        user.get_active_business()
        db.session.commit()

        login_user(user, remember=remember)
        next_url = request.args.get("next", "")
        if _is_safe_next_url(next_url):
            return redirect(next_url)
        flash("Signed in successfully.", "success")
        return redirect(url_for("dashboard.index"))

    return render_template("auth/login.html")


@auth_bp.route("/auth/firebase", methods=["POST"])
@limiter.limit("20 per minute")
def firebase_login():
    """Verify Firebase Google Sign-In or Mobile Phone OTP ID token and sign user in."""
    data = request.get_json(silent=True) or {}
    raw_token = data.get("id_token") or ""
    try:
        claims = verify_firebase_id_token(raw_token)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 401

    uid = claims["uid"]
    provider = claims["provider"]
    fb_email = claims["email"]
    fb_phone = claims["phone_number"]
    display_name = clean_str(claims["name"], 120)

    user = User.query.filter_by(firebase_uid=uid).first()
    if not user and fb_email and (claims["email_verified"] or provider == "google.com"):
        user = User.query.filter_by(email=fb_email).first()
    if not user and fb_phone:
        user = User.query.filter_by(phone=fb_phone).first()

    if user:
        if not user.is_active:
            return jsonify({"ok": False, "error": "Your account has been deactivated. Contact DEEP GROUPS support."}), 403
        if not user.firebase_uid:
            user.firebase_uid = uid
        if fb_phone and not user.phone and not User.query.filter(User.phone == fb_phone, User.id != user.id).first():
            user.phone = fb_phone
        user.last_login_at = utcnow()
        user.get_active_business()
        log_audit(
            entity_type="auth",
            action="firebase_login",
            summary=f"Signed in via Firebase ({provider})",
            business_id=user.active_business_id,
            user_id=user.id,
        )
        db.session.commit()
        login_user(user, remember=True)
        return jsonify({"ok": True, "provider": provider, "redirect": url_for("dashboard.index")})

    # Auto-provision workspace on first Google or Phone OTP login when registration is open
    platform = PlatformSetting.get_solo()
    if not platform.allow_registration:
        return jsonify({"ok": False, "error": "New user registration is currently paused by the platform administrator."}), 403

    if fb_email:
        account_email = fb_email
    elif fb_phone:
        digits = "".join(ch for ch in fb_phone if ch.isdigit())
        account_email = f"{digits}@phone.deepinvoice.local"
        if User.query.filter_by(email=account_email).first():
            account_email = f"{digits}.{secrets.token_hex(3)}@phone.deepinvoice.local"
    else:
        return jsonify({"ok": False, "error": "Google or Phone identity could not be verified from token."}), 400

    resolved_name = display_name or (fb_email.split("@")[0].title() if fb_email else f"Mobile User {fb_phone[-4:]}")
    biz_name = f"{resolved_name}'s Business"[:160]

    my_ref_code = "DEEP" + secrets.token_hex(3).upper()
    while User.query.filter_by(referral_code=my_ref_code).first():
        my_ref_code = "DEEP" + secrets.token_hex(3).upper()

    provider_label = "google" if "google" in provider else ("phone" if "phone" in provider else "firebase")
    user = User(
        full_name=resolved_name,
        email=account_email,
        phone=fb_phone or None,
        firebase_uid=uid,
        auth_provider=provider_label,
        role="user",
        plan="FREE",
        is_active_account=True,
        referral_code=my_ref_code,
        last_login_at=utcnow(),
    )
    # Random high-entropy password hash for OAuth/OTP accounts (can later set password via reset)
    user.set_password(secrets.token_urlsafe(32))
    db.session.add(user)
    db.session.flush()

    biz = Business(
        owner_id=user.id,
        name=biz_name,
        email=fb_email or None,
        phone=fb_phone or None,
        currency="INR",
        default_notes="Thank you for your business.",
        default_terms="Payment is due within the specified payment terms.",
    )
    db.session.add(biz)
    db.session.flush()
    user.active_business_id = biz.id

    create_notification(
        user_id=user.id,
        business_id=biz.id,
        notif_type="system",
        title="Welcome to DEEP INVOICE",
        message=f"Your business workspace '{biz.name}' is ready via {provider_label.title()} Sign-In.",
    )
    log_audit(
        entity_type="auth",
        action=f"firebase_register_{provider_label}",
        summary=f"Created workspace via Firebase {provider_label}",
        business_id=biz.id,
        user_id=user.id,
    )
    db.session.commit()
    login_user(user, remember=True)
    return jsonify({"ok": True, "provider": provider_label, "redirect": url_for("dashboard.index")})


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("public.landing"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def forgot_password():
    local_reset_url = None
    if request.method == "POST":
        email = clean_str(request.form.get("email"), 180).lower()
        user = User.query.filter_by(email=email).first()

        if user and user.is_active:
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            reset_entry = PasswordResetToken(
                user_id=user.id,
                token_hash=token_hash,
                expires_at=utcnow() + timedelta(hours=1),
            )
            db.session.add(reset_entry)
            db.session.commit()

            reset_url = url_for("auth.reset_password", token=raw_token, _external=True)
            sent, _ = send_optional_email(
                user.email,
                "DEEP INVOICE Password Reset Request",
                f"Use this link within 1 hour to reset your DEEP INVOICE password:\n\n{reset_url}\n",
            )
            if not sent and (current_app.debug or current_app.testing or not current_app.config.get("MAIL_SERVER")):
                local_reset_url = reset_url

        flash(
            "If an account matches that email, password reset instructions have been prepared.",
            "info",
        )
    return render_template("auth/forgot_password.html", local_reset_url=local_reset_url)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def reset_password(token: str):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    entry = PasswordResetToken.query.filter_by(token_hash=token_hash).first()
    if not entry or not entry.is_valid():
        flash("This password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""
        if len(password) < 8:
            flash("Password must be at least 8 characters long.", "danger")
            return render_template("auth/reset_password.html", token=token)
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/reset_password.html", token=token)

        user = entry.user
        user.set_password(password)
        entry.used_at = utcnow()
        db.session.commit()
        flash("Your password has been reset. You can now sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/reset_password.html", token=token)
