from datetime import date, datetime

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import (
    Assignment,
    AssignmentSubmission,
    AttendanceRecord,
    BookIssue,
    ExamResult,
    LegacyResult,
    LeaveRequest,
    Notice,
    Payment,
    Student,
    StudentFee,
    StudentProfile,
    TimetableEntry,
)
from ..permissions import roles_required
from . import student_bp


def _student_profile():
    profile = StudentProfile.query.filter_by(user_id=current_user.id).first()
    if profile:
        return profile
    student = Student.query.filter_by(roll_no=current_user.username).first()
    return StudentProfile.query.filter_by(student_id=student.id).first() if student else None


def _attendance_summary(student):
    if not student:
        return 0, 0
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
    rows = query.order_by(AttendanceRecord.attendance_date.desc()).all()
    month_total = query.count()
    month_present = query.filter_by(status="Present").count()
    present, overall_total, percentage = _attendance_summary(student)
    month_percentage = round(month_present * 100 / month_total) if month_total else 0
    return render_template("student/attendance.html", profile=profile, records=rows, present=present, overall_total=overall_total, percentage=percentage, month=month, month_present=month_present, month_total=month_total, month_percentage=month_percentage)


@student_bp.route("/results")
@roles_required("student")
def results():
    profile = _student_profile()
    student = profile.student if profile else None
    legacy_results = LegacyResult.query.filter_by(student_id=student.id).order_by(LegacyResult.subject).all() if student else []
    exam_results = ExamResult.query.filter_by(student_id=student.id).join(ExamResult.exam).filter_by(published=True).all() if student else []
    return render_template("student/results.html", profile=profile, legacy_results=legacy_results, results=exam_results)


@student_bp.route("/fees")
@roles_required("student")
def fees():
    profile = _student_profile()
    student = profile.student if profile else None
    fee_rows = StudentFee.query.filter_by(student_id=student.id).order_by(StudentFee.id.desc()).all() if student else []
    return render_template("student/fees.html", profile=profile, fees=fee_rows)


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
        return render_template("student/assignments.html", profile=profile, assignments=[], submissions={})
    assignments = Assignment.query.filter_by(class_section_id=profile.class_section_id).order_by(Assignment.due_at).all()
    if request.method == "POST":
        assignment = db.session.get(Assignment, request.form.get("assignment_id", type=int))
        response = request.form.get("text_response", "").strip()
        if not assignment or assignment.class_section_id != profile.class_section_id or not response:
            flash("Choose your assignment and enter a submission.", "danger")
        else:
            submission = AssignmentSubmission.query.filter_by(assignment_id=assignment.id, student_id=student.id).first()
            if submission is None:
                submission = AssignmentSubmission(assignment_id=assignment.id, student_id=student.id)
                db.session.add(submission)
            submission.text_response = response
            db.session.commit()
            flash("Assignment submitted.", "success")
            return redirect(url_for("student.assignments"))
    submissions = {row.assignment_id: row for row in AssignmentSubmission.query.filter_by(student_id=student.id).all()}
    return render_template("student/assignments.html", profile=profile, assignments=assignments, submissions=submissions)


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
