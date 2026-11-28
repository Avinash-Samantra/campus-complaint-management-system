from urllib.parse import urlsplit
from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.auth import auth_bp
from app.extensions import db
from app.models import User
from app.utils.helpers import role_home_endpoint
from app.utils.validators import (
    is_valid_email,
    normalize_email,
    validate_password_strength,
)


def _is_safe_next(target: str | None) -> bool:
    if not target:
        return False
    parsed = urlsplit(target)
    return parsed.scheme == "" and parsed.netloc == "" and target.startswith("/")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for(role_home_endpoint(current_user.role)))

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = normalize_email(request.form.get("email"))
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        errors = []
        if len(name) < 2 or len(name) > 120:
            errors.append("Full name must be between 2 and 120 characters.")
        if not is_valid_email(email):
            errors.append("Please enter a valid institutional email address.")
        ok_pw, pw_msg = validate_password_strength(password)
        if not ok_pw:
            errors.append(pw_msg)
        if password != confirm_password:
            errors.append("Passwords do not match.")

        if not errors and User.query.filter_by(email=email).first():
            errors.append("An account with this email address already exists.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("auth/register.html", form_data={"name": name, "email": email}), 400

        # Public registration always creates a student account regardless of request payload
        student = User(
            name=name,
            email=email,
            role="student",
            is_active=True,
        )
        student.set_password(password)
        db.session.add(student)
        db.session.commit()

        flash("Registration successful. You may now sign in with your credentials.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form_data={})


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for(role_home_endpoint(current_user.role)))

    if request.method == "POST":
        email = normalize_email(request.form.get("email"))
        password = request.form.get("password") or ""
        remember = bool(request.form.get("remember"))

        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(password):
            flash("Invalid email address or password.", "danger")
            return render_template("auth/login.html", email=email), 401

        if not user.is_active:
            flash("Your account has been deactivated. Contact an administrator.", "danger")
            return render_template("auth/login.html", email=email), 403

        login_user(user, remember=remember)
        flash(f"Welcome back, {user.name}.", "success")

        next_page = request.args.get("next")
        if _is_safe_next(next_page):
            return redirect(next_page)
        return redirect(url_for(role_home_endpoint(user.role)))

    return render_template("auth/login.html", email="")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_pw = request.form.get("current_password") or ""
        new_pw = request.form.get("new_password") or ""
        confirm_pw = request.form.get("confirm_password") or ""

        if not current_user.check_password(current_pw):
            flash("Current password is incorrect.", "danger")
            return render_template("auth/change_password.html"), 400

        ok_pw, pw_msg = validate_password_strength(new_pw)
        if not ok_pw:
            flash(pw_msg, "danger")
            return render_template("auth/change_password.html"), 400

        if new_pw != confirm_pw:
            flash("New passwords do not match.", "danger")
            return render_template("auth/change_password.html"), 400

        if current_user.check_password(new_pw):
            flash("New password must be different from your current password.", "warning")
            return render_template("auth/change_password.html"), 400

        current_user.set_password(new_pw)
        db.session.commit()
        flash("Your password has been updated.", "success")
        return redirect(url_for(role_home_endpoint(current_user.role)))

    return render_template("auth/change_password.html")
