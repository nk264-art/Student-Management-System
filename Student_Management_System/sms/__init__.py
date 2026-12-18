import os
import secrets
from pathlib import Path

import click
from flask import Flask, redirect, render_template, url_for
from flask_login import current_user
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import Forbidden, NotFound
from dotenv import load_dotenv

from .extensions import csrf, db, login_manager, migrate

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _database_uri():
    configured = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    if configured:
        if configured.startswith("postgres://"):
            return configured.replace("postgres://", "postgresql+psycopg://", 1)
        if configured.startswith("postgresql://"):
            return configured.replace("postgresql://", "postgresql+psycopg://", 1)
        return configured
    sqlite_path = Path("/tmp/students.db") if os.getenv("VERCEL") else PROJECT_ROOT / "students.db"
    return f"sqlite:///{sqlite_path.as_posix()}"


def create_app(test_config=None):
    app = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / "templates"),
        static_folder=str(PROJECT_ROOT / "static"),
    )
    app.config.from_mapping(
        SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
        SQLALCHEMY_DATABASE_URI=_database_uri(),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=bool(os.getenv("VERCEL")),
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=bool(os.getenv("VERCEL")),
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,
        PRIVATE_UPLOAD_FOLDER=str(PROJECT_ROOT / "instance" / "private_uploads"),
        UPLOADS_S3_BUCKET=os.getenv("UPLOADS_S3_BUCKET", ""),
        AWS_REGION=os.getenv("AWS_REGION", ""),
        AWS_ENDPOINT_URL=os.getenv("AWS_ENDPOINT_URL", ""),
        UPLOADS_LOCAL_ON_VERCEL=False,
        RAZORPAY_KEY_ID=os.getenv("RAZORPAY_KEY_ID", ""),
        RAZORPAY_KEY_SECRET=os.getenv("RAZORPAY_KEY_SECRET", ""),
        RAZORPAY_WEBHOOK_SECRET=os.getenv("RAZORPAY_WEBHOOK_SECRET", ""),
        SMTP_HOST=os.getenv("SMTP_HOST", ""),
        SMTP_PORT=os.getenv("SMTP_PORT", "587"),
        SMTP_USER=os.getenv("SMTP_USER", ""),
        SMTP_PASSWORD=os.getenv("SMTP_PASSWORD", ""),
        SMTP_TIMEOUT=os.getenv("SMTP_TIMEOUT", "10"),
        MAIL_FROM=os.getenv("MAIL_FROM", ""),
        CRON_SECRET=os.getenv("CRON_SECRET", ""),
        VAPID_PUBLIC_KEY=os.getenv("VAPID_PUBLIC_KEY", ""),
        VAPID_PRIVATE_KEY=os.getenv("VAPID_PRIVATE_KEY", ""),
        VAPID_SUBJECT=os.getenv("VAPID_SUBJECT", ""),
        WTF_CSRF_TIME_LIMIT=3600,
    )
    if test_config:
        app.config.update(test_config)

    if app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:"):
        app.config.setdefault("SQLALCHEMY_ENGINE_OPTIONS", {}).setdefault("connect_args", {"check_same_thread": False})
    elif os.getenv("VERCEL"):
        from sqlalchemy.pool import NullPool

        app.config["SQLALCHEMY_ENGINE_OPTIONS"]["poolclass"] = NullPool

    db.init_app(app)
    migrate.init_app(app, db, compare_type=True)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access that page."
    login_manager.login_message_category = "warning"
    csrf.init_app(app)

    from . import models
    from .auth import auth_bp
    from .admin import admin_bp
    from .teacher import teacher_bp
    from .student import student_bp
    from .gateway import gateway_bp
    from .notifications import notifications_bp

    @login_manager.user_loader
    def load_user(user_id):
        try:
            return db.session.get(models.User, int(user_id))
        except (TypeError, ValueError):
            return None

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(teacher_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(gateway_bp)

    @app.context_processor
    def notification_context():
        public_key = app.config.get("VAPID_PUBLIC_KEY", "") if app.config.get("VAPID_PRIVATE_KEY") else ""
        if not current_user.is_authenticated:
            return {"unread_notification_count": 0, "vapid_public_key": public_key}
        unread = models.Notification.query.filter_by(user_id=current_user.id, read_at=None).count()
        return {"unread_notification_count": unread, "vapid_public_key": public_key}

    @app.route("/")
    def index():
        if not current_user.is_authenticated:
            return redirect(url_for("auth.portals"))
        if current_user.has_role("admin"):
            return redirect(url_for("admin.dashboard"))
        if current_user.has_role("teacher"):
            return redirect(url_for("teacher.dashboard"))
        if current_user.has_role("student"):
            return redirect(url_for("student.dashboard"))
        return redirect(url_for("auth.login"))

    @app.route("/dashboard")
    def legacy_dashboard_url():
        return redirect(url_for("admin.dashboard"))

    @app.errorhandler(Forbidden)
    def forbidden(_error):
        return render_template("403.html"), 403

    @app.errorhandler(NotFound)
    def not_found(_error):
        return render_template("404.html"), 404

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True, help="Admin sign-in name")
    @click.option("--email", prompt="Email (optional)", default="", show_default=False)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_admin(username, email, password):
        """Create an admin account with a password hash."""
        username = username.strip()
        email = email.strip().lower() or None
        if len(username) < 3 or len(password) < 12:
            raise click.ClickException("Use a username of at least 3 characters and a password of at least 12 characters.")
        if models.User.query.filter(
            (models.User.username == username) | (models.User.email == email if email else models.User.id == -1)
        ).first():
            raise click.ClickException("That username or email is already registered.")
        role = models.Role.query.filter_by(name="admin").first()
        if role is None:
            role = models.Role(name="admin", description="System administrator")
            db.session.add(role)
        user = models.User(username=username, email=email)
        user.set_password(password)
        user.roles.append(role)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Admin account '{username}' created.")

    # Keep existing local student, attendance, and result tables intact while
    # creating the new role and module tables alongside them.
    if os.getenv("AUTO_CREATE_SCHEMA", "1") != "0":
        with app.app_context():
            if db.engine.dialect.name == "sqlite":
                @event.listens_for(db.engine, "connect")
                def _enable_sqlite_foreign_keys(connection, _record):
                    cursor = connection.cursor()
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.close()
            db.create_all()
            _seed_roles()
            _bootstrap_initial_admin(app)
            _copy_legacy_attendance()

    return app


def _seed_roles():
    from .models import Role

    descriptions = {
        "admin": "System administrator",
        "teacher": "Teaching staff member",
        "student": "Enrolled student",
    }
    changed = False
    for name, description in descriptions.items():
        if not Role.query.filter_by(name=name).first():
            db.session.add(Role(name=name, description=description))
            changed = True
    if changed:
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()


def _bootstrap_initial_admin(app):
    from .models import Role, User

    username = os.getenv("INITIAL_ADMIN_USERNAME", "").strip()
    password = os.getenv("INITIAL_ADMIN_PASSWORD", "")
    if not username or not password or User.query.join(User.roles).filter(Role.name == "admin").first():
        if os.getenv("VERCEL") and not os.getenv("SECRET_KEY"):
            app.logger.warning("SECRET_KEY is missing; configure a stable secret in the hosting environment.")
        return
    if len(username) < 3 or len(password) < 12:
        app.logger.error("Initial admin credentials were not created because they do not meet minimum length requirements.")
        return
    existing = User.query.filter_by(username=username).first()
    if existing:
        app.logger.error("Initial admin username already exists but has no admin role; create an admin with the CLI.")
        return
    role = Role.query.filter_by(name="admin").first()
    user = User(username=username)
    user.set_password(password)
    user.roles.append(role)
    db.session.add(user)
    try:
        db.session.commit()
        app.logger.info("Initial admin account was created from environment configuration.")
    except IntegrityError:
        db.session.rollback()


def _copy_legacy_attendance():
    from datetime import date

    from .models import AttendanceRecord

    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    if "attendance" not in tables or "attendance_records" not in tables:
        return
    rows = db.session.execute(text("SELECT id, student_id, attendance_date, status FROM attendance")).mappings().all()
    changed = False
    for row in rows:
        if AttendanceRecord.query.filter_by(legacy_id=row["id"]).first():
            continue
        try:
            raw_date = row["attendance_date"]
            entry_date = raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date))
            status = row["status"]
            if status not in {"Present", "Absent", "Leave"}:
                continue
        except (TypeError, ValueError):
            continue
        db.session.add(
            AttendanceRecord(
                student_id=row["student_id"],
                attendance_date=entry_date,
                status=status,
                legacy_id=row["id"],
            )
        )
        changed = True
    if changed:
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
