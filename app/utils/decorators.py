from functools import wraps
from flask import abort, flash, redirect, url_for
from flask_login import current_user


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if not current_user.is_admin:
            abort(403)
        return fn(*args, **kwargs)

    return wrapper


def active_business_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        biz = current_user.get_active_business()
        if not biz:
            flash("Please configure your business profile first.", "warning")
            return redirect(url_for("settings.business"))
        return fn(*args, **kwargs)

    return wrapper
