from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask_login import current_user
from app.extensions import db, limiter
from app.models import SubscriptionPlan, SupportRequest
from app.utils.validators import clean_str, is_valid_email


public_bp = Blueprint("public", __name__)


def _active_plans():
    SubscriptionPlan.ensure_defaults()
    return SubscriptionPlan.query.filter_by(is_active=True).order_by(SubscriptionPlan.sort_order.asc()).all()


@public_bp.route("/")
def landing():
    return render_template("public/landing.html", plans=_active_plans())


@public_bp.route("/about")
def about():
    return render_template("public/about.html")


@public_bp.route("/features")
def features():
    return render_template("public/features.html")


@public_bp.route("/pricing")
def pricing():
    return render_template("public/pricing.html", plans=_active_plans())


@public_bp.route("/help")
def help_docs():
    return render_template("public/help.html")


@public_bp.route("/contact")
def contact():
    return render_template("public/contact.html")


@public_bp.route("/privacy")
def privacy():
    return render_template("public/privacy.html")


@public_bp.route("/terms")
def terms():
    return render_template("public/terms.html")


@public_bp.route("/cookies")
def cookies_policy():
    return render_template("public/cookies.html")


@public_bp.route("/refund-policy")
def refund_policy():
    return render_template("public/refund_policy.html")


@public_bp.route("/data-protection")
def data_protection():
    return render_template("public/data_protection.html")


@public_bp.route("/robots.txt")
def robots_txt():
    sitemap_url = url_for("public.sitemap_xml", _external=True)
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /dashboard\n"
        "Disallow: /invoices\n"
        "Disallow: /customers\n"
        "Disallow: /portal\n"
        "Disallow: /admin\n"
        f"Sitemap: {sitemap_url}\n"
    )
    return Response(body, mimetype="text/plain")


@public_bp.route("/sitemap.xml")
def sitemap_xml():
    endpoints = [
        "public.landing",
        "public.features",
        "public.pricing",
        "public.about",
        "public.help_docs",
        "public.support",
        "public.contact",
        "public.privacy",
        "public.terms",
        "public.cookies_policy",
        "public.refund_policy",
        "public.data_protection",
        "auth.login",
        "auth.register",
    ]
    urls = [url_for(ep, _external=True) for ep in endpoints]
    xml_items = "\n".join(f"  <url><loc>{u}</loc></url>" for u in urls)
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{xml_items}\n</urlset>'
    return Response(xml, mimetype="application/xml")


@public_bp.route("/support", methods=["GET", "POST"])
@limiter.limit("12 per minute")
def support():
    if request.method == "POST":
        ticket_type = clean_str(request.form.get("ticket_type") or "support", 30).lower()
        if ticket_type not in ("support", "feedback", "bug", "sales"):
            ticket_type = "support"
        name = clean_str(request.form.get("name"), 120)
        email = clean_str(request.form.get("email"), 180).lower()
        subject = clean_str(request.form.get("subject"), 200)
        message = clean_str(request.form.get("message"), 3000)

        if not name or not is_valid_email(email) or not subject or not message:
            flash("Please fill in your name, a valid email address, subject, and message.", "danger")
            return render_template("public/support.html", tracked_ticket=None)

        ticket = SupportRequest(
            user_id=current_user.id if current_user.is_authenticated else None,
            ticket_type=ticket_type,
            name=name,
            email=email,
            subject=subject,
            message=message,
            status="open",
        )
        db.session.add(ticket)
        db.session.commit()
        flash(
            f"Ticket #{ticket.id} ({ticket_type.title()}) submitted to DEEP TECHNOLOGIES support.",
            "success",
        )
        return redirect(url_for("public.support", ticket_id=ticket.id, email=email))

    tracked_ticket = None
    lookup_id = request.args.get("ticket_id", type=int)
    lookup_email = clean_str(request.args.get("email"), 180).lower()
    if lookup_id and lookup_email:
        tracked_ticket = SupportRequest.query.filter_by(id=lookup_id, email=lookup_email).first()

    user_tickets = []
    if current_user.is_authenticated:
        user_tickets = (
            SupportRequest.query.filter_by(user_id=current_user.id)
            .order_by(SupportRequest.created_at.desc())
            .limit(10)
            .all()
        )
    return render_template(
        "public/support.html",
        user_tickets=user_tickets,
        tracked_ticket=tracked_ticket,
        lookup_id=lookup_id or "",
        lookup_email=lookup_email,
    )
