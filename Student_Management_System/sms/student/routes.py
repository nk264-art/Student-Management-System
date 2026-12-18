import csv
import io
from datetime import date, datetime

from flask import abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import (
    Assignment,
    AssignmentAttachment,
    AssignmentSubmission,
    AttendanceRecord,
    BookIssue,
    ExamResult,
    LegacyResult,
    LeaveRequest,
    Notice,
    Payment,
    Role,
    Student,
    StudentFee,
    StudentProfile,
    TimetableEntry,
    User,
)
from ..permissions import roles_required
from ..services import download_private_file, razorpay_configured, save_assignment_file
from . import student_bp


def _student_profile():
    profile = StudentProfile.query.filter_by(user_id=current_user.id).first()
    if profile:
        return profile
    student = Student.query.filter_by(roll_no=current_user.username).first()
    return StudentProfile.query.filter_by(student_id=student.id).first() if student else None


def _attendance_summary(student):
    if not student:
        return 0, 0, 0
    total = AttendanceRecord.query.filter_by(student_id=student.id).count()
    present = AttendanceRecord.query.filter_by(student_id=student.id, status="Present").count()
    return present, total, round(present * 100 / total) if total else 0


@student_bp.route("/dashboard")
@roles_required("student")
def dashboard():
    profile = _student_profile()
    student = profile.student if profile else None
    present, _, attendance_percentage = _attendance_summary(student)
    fees = StudentFee.query.filter_by(student_id=student.id).all() if student else []
    notices = Notice.query.filter(Notice.published.is_(True), Notice.audience.in_(["all", "student"])).order_by(Notice.created_at.desc()).limit(5).all()
    assignments = Assignment.query.filter_by(class_section_id=profile.class_section_id).order_by(Assignment.due_at).limit(5).all() if profile and profile.class_section_id else []
    results = LegacyResult.query.filter_by(student_id=student.id).order_by(LegacyResult.id.desc()).limit(5).all() if student else []
    return render_template(
        "student/dashboard.html",
        profile=profile,
        student=student,
        attendance_percentage=attendance_percentage,
        present=present,
        fees=fees,
        notices=notices,
        assignments=assignments,
        results=results,
    )


@student_bp.route("/profile")
@roles_required("student")
def profile():
    return render_template("student/profile.html", profile=_student_profile())


@student_bp.route("/photo")
@roles_required("student")
def photo():
    profile = _student_profile()
    if not profile or not profile.photo_filename:
        abort(404)
    result = download_private_file(profile.photo_filename, "student-photo.jpg", "image/jpeg", as_attachment=False)
    return result if result else ("", 404)


@student_bp.route("/attendance")
@roles_required("student")
def attendance():
    profile = _student_profile()
    student = profile.student if profile else None
    month = request.args.get("month", "").strip()
    query = AttendanceRecord.query.filter_by(student_id=student.id) if student else AttendanceRecord.query.filter(False)
    if month:
        try:
            month_start = datetime.strptime(month, "%Y-%m").date().replace(day=1)
            next_month = date(month_start.year + (month_start.month == 12), month_start.month % 12 + 1, 1)
            query = query.filter(AttendanceRecord.attendance_date >= month_start, AttendanceRecord.attendance_date < next_month)
        except ValueError:
            month = ""
    pagination = query.order_by(AttendanceRecord.attendance_date.desc()).paginate(page=max(1, request.args.get("page", 1, type=int) or 1), per_page=50, error_out=False)
    rows = pagination.items
    month_total = query.count()
    month_present = query.filter_by(status="Present").count()
    present, overall_total, percentage = _attendance_summary(student)
    month_percentage = round(month_present * 100 / month_total) if month_total else 0
    return render_template("student/attendance.html", profile=profile, records=rows, pagination=pagination, present=present, overall_total=overall_total, percentage=percentage, month=month, month_present=month_present, month_total=month_total, month_percentage=month_percentage)


@student_bp.route("/attendance.csv")
@roles_required("student")
def attendance_csv():
    profile = _student_profile()
    student = profile.student if profile else None
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Roll number", "Student", "Subject", "Status"])
    rows = AttendanceRecord.query.filter_by(student_id=student.id).order_by(AttendanceRecord.attendance_date, AttendanceRecord.id).all() if student else []
    for row in rows:
        writer.writerow([row.attendance_date.isoformat(), student.roll_no, student.name, row.subject.name if row.subject else "General", row.status])
    return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv", as_attachment=True, download_name="my-attendance.csv")


@student_bp.route("/results")
@roles_required("student")
def results():
    profile = _student_profile()
    student = profile.student if profile else None
    legacy_results = LegacyResult.query.filter_by(student_id=student.id).order_by(LegacyResult.subject).all() if student else []
    exam_results = ExamResult.query.filter_by(student_id=student.id).join(ExamResult.exam).filter_by(published=True).all() if student else []
    return render_template("student/results.html", profile=profile, legacy_results=legacy_results, results=exam_results)


@student_bp.route("/results/marksheet.pdf")
@roles_required("student")
def marksheet_pdf():
    profile = _student_profile()
    if not profile:
        abort(404)
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        from xml.sax.saxutils import escape
    except ImportError:
        return "PDF generation is not installed on this server.", 503
    rows = ExamResult.query.filter_by(student_id=profile.student_id).join(ExamResult.exam).filter_by(published=True).order_by(ExamResult.exam_id).all()
    legacy_rows = LegacyResult.query.filter_by(student_id=profile.student_id).order_by(LegacyResult.subject).all()
    if not rows and not legacy_rows:
        abort(404, description="No published examination results are available for a marksheet.")
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    elements = [Paragraph("College Examination Marksheet", styles["Title"]), Spacer(1, 8 * mm)]
    student = profile.student
    elements.append(Paragraph(f"Student: {student.name}<br/>Roll number: {student.roll_no}<br/>Course: {profile.course.name if profile.course else student.course or '—'}", styles["BodyText"]))
    data = [["Examination", "Subject", "Date", "Marks", "Maximum", "Percent", "Grade"]]
    for result in rows:
        data.append([result.exam.name, result.exam.subject.name, result.exam.exam_date.isoformat(), str(result.marks), str(result.exam.max_marks), f"{result.percentage:.1f}%", result.grade])
    for result in legacy_rows:
        score = float(result.marks)
        grade = "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"
        data.append(["Subject marks", result.subject, "—", f"{score:.1f}", "100", f"{score:.1f}%", grade])
    data = [[Paragraph(escape(str(value)), styles["BodyText"]) for value in row] for row in data]
    table = Table(data, colWidths=[30 * mm, 32 * mm, 20 * mm, 17 * mm, 17 * mm, 20 * mm, 12 * mm], repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dce8f8")), ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#ccd5e4")), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7fc")]), ("PADDING", (0, 0), (-1, -1), 7)]))
    elements.extend([Spacer(1, 8 * mm), table])
    doc.build(elements)
    output.seek(0)
    response = send_file(output, mimetype="application/pdf", as_attachment=True, download_name=f"marksheet-{student.roll_no}.pdf")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@student_bp.route("/fees")
@roles_required("student")
def fees():
    profile = _student_profile()
    student = profile.student if profile else None
    fee_rows = StudentFee.query.filter_by(student_id=student.id).order_by(StudentFee.id.desc()).all() if student else []
    return render_template("student/fees.html", profile=profile, fees=fee_rows, online_payment_enabled=razorpay_configured())


@student_bp.route("/payments/<int:payment_id>/receipt")
@roles_required("student")
def payment_receipt(payment_id):
    profile = _student_profile()
    payment = db.get_or_404(Payment, payment_id)
    if not profile or payment.student_fee.student_id != profile.student_id:
        abort(404)
    return render_template("receipt.html", payment=payment)


@student_bp.route("/assignments", methods=["GET", "POST"])
@roles_required("student")
def assignments():
    profile = _student_profile()
    student = profile.student if profile else None
    if not student or not profile or not profile.class_section_id:
        return render_template("student/assignments.html", profile=profile, assignments=[], submissions={}, attachments={})
    assignments = Assignment.query.filter_by(class_section_id=profile.class_section_id).order_by(Assignment.due_at).all()
    if request.method == "POST":
        assignment = db.session.get(Assignment, request.form.get("assignment_id", type=int))
        response = request.form.get("text_response", "").strip()
        upload = request.files.get("submission_file")
        if not assignment or assignment.class_section_id != profile.class_section_id or (not response and not (upload and upload.filename)):
            flash("Choose your assignment and enter text or attach a file.", "danger")
        else:
            try:
                submission = AssignmentSubmission.query.filter_by(assignment_id=assignment.id, student_id=student.id).first()
                if submission is None:
                    submission = AssignmentSubmission(assignment_id=assignment.id, student_id=student.id)
                    db.session.add(submission)
                if upload and upload.filename:
                    key, _filename = save_assignment_file(upload)
                    submission.file_filename = key
                submission.text_response = response or None
                db.session.commit()
                flash("Assignment submitted.", "success")
                return redirect(url_for("student.assignments"))
            except (ValueError, RuntimeError) as exc:
                db.session.rollback()
                flash(str(exc), "danger")
    submissions = {row.assignment_id: row for row in AssignmentSubmission.query.filter_by(student_id=student.id).all()}
    attachments = {item.assignment_id: item for item in AssignmentAttachment.query.filter(AssignmentAttachment.assignment_id.in_([a.id for a in assignments])).all()} if assignments else {}
    return render_template("student/assignments.html", profile=profile, assignments=assignments, submissions=submissions, attachments=attachments)


@student_bp.route("/assignments/<int:assignment_id>/file")
@roles_required("student")
def assignment_file(assignment_id):
    profile = _student_profile()
    attachment = AssignmentAttachment.query.filter_by(assignment_id=assignment_id).first_or_404()
    if not profile or attachment.assignment.class_section_id != profile.class_section_id:
        abort(404)
    result = download_private_file(attachment.file_key, attachment.original_name)
    return result if result else ("", 404)


@student_bp.route("/submissions/<int:submission_id>/file")
@roles_required("student")
def submission_file(submission_id):
    profile = _student_profile()
    student = profile.student if profile else None
    submission = db.get_or_404(AssignmentSubmission, submission_id)
    if not student or submission.student_id != student.id or not submission.file_filename:
        abort(404)
    result = download_private_file(submission.file_filename, f"{submission.assignment.title}-submission.{submission.file_filename.rsplit('.', 1)[-1]}")
    return result if result else ("", 404)


@student_bp.route("/timetable")
@roles_required("student")
def timetable():
    profile = _student_profile()
    rows = TimetableEntry.query.filter_by(class_section_id=profile.class_section_id).order_by(TimetableEntry.weekday, TimetableEntry.starts_at).all() if profile and profile.class_section_id else []
    return render_template("student/timetable.html", profile=profile, entries=rows)


@student_bp.route("/notices")
@roles_required("student")
def notices():
    rows = Notice.query.filter(Notice.published.is_(True), Notice.audience.in_(["all", "student"])).order_by(Notice.created_at.desc()).all()
    return render_template("student/notices.html", notices=rows)


@student_bp.route("/leave", methods=["GET", "POST"])
@roles_required("student")
def leave():
    profile = _student_profile()
    student = profile.student if profile else None
    if request.method == "POST" and student:
        try:
            starts_on = date.fromisoformat(request.form.get("starts_on", ""))
            ends_on = date.fromisoformat(request.form.get("ends_on", ""))
        except ValueError:
            starts_on = ends_on = None
        reason = request.form.get("reason", "").strip()
        if not starts_on or not ends_on or ends_on < starts_on or not reason:
            flash("Enter valid leave dates and a reason.", "danger")
        else:
            db.session.add(LeaveRequest(student_id=student.id, starts_on=starts_on, ends_on=ends_on, reason=reason))
            db.session.commit()
            try:
                from ..notifications import create_notification

                admins = User.query.join(User.roles).filter(Role.name == "admin", User.is_active.is_(True)).all()
                for admin_user in admins:
                    create_notification(admin_user.id, "Student leave request", f"{student.name} ({student.roll_no}) requested leave from {starts_on} to {ends_on}.")
            except Exception:
                current_app.logger.exception("Student leave request was saved but admin notification failed.")
            flash("Leave request submitted.", "success")
            return redirect(url_for("student.leave"))
    requests = LeaveRequest.query.filter_by(student_id=student.id).order_by(LeaveRequest.created_at.desc()).all() if student else []
    return render_template("student/leave.html", profile=profile, requests=requests)


@student_bp.route("/library")
@roles_required("student")
def library():
    profile = _student_profile()
    student = profile.student if profile else None
    issues = BookIssue.query.filter_by(student_id=student.id).order_by(BookIssue.issued_on.desc()).all() if student else []
    return render_template("student/library.html", profile=profile, issues=issues)
