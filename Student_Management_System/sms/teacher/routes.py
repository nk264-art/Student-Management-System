from datetime import date, datetime, time

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import and_, or_, select

from ..extensions import db
from ..models import (
    Assignment,
    AssignmentSubmission,
    AttendanceAudit,
    AttendanceRecord,
    ClassSection,
    LegacyResult,
    LeaveRequest,
    Student,
    StudentProfile,
    Subject,
    Teacher,
    TimetableEntry,
)
from ..permissions import roles_required
from . import teacher_bp


def _teacher():
    return Teacher.query.filter_by(user_id=current_user.id, is_active=True).first()


def _assigned_subjects(teacher):
    if not teacher:
        return []
    return Subject.query.filter_by(teacher_id=teacher.id).order_by(Subject.name).all()


def _students_for(subject):
    sections = ClassSection.query.filter_by(course_id=subject.course_id, semester=subject.semester).with_entities(ClassSection.id)
    profile_ids = StudentProfile.query.filter(StudentProfile.class_section_id.in_(sections)).with_entities(StudentProfile.student_id)
    return Student.query.filter(
        or_(
            Student.id.in_(profile_ids),
            and_(Student.course == subject.course.name, Student.semester == subject.semester),
        )
    ).order_by(Student.name).all()


@teacher_bp.route("/dashboard")
@roles_required("teacher")
def dashboard():
    teacher = _teacher()
    subjects = _assigned_subjects(teacher)
    subject_ids = [subject.id for subject in subjects]
    today_classes = TimetableEntry.query.filter_by(teacher_id=teacher.id, weekday=date.today().weekday()).order_by(TimetableEntry.starts_at).all() if teacher else []
    assignment_count = Assignment.query.filter_by(teacher_id=teacher.id).count() if teacher else 0
    return render_template(
        "teacher/dashboard.html",
        teacher=teacher,
        subjects=subjects,
        student_count=sum(len(_students_for(subject)) for subject in subjects),
        attendance_today=AttendanceRecord.query.filter(AttendanceRecord.marked_by_id == current_user.id, AttendanceRecord.attendance_date == date.today()).count(),
        assignments=assignment_count,
        today_classes=today_classes,
    )


@teacher_bp.route("/profile")
@roles_required("teacher")
def profile():
    return render_template("teacher/profile.html", teacher=_teacher())


@teacher_bp.route("/classes")
@roles_required("teacher")
def classes():
    teacher = _teacher()
    subjects = _assigned_subjects(teacher)
    students_by_subject = {subject.id: _students_for(subject) for subject in subjects}
    return render_template("teacher/classes.html", teacher=teacher, subjects=subjects, students_by_subject=students_by_subject)


@teacher_bp.route("/timetable")
@roles_required("teacher")
def timetable():
    teacher = _teacher()
    entries = TimetableEntry.query.filter_by(teacher_id=teacher.id).order_by(TimetableEntry.weekday, TimetableEntry.starts_at).all() if teacher else []
    return render_template("teacher/timetable.html", entries=entries)


@teacher_bp.route("/attendance", methods=["GET", "POST"])
@roles_required("teacher")
def attendance():
    teacher = _teacher()
    subjects = _assigned_subjects(teacher)
    if request.method == "POST":
        subject = db.session.get(Subject, request.form.get("subject_id", type=int))
        student = db.session.get(Student, request.form.get("student_id", type=int))
        try:
            attendance_date = date.fromisoformat(request.form.get("attendance_date", ""))
        except ValueError:
            attendance_date = None
        status = request.form.get("status", "")
        if not subject or subject not in subjects or not student or student not in _students_for(subject) or not attendance_date or status not in {"Present", "Absent", "Leave"}:
            flash("Choose one of your assigned subjects and a student in its class.", "danger")
        elif AttendanceRecord.query.filter_by(student_id=student.id, attendance_date=attendance_date, subject_id=subject.id).first():
            flash("Attendance for that student, date and subject is already recorded.", "warning")
        else:
            db.session.add(
                AttendanceRecord(
                    student_id=student.id,
                    class_section_id=StudentProfile.query.filter_by(student_id=student.id).with_entities(StudentProfile.class_section_id).scalar(),
                    subject_id=subject.id,
                    attendance_date=attendance_date,
                    status=status,
                    marked_by_id=current_user.id,
                )
            )
            db.session.commit()
            flash("Attendance saved.", "success")
            return redirect(url_for("teacher.attendance"))
    records = AttendanceRecord.query.filter_by(marked_by_id=current_user.id).order_by(AttendanceRecord.attendance_date.desc()).limit(150).all()
    return render_template("teacher/attendance.html", subjects=subjects, students_by_subject={s.id: _students_for(s) for s in subjects}, records=records, today=date.today().isoformat())


@teacher_bp.route("/attendance/<int:attendance_id>/correct", methods=["POST"])
@roles_required("teacher")
def correct_attendance(attendance_id):
    entry = db.get_or_404(AttendanceRecord, attendance_id)
    teacher = _teacher()
    if not teacher or entry.marked_by_id != current_user.id or not entry.subject or entry.subject.teacher_id != teacher.id:
        return render_template("403.html"), 403
    status = request.form.get("status", "")
    reason = request.form.get("reason", "").strip()
    if status not in {"Present", "Absent", "Leave"} or not reason:
        flash("Choose a status and explain the correction.", "danger")
    elif status != entry.status:
        db.session.add(AttendanceAudit(attendance_id=entry.id, changed_by_id=current_user.id, previous_status=entry.status, new_status=status, reason=reason))
        entry.status = status
        db.session.commit()
        flash("Attendance correction saved with an audit record.", "success")
    return redirect(url_for("teacher.attendance"))


@teacher_bp.route("/assignments", methods=["GET", "POST"])
@roles_required("teacher")
def assignments():
    teacher = _teacher()
    subjects = _assigned_subjects(teacher)
    if request.method == "POST":
        subject = db.session.get(Subject, request.form.get("subject_id", type=int))
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        due_text = request.form.get("due_at", "").strip()
        due_at = None
        if due_text:
            try:
                due_at = datetime.fromisoformat(due_text)
            except ValueError:
                flash("Enter a valid assignment deadline.", "danger")
                return redirect(url_for("teacher.assignments"))
        if not subject or subject not in subjects or not title:
            flash("Choose an assigned subject and enter a title.", "danger")
        else:
            classes = ClassSection.query.filter_by(course_id=subject.course_id, semester=subject.semester).first()
            db.session.add(Assignment(title=title, description=description or None, subject_id=subject.id, teacher_id=teacher.id if teacher else None, class_section_id=classes.id if classes else None, due_at=due_at))
            db.session.commit()
            flash("Assignment posted.", "success")
            return redirect(url_for("teacher.assignments"))
    assignment_rows = Assignment.query.filter_by(teacher_id=teacher.id).order_by(Assignment.created_at.desc()).all() if teacher else []
    return render_template("teacher/assignments.html", subjects=subjects, assignments=assignment_rows)


@teacher_bp.route("/assignments/<int:assignment_id>/submissions", methods=["GET", "POST"])
@roles_required("teacher")
def assignment_submissions(assignment_id):
    teacher = _teacher()
    assignment = db.get_or_404(Assignment, assignment_id)
    if not teacher or assignment.teacher_id != teacher.id:
        return render_template("403.html"), 403
    if request.method == "POST":
        submission = db.get_or_404(AssignmentSubmission, request.form.get("submission_id", type=int))
        if submission.assignment_id != assignment.id:
            return render_template("403.html"), 403
        raw_marks = request.form.get("marks", "").strip()
        try:
            marks = float(raw_marks) if raw_marks else None
        except ValueError:
            marks = -1
        if marks is not None and not 0 <= marks <= 100:
            flash("Marks must be between 0 and 100.", "danger")
        else:
            submission.marks = marks
            submission.feedback = request.form.get("feedback", "").strip() or None
            db.session.commit()
            flash("Submission feedback saved.", "success")
            return redirect(url_for("teacher.assignment_submissions", assignment_id=assignment.id))
    rows = AssignmentSubmission.query.filter_by(assignment_id=assignment.id).order_by(AssignmentSubmission.submitted_at).all()
    return render_template("teacher/submissions.html", assignment=assignment, submissions=rows)


@teacher_bp.route("/results", methods=["GET", "POST"])
@roles_required("teacher")
def results():
    teacher = _teacher()
    subjects = _assigned_subjects(teacher)
    if request.method == "POST":
        subject = db.session.get(Subject, request.form.get("subject_id", type=int))
        student = db.session.get(Student, request.form.get("student_id", type=int))
        try:
            marks = float(request.form.get("marks", ""))
        except ValueError:
            marks = -1
        if not subject or subject not in subjects or not student or student not in _students_for(subject) or not 0 <= marks <= 100:
            flash("Choose an assigned subject, its student and marks between 0 and 100.", "danger")
        else:
            db.session.add(LegacyResult(student_id=student.id, subject=subject.name, marks=marks))
            db.session.commit()
            flash("Marks saved.", "success")
            return redirect(url_for("teacher.results"))
    subject_names = [subject.name for subject in subjects]
    result_rows = db.session.execute(
        select(LegacyResult, Student.roll_no, Student.name)
        .join(Student, Student.id == LegacyResult.student_id)
        .where(LegacyResult.subject.in_(subject_names))
        .order_by(Student.name)
    ).all() if subject_names else []
    rows = [
        {"id": record.id, "roll_no": roll_no, "name": name, "subject": record.subject, "marks": record.marks}
        for record, roll_no, name in result_rows
    ]
    return render_template("teacher/results.html", subjects=subjects, students_by_subject={s.id: _students_for(s) for s in subjects}, results=rows)


@teacher_bp.route("/leave", methods=["GET", "POST"])
@roles_required("teacher")
def leave():
    teacher = _teacher()
    if not teacher:
        return render_template("teacher/leave.html", teacher=None, requests=[])
    if request.method == "POST":
        try:
            starts_on = date.fromisoformat(request.form.get("starts_on", ""))
            ends_on = date.fromisoformat(request.form.get("ends_on", ""))
        except ValueError:
            starts_on = ends_on = None
        reason = request.form.get("reason", "").strip()
        if not starts_on or not ends_on or ends_on < starts_on or not reason:
            flash("Enter valid dates and a reason for your leave request.", "danger")
        else:
            db.session.add(LeaveRequest(teacher_id=teacher.id, starts_on=starts_on, ends_on=ends_on, reason=reason))
            db.session.commit()
            flash("Leave request submitted.", "success")
            return redirect(url_for("teacher.leave"))
    requests = LeaveRequest.query.filter_by(teacher_id=teacher.id).order_by(LeaveRequest.created_at.desc()).all()
    return render_template("teacher/leave.html", teacher=teacher, requests=requests)
