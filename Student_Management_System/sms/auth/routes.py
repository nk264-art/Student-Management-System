import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func

from ..extensions import db
from ..models import PasswordResetToken, User
from ..services import send_email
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


@auth_bp.route("/account/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        user = User.query.filter(
            (func.lower(User.username) == identifier.casefold()) |
            (func.lower(User.email) == identifier.casefold())
        ).filter_by(is_active=True).first() if identifier else None
        if user and user.email:
            now = datetime.now(timezone.utc)
            latest = PasswordResetToken.query.filter_by(user_id=user.id).order_by(PasswordResetToken.created_at.desc()).first()
            latest_created = latest.created_at.replace(tzinfo=timezone.utc) if latest and latest.created_at.tzinfo is None else latest.created_at if latest else None
            if not latest_created or latest_created < now - timedelta(seconds=60):
                token = secrets.token_urlsafe(32)
                PasswordResetToken.query.filter_by(user_id=user.id, used_at=None).update({PasswordResetToken.used_at: now}, synchronize_session=False)
                db.session.add(PasswordResetToken(user_id=user.id, token_hash=hashlib.sha256(token.encode()).hexdigest()))
                db.session.commit()
                reset_url = url_for("auth.reset_password", token=token, _external=True)
                try:
                    if not send_email(user.email, "Reset your college portal password", f"Use this one-time link within 60 minutes to reset your password:\n\n{reset_url}\n\nIf you did not request this, you can ignore this email."):
                        current_app.logger.warning("Password reset requested for %s but SMTP is not configured.", user.username)
                except Exception:
                    current_app.logger.exception("Could not send a password reset message.")
        flash("If an active account has a registered email address, password reset instructions have been sent.", "info")
        return redirect(url_for("auth.forgot_password"))
    return render_template("auth/forgot_password.html")


@auth_bp.route("/account/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    reset = PasswordResetToken.query.filter_by(token_hash=token_hash, used_at=None).first()
    now = datetime.now(timezone.utc)
    created_at = reset.created_at.replace(tzinfo=timezone.utc) if reset and reset.created_at.tzinfo is None else reset.created_at if reset else None
    if not reset or not created_at or created_at < now - timedelta(hours=1):
        flash("That password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.forgot_password"))
    user = db.session.get(User, reset.user_id)
    if not user or not user.is_active:
        flash("That password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")
        if len(password) < 12:
            flash("Choose a password with at least 12 characters.", "danger")
        elif password != confirmation:
            flash("The new password entries did not match.", "danger")
        else:
            user.set_password(password)
            reset.used_at = now
            db.session.commit()
            flash("Password reset successfully. Sign in with your new password.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html")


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
