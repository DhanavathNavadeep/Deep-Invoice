from app.models import Business, Customer, Invoice, PlatformSetting, Product


def get_plan_limits(plan_code: str) -> dict:
    platform = PlatformSetting.get_solo()
    plan = (plan_code or "FREE").upper()
    if plan == "BUSINESS":
        return {"invoices": 0, "customers": 0, "products": 0, "businesses": 0, "all_templates": True}
    if plan == "PRO":
        return {
            "invoices": int(platform.pro_invoice_limit or 250),
            "customers": 250,
            "products": 250,
            "businesses": 2,
            "all_templates": True,
        }
    return {
        "invoices": int(platform.free_invoice_limit or 15),
        "customers": 25,
        "products": 25,
        "businesses": 1,
        "all_templates": False,
    }


def check_resource_limit(user, biz, resource: str) -> str | None:
    """Enforce configurable plan limits when platform.demo_mode is False.

    Returns a user-facing upgrade error message when limit reached, else None.
    """
    platform = PlatformSetting.get_solo()
    if platform.demo_mode:
        return None

    plan = (user.plan or "FREE").upper()
    limits = get_plan_limits(plan)
    limit_val = int(limits.get(resource, 0) or 0)
    if limit_val <= 0:
        return None

    if resource == "invoices":
        current = Invoice.query.filter_by(business_id=biz.id).count()
    elif resource == "customers":
        current = Customer.query.filter_by(business_id=biz.id).count()
    elif resource == "products":
        current = Product.query.filter_by(business_id=biz.id).count()
    elif resource == "businesses":
        current = Business.query.filter_by(owner_id=user.id).count()
    else:
        return None

    if current >= limit_val:
        return (
            f"Your {plan.title()} plan limit ({limit_val} {resource}) has been reached. "
            f"Upgrade your plan or contact support to unlock higher limits."
        )
    return None
