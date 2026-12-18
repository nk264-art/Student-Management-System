from urllib.parse import urlparse

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func

from ..extensions import db
from ..models import User
from . import auth_bp

LOGIN_ROLES = {"admin", "teacher", "student"}


@auth_bp.route("/login", defaults={"role": "admin"}, methods=["GET", "POST"])
@auth_bp.route("/login/<role>", methods=["GET", "POST"])
def login(role):
    if role not in LOGIN_ROLES:
        return render_template("404.html"), 404

    if current_user.is_authenticated:
        return redirect(_dashboard_for(current_user))

    if request.method == "POST":
        identifier = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        normalized_identifier = identifier.casefold()
        user = User.query.filter(func.lower(User.username) == normalized_identifier).first()
        if user and user.is_active and user.has_role(role) and user.check_password(password):
            login_user(user, remember=False, fresh=True)
            flash("Welcome back.", "success")
            next_url = request.args.get("next", "")
            parsed_next = urlparse(next_url)
            if parsed_next.scheme == "" and parsed_next.netloc == "" and next_url.startswith("/") and not next_url.startswith("//"):
                return redirect(next_url)
            return redirect(_dashboard_for(user))

        flash("The sign-in details were not recognized for this portal.", "danger")

    return render_template("login.html", login_role=role)


@auth_bp.route("/portals")
def portals():
    return render_template("portals.html")


@auth_bp.route("/logout", methods=["POST"])
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("confirm_password", "")
        if not current_user.check_password(current_password):
            flash("Current password was not correct.", "danger")
        elif len(new_password) < 12:
            flash("Choose a password with at least 12 characters.", "danger")
        elif new_password != confirmation:
            flash("The new password entries did not match.", "danger")
        else:
            user_id = current_user.id
            user = db.session.get(User, user_id)
            user.set_password(new_password)
            db.session.commit()
            logout_user()
            login_user(user, fresh=True)
            flash("Password changed successfully.", "success")
            return redirect(_dashboard_for(user))
    return render_template("change_password.html")


def _dashboard_for(user):
    if user.has_role("admin"):
        return url_for("admin.dashboard")
    if user.has_role("teacher"):
        return url_for("teacher.dashboard")
    if user.has_role("student"):
        return url_for("student.dashboard")
    logout_user()
    return url_for("auth.login")
