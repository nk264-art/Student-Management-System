import hashlib
import hmac
import json
from datetime import datetime, timezone
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, request
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from .extensions import csrf, db
from .models import GatewayOrder, GatewayWebhookEvent, Payment, Student, StudentFee, StudentProfile
from .permissions import roles_required
from .services import razorpay_configured, razorpay_request

gateway_bp = Blueprint("gateway", __name__)


def _student_profile():
    profile = StudentProfile.query.filter_by(user_id=current_user.id).first()
    if profile:
        return profile
    student = Student.query.filter_by(roll_no=current_user.username).first()
    return StudentProfile.query.filter_by(student_id=student.id).first() if student else None


def _remaining(fee):
    return max(Decimal("0.00"), Decimal(fee.amount_due) - Decimal(fee.amount_paid))


def record_captured_payment(gateway_order, payment_id):
    existing = Payment.query.filter_by(reference=payment_id).first()
    if existing:
        return existing.student_fee_id == gateway_order.student_fee_id
    order = GatewayOrder.query.filter_by(id=gateway_order.id).with_for_update().first()
    fee = StudentFee.query.filter_by(id=order.student_fee_id).with_for_update().first() if order else None
    if not order or not fee or order.status == "paid":
        return bool(order and order.status == "paid" and order.payment_id == payment_id)
    amount = Decimal(order.amount_paise) / Decimal(100)
    if amount <= 0 or amount > _remaining(fee):
        return False
    order.payment_id = payment_id
    order.status = "paid"
    order.paid_at = datetime.now(timezone.utc)
    db.session.add(Payment(
        student_fee_id=fee.id,
        amount=amount,
        reference=payment_id,
        method="Razorpay",
        recorded_by_id=order.user_id,
    ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        already = Payment.query.filter_by(reference=payment_id).first()
        return bool(already and already.student_fee_id == fee.id)
    try:
        from .notifications import create_notification

        create_notification(order.user_id, "Fee payment received", f"Your payment of ₹{amount:.2f} for {fee.fee_structure.name} has been verified.")
    except Exception:
        current_app.logger.exception("Payment succeeded but its notification could not be created.")
    return True


@gateway_bp.route("/student/fees/<int:fee_id>/checkout", methods=["POST"])
@roles_required("student")
def create_checkout(fee_id):
    if not razorpay_configured():
        return jsonify(error="Online fee payment is not configured."), 503
    profile = _student_profile()
    fee = StudentFee.query.filter_by(id=fee_id).with_for_update().first()
    if not profile or not fee or fee.student_id != profile.student_id:
        abort(404)
    remaining = _remaining(fee)
    paise = int(remaining * 100)
    if paise <= 0:
        return jsonify(error="This fee has no remaining balance."), 409
    pending = GatewayOrder.query.filter(
        GatewayOrder.student_fee_id == fee.id,
        GatewayOrder.status.in_(("created", "authorized")),
    ).order_by(GatewayOrder.created_at.desc()).first()
    if pending:
        if pending.status == "authorized":
            return jsonify(error="A payment for this fee is still being confirmed. Refresh your ledger shortly."), 409
        if pending.amount_paise != paise:
            return jsonify(error="An earlier payment order is still open for a different balance. Contact the college office before creating another order."), 409
        return jsonify(order_id=pending.order_id, amount=pending.amount_paise, currency="INR", key_id=current_app.config["RAZORPAY_KEY_ID"], name=fee.fee_structure.name, description=f"College fee · {current_user.username}")
    try:
        remote_order = razorpay_request("POST", "/orders", {
            "amount": paise,
            "currency": "INR",
            "receipt": f"fee-{fee.id}-{current_user.id}-{int(datetime.now(timezone.utc).timestamp())}",
            "notes": {"student_fee_id": str(fee.id), "student_id": str(profile.student_id)},
        })
    except RuntimeError:
        current_app.logger.exception("Could not create a Razorpay order.")
        return jsonify(error="The payment provider is temporarily unavailable."), 502
    if remote_order.get("amount") != paise or remote_order.get("currency") != "INR" or not remote_order.get("id"):
        current_app.logger.error("Razorpay returned an unexpected order response.")
        return jsonify(error="The payment provider returned an invalid order."), 502
    db.session.add(GatewayOrder(order_id=remote_order["id"], student_fee_id=fee.id, user_id=current_user.id, amount_paise=paise))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="Could not save the payment order. Retry safely."), 409
    return jsonify(order_id=remote_order["id"], amount=paise, currency="INR", key_id=current_app.config["RAZORPAY_KEY_ID"], name=fee.fee_structure.name, description=f"College fee · {current_user.username}")


@gateway_bp.route("/student/payments/verify", methods=["POST"])
@roles_required("student")
def verify_checkout():
    if not razorpay_configured():
        return jsonify(error="Online fee payment is not configured."), 503
    payload = request.get_json(silent=True) or {}
    order_id = payload.get("razorpay_order_id", "")
    payment_id = payload.get("razorpay_payment_id", "")
    signature = payload.get("razorpay_signature", "")
    order = GatewayOrder.query.filter_by(order_id=order_id, user_id=current_user.id).first()
    if not order or not payment_id or not signature:
        return jsonify(error="Payment details could not be verified."), 400
    expected = hmac.new(
        current_app.config["RAZORPAY_KEY_SECRET"].encode(), f"{order.order_id}|{payment_id}".encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return jsonify(error="Payment signature verification failed."), 400
    try:
        payment = razorpay_request("GET", f"/payments/{payment_id}")
    except RuntimeError:
        current_app.logger.exception("Could not reconcile the checkout payment with Razorpay.")
        return jsonify(error="Payment status is pending provider confirmation. Refresh your fee ledger shortly."), 202
    if payment.get("order_id") != order.order_id or payment.get("amount") != order.amount_paise or payment.get("currency") != "INR":
        return jsonify(error="The provider has not confirmed this payment as captured."), 409
    if payment.get("status") == "authorized":
        if order.status != "paid":
            order.status = "authorized"
            db.session.commit()
        return jsonify(error="The payment is authorized and awaiting capture confirmation."), 202
    if payment.get("status") != "captured":
        return jsonify(error="The provider has not confirmed this payment as captured."), 409
    if not record_captured_payment(order, payment_id):
        return jsonify(error="The captured payment did not match the outstanding fee balance. Contact the college office."), 409
    return jsonify(ok=True, receipt_url=f"/student/payments/{Payment.query.filter_by(reference=payment_id).one().id}/receipt")


@gateway_bp.route("/api/razorpay/webhook", methods=["POST"])
@csrf.exempt
def razorpay_webhook():
    secret = current_app.config.get("RAZORPAY_WEBHOOK_SECRET")
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not secret:
        abort(503)
    expected = hmac.new(secret.encode(), request.get_data(cache=True), hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        abort(400)
    try:
        payload = json.loads(request.get_data(cache=True))
    except (TypeError, ValueError):
        abort(400)
    event_id = request.headers.get("X-Razorpay-Event-Id") or hashlib.sha256(request.get_data(cache=True)).hexdigest()
    event_type = payload.get("event", "unknown")
    if GatewayWebhookEvent.query.filter_by(event_id=event_id).first():
        return jsonify(ok=True, duplicate=True)
    db.session.add(GatewayWebhookEvent(event_id=event_id, event_type=event_type))
    try:
        db.session.flush()
        if event_type in {"payment.authorized", "payment.captured"}:
            entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
            order = GatewayOrder.query.filter_by(order_id=entity.get("order_id", "")).first()
            if order:
                expected_status = "authorized" if event_type == "payment.authorized" else "captured"
                if entity.get("status") != expected_status or entity.get("amount") != order.amount_paise or entity.get("currency") != "INR" or not entity.get("id"):
                    db.session.rollback()
                    abort(400)
                if event_type == "payment.authorized":
                    if order.status == "created":
                        order.status = "authorized"
                elif not record_captured_payment(order, entity["id"]):
                    db.session.rollback()
                    abort(409)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=True, duplicate=True)
    return jsonify(ok=True)
