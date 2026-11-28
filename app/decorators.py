from functools import wraps
from flask import abort, flash, redirect, url_for
from flask_login import current_user, logout_user


def role_required(*allowed_roles: str):
    """Restrict access to authenticated, active users whose role is in allowed_roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            if not current_user.is_authenticated:
                return redirect(url_for("auth.login"))
            if not current_user.is_active:
                logout_user()
                flash("Your account has been deactivated. Contact an administrator.", "danger")
                return redirect(url_for("auth.login"))
            if current_user.role not in allowed_roles:
                abort(403)
            return view_func(*args, **kwargs)

        return wrapped_view

    return decorator
