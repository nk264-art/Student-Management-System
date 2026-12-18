import json
import logging
from datetime import datetime, time, timedelta, timezone

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from .extensions import csrf, db
from .models import Assignment, ExamResult, Examination, Notification, StudentFee, StudentProfile, User, WebPushSubscription
from .services import send_email

notifications_bp = Blueprint("notifications", __name__)
log = logging.getLogger(__name__)


def create_notification(user_id, title, body):
    item = Notification(user_id=user_id, title=title[:160], body=body)
    db.session.add(item)
    db.session.commit()
    user = db.session.get(User, user_id)
    if user and user.email:
        try:
            send_email(user.email, title, body)
        except Exception:
            log.exception("Could not email notification %s to user %s", item.id, user_id)
    deliver_push(user, item)
    return item


def deliver_push(user, item):
    public_key = current_app.config.get("VAPID_PUBLIC_KEY")
    private_key = current_app.config.get("VAPID_PRIVATE_KEY")
    if not user or not public_key or not private_key:
        return
    try:
        from py_vapid import Vapid
        from pywebpush import webpush
    except ImportError:
        log.warning("Browser push is configured but pywebpush is not installed.")
        return
    payload = json.dumps({"title": item.title, "body": item.body, "url": url_for("notifications.inbox", _external=True)})
    private_key_value = private_key
    if isinstance(private_key, str) and private_key.lstrip().startswith("-----BEGIN"):
        private_key_value = Vapid.from_pem(private_key.encode())
    for subscription in WebPushSubscription.query.filter_by(user_id=user.id).all():
        try:
            webpush(
                subscription_info={"endpoint": subscription.endpoint, "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth}},
                data=payload,
                vapid_private_key=private_key_value,
                vapid_claims={"sub": current_app.config.get("VAPID_SUBJECT") or "mailto:admin@example.invalid"},
                ttl=60 * 60 * 24,
            )
        except Exception as exc:
            if getattr(getattr(exc, "response", None), "status_code", None) in {404, 410}:
                db.session.delete(subscription)
            else:
                log.warning("Browser push delivery failed for subscription %s", subscription.id)
    db.session.commit()


def _notify_once(user_id, title, body, day_start):
    for existing in Notification.query.filter_by(user_id=user_id, title=title).order_by(Notification.created_at.desc()).all():
        created_at = existing.created_at.replace(tzinfo=timezone.utc) if existing.created_at.tzinfo is None else existing.created_at
        if created_at >= day_start:
            return False
    create_notification(user_id, title, body)
    return True


def generate_daily_reminders():
    today = datetime.now(timezone.utc).date()
    day_start = datetime.combine(today, time.min, tzinfo=timezone.utc)
    sent = 0
    for profile in StudentProfile.query.filter(StudentProfile.user_id.is_not(None)).all():
        user_id = profile.user_id
        if profile.student:
            for fee in StudentFee.query.filter_by(student_id=profile.student_id).all():
                due = fee.fee_structure.due_date
                if fee.payment_status != "Paid" and due and due <= today + timedelta(days=7):
                    title = f"Fee due reminder · {fee.id}"
                    body = f"{fee.fee_structure.name}: ₹{fee.amount_due - fee.amount_paid} remains due on {due}."
                    sent += _notify_once(user_id, title, body, day_start)
            if profile.class_section_id:
                assignments = Assignment.query.filter_by(class_section_id=profile.class_section_id).filter(
                    Assignment.due_at.is_not(None), Assignment.due_at <= datetime.combine(today + timedelta(days=3), time.max)
                ).all()
                for assignment in assignments:
                    title = f"Assignment due reminder · {assignment.id}"
                    body = f"{assignment.title} is due {assignment.due_at}."
                    sent += _notify_once(user_id, title, body, day_start)
                exams = Examination.query.join(Examination.subject).filter(
                    Examination.subject.has(course_id=profile.class_section.course_id, semester=profile.class_section.semester),
                    Examination.exam_date >= today,
                    Examination.exam_date <= today + timedelta(days=7),
                ).all()
                for exam in exams:
                    title = f"Upcoming exam · {exam.id}"
                    body = f"{exam.name} ({exam.subject.name}) is scheduled for {exam.exam_date}."
                    sent += _notify_once(user_id, title, body, day_start)
    return sent


@notifications_bp.route("/notifications")
@login_required
def inbox():
    pagination = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).paginate(
        page=max(1, request.args.get("page", 1, type=int) or 1), per_page=25, error_out=False
    )
    return render_template("notifications.html", pagination=pagination)


@notifications_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_read(notification_id):
    item = Notification.query.filter_by(id=notification_id, user_id=current_user.id).first_or_404()
    item.read_at = datetime.now(timezone.utc)
    db.session.commit()
    return redirect(url_for("notifications.inbox"))


@notifications_bp.route("/notifications/push-subscription", methods=["POST"])
@login_required
def save_push_subscription():
    if not current_app.config.get("VAPID_PUBLIC_KEY") or not current_app.config.get("VAPID_PRIVATE_KEY"):
        return jsonify(error="Browser push is not configured."), 503
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(error="Invalid browser subscription."), 400
    endpoint = payload.get("endpoint", "")
    keys = payload.get("keys") or {}
    p256dh, auth = keys.get("p256dh"), keys.get("auth")
    if not isinstance(endpoint, str) or not endpoint.startswith("https://") or len(endpoint) > 2048 or not isinstance(p256dh, str) or not isinstance(auth, str) or not p256dh or not auth or len(p256dh) > 255 or len(auth) > 255:
        return jsonify(error="Invalid browser subscription."), 400
    existing = WebPushSubscription.query.filter_by(endpoint=endpoint).first()
    if existing and existing.user_id != current_user.id:
        return jsonify(error="That browser subscription is already linked to another account."), 409
    if existing is None:
        existing = WebPushSubscription(endpoint=endpoint, user_id=current_user.id, p256dh=p256dh, auth=auth)
        db.session.add(existing)
    else:
        existing.p256dh, existing.auth = p256dh, auth
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="Could not save browser subscription."), 409
    return jsonify(ok=True)


@notifications_bp.route("/api/daily-reminders")
@csrf.exempt
def scheduled_reminders():
    secret = current_app.config.get("CRON_SECRET")
    supplied = request.headers.get("Authorization", "")
    if not secret or supplied != f"Bearer {secret}":
        abort(401)
    return jsonify(created=generate_daily_reminders())
