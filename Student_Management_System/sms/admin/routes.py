import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from flask import abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import (
    AttendanceAudit,
    AttendanceRecord,
    Assignment,
    AssignmentAttachment,
    AssignmentSubmission,
    AuditLog,
    Book,
    BookIssue,
    ClassSection,
    Course,
    Department,
    ExamResult,
    Examination,
    FeeStructure,
    LeaveRequest,
    LegacyResult,
    Notice,
    Notification,
    Payment,
    Role,
    Student,
    StudentFee,
    StudentProfile,
    Subject,
    Teacher,
    TeacherClassAssignment,
    TimetableEntry,
    User,
)
from ..permissions import roles_required
from ..services import download_private_file, save_assignment_file, save_student_photo
from . import admin_bp


def _audit(action, entity, entity_id=None, details=None):
    db.session.add(
        AuditLog(
            actor_id=current_user.id,
            action=action,
            entity_type=entity,
            entity_id=str(entity_id) if entity_id is not None else None,
            details=details,
        )
    )


def _role(name):
    role = Role.query.filter_by(name=name).first()
    if role is None:
        role = Role(name=name, description=f"{name.title()} portal")
        db.session.add(role)
        db.session.flush()
    return role


def _send_notification(user_id, title, body):
    try:
        from ..notifications import create_notification

        create_notification(user_id, title, body)
    except Exception:
        current_app.logger.exception("Could not create notification for user %s", user_id)


def _notify_student_ids(student_ids, title, body):
    if not student_ids:
        return
    user_ids = StudentProfile.query.filter(StudentProfile.student_id.in_(student_ids), StudentProfile.user_id.is_not(None)).with_entities(StudentProfile.user_id).all()
    for (user_id,) in user_ids:
        _send_notification(user_id, title, body)


def _notify_roles(role_names, title, body):
    users = User.query.join(User.roles).filter(Role.name.in_(role_names), User.is_active.is_(True)).distinct().all()
    for user in users:
        _send_notification(user.id, title, body)


def _student_form(student=None):
    return render_template(
        "student_form.html",
        student=student,
        departments=Department.query.order_by(Department.name).all(),
        courses=Course.query.order_by(Course.name).all(),
        classes=ClassSection.query.order_by(ClassSection.course_id, ClassSection.semester, ClassSection.section).all(),
    )


@admin_bp.route("/dashboard")
@roles_required("admin")
def dashboard():
    attendance_today = AttendanceRecord.query.filter_by(attendance_date=date.today()).count()
    paid_total = db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0))) or Decimal("0")
    fee_rows = StudentFee.query.all()
    pending_total = sum((max(Decimal("0"), fee.amount_due - fee.amount_paid) for fee in fee_rows), Decimal("0"))
    recent = Student.query.order_by(Student.id.desc()).limit(5).all()
    current_month = date.today().replace(day=1)
    months = []
    for offset in range(5, -1, -1):
        index = current_month.year * 12 + current_month.month - 1 - offset
        year, month = divmod(index, 12)
        months.append(date(year, month + 1, 1))
    month_counts = {month: 0 for month in months}
    for (admission_date,) in db.session.query(StudentProfile.admission_date).filter(StudentProfile.admission_date >= months[0]).all():
        if admission_date and admission_date.replace(day=1) in month_counts:
            month_counts[admission_date.replace(day=1)] += 1
    growth = [{"label": month.strftime("%b"), "count": month_counts[month]} for month in months]
    department_rows = db.session.query(Department.name, func.count(StudentProfile.student_id)).join(
        StudentProfile, StudentProfile.department_id == Department.id
    ).group_by(Department.id, Department.name).order_by(func.count(StudentProfile.student_id).desc()).limit(6).all()
    departments_chart = [{"label": name, "count": count} for name, count in department_rows]
    unassigned_count = StudentProfile.query.filter(StudentProfile.department_id.is_(None)).count()
    if unassigned_count:
        departments_chart.append({"label": "Unassigned", "count": unassigned_count})
    return render_template(
        "dashboard.html",
        total=Student.query.count(),
        present=AttendanceRecord.query.filter_by(status="Present").count(),
        absent=AttendanceRecord.query.filter_by(status="Absent").count(),
        attendance_today=attendance_today,
        teacher_count=Teacher.query.count(),
        course_count=Course.query.count(),
        department_count=Department.query.count(),
        paid_total=paid_total,
        pending_total=pending_total,
        recent=recent,
        growth=growth,
        departments_chart=departments_chart,
    )


@admin_bp.route("/students")
@roles_required("admin")
def students():
    q = request.args.get("q", "").strip()
    query = Student.query
    department_id = request.args.get("department_id", type=int)
    course_id = request.args.get("course_id", type=int)
    class_section_id = request.args.get("class_section_id", type=int)
    status = request.args.get("status", "").strip()
    semester = request.args.get("semester", "").strip()
    if department_id or course_id or class_section_id or status or semester:
        query = query.outerjoin(StudentProfile, StudentProfile.student_id == Student.id)
    if q:
        pattern = f"%{q}%"
        query = query.filter(or_(Student.roll_no.ilike(pattern), Student.name.ilike(pattern), Student.course.ilike(pattern)))
    if department_id:
        query = query.filter(StudentProfile.department_id == department_id)
    if course_id:
        course = db.session.get(Course, course_id)
        query = query.filter(or_(StudentProfile.course_id == course_id, Student.course == course.name if course else Student.id == -1))
    if class_section_id:
        query = query.filter(StudentProfile.class_section_id == class_section_id)
    if status in {"Active", "Inactive"}:
        query = query.filter(StudentProfile.status == status)
    if semester:
        query = query.filter(Student.semester == semester)
    pagination = query.order_by(Student.name).paginate(page=request.args.get("page", 1, type=int) or 1, per_page=25, error_out=False)
    semesters = [value for (value,) in db.session.query(Student.semester).distinct().order_by(Student.semester) if value]
    return render_template("students.html", students=pagination.items, pagination=pagination, q=q, departments=Department.query.order_by(Department.name).all(), courses=Course.query.order_by(Course.name).all(), classes=ClassSection.query.order_by(ClassSection.course_id, ClassSection.semester, ClassSection.section).all(), semesters=semesters, department_id=department_id, course_id=course_id, class_section_id=class_section_id, status=status, semester=semester)


@admin_bp.route("/students/add", methods=["GET", "POST"])
@roles_required("admin")
def add_student():
    if request.method == "POST":
        roll_no = request.form.get("roll_no", "").strip().upper()
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower() or None
        password = request.form.get("student_password", "")
        department_id = request.form.get("department_id", type=int) or None
        course_id = request.form.get("course_id", type=int) or None
        class_section_id = request.form.get("class_section_id", type=int) or None
        status = request.form.get("status", "Active")
        if not roll_no or not name:
            flash("Roll number and student name are required.", "danger")
        elif len(password) < 12 and password:
            flash("A student account password must contain at least 12 characters.", "danger")
        elif status not in {"Active", "Inactive"}:
            flash("Choose a valid student status.", "danger")
        elif (department_id and not db.session.get(Department, department_id)) or (course_id and not db.session.get(Course, course_id)) or (class_section_id and not db.session.get(ClassSection, class_section_id)):
            flash("Choose valid department, course and class records.", "danger")
        else:
            try:
                admission_date = date.fromisoformat(request.form.get("admission_date", "")) if request.form.get("admission_date") else None
            except ValueError:
                flash("Enter a valid admission date.", "danger")
                return _student_form()
            try:
                student = Student(
                    roll_no=roll_no,
                    name=name,
                    email=email,
                    course=request.form.get("course", "").strip() or None,
                    semester=request.form.get("semester", "").strip() or None,
                    phone=request.form.get("phone", "").strip() or None,
                )
                db.session.add(student)
                db.session.flush()
                profile = StudentProfile(
                    department_id=department_id,
                    course_id=course_id,
                    class_section_id=class_section_id,
                    admission_date=admission_date,
                    guardian_name=request.form.get("guardian_name", "").strip() or None,
                    guardian_phone=request.form.get("guardian_phone", "").strip() or None,
                    address=request.form.get("address", "").strip() or None,
                    status=status,
                )
                if profile.class_section_id:
                    section = db.session.get(ClassSection, profile.class_section_id)
                    if section:
                        profile.course_id = section.course_id
                        profile.department_id = section.course.department_id
                        student.course = section.course.name
                        student.semester = section.semester
                elif profile.course_id:
                    selected_course = db.session.get(Course, profile.course_id)
                    if selected_course:
                        profile.department_id = selected_course.department_id
                if password:
                    account = User(username=roll_no, email=email)
                    account.set_password(password)
                    account.roles.append(_role("student"))
                    db.session.add(account)
                    db.session.flush()
                    profile.user_id = account.id
                photo_upload = request.files.get("photo")
                if photo_upload and photo_upload.filename:
                    profile.photo_filename = save_student_photo(photo_upload)
                student.profile = profile
                _audit("create", "student", student.id, f"Created student {roll_no}")
                db.session.commit()
                flash("Student saved successfully.", "success")
                return redirect(url_for("admin.students"))
            except (ValueError, RuntimeError) as exc:
                db.session.rollback()
                flash(str(exc), "danger")
            except IntegrityError:
                db.session.rollback()
                flash("That roll number or account already exists.", "danger")
    return _student_form()


@admin_bp.route("/students/<int:student_id>/edit", methods=["GET", "POST"])
@roles_required("admin")
def edit_student(student_id):
    student = db.get_or_404(Student, student_id)
    if request.method == "POST":
        password = request.form.get("student_password", "")
        student.roll_no = request.form.get("roll_no", "").strip().upper()
        student.name = request.form.get("name", "").strip()
        student.email = request.form.get("email", "").strip().lower() or None
        student.course = request.form.get("course", "").strip() or None
        student.semester = request.form.get("semester", "").strip() or None
        student.phone = request.form.get("phone", "").strip() or None
        department_id = request.form.get("department_id", type=int) or None
        course_id = request.form.get("course_id", type=int) or None
        class_section_id = request.form.get("class_section_id", type=int) or None
        try:
            admission_date = date.fromisoformat(request.form.get("admission_date", "")) if request.form.get("admission_date") else None
        except ValueError:
            flash("Enter a valid admission date.", "danger")
            return _student_form(student)
        if not student.roll_no or not student.name:
            flash("Roll number and student name are required.", "danger")
        elif password and len(password) < 12:
            flash("A student account password must contain at least 12 characters.", "danger")
            return _student_form(student)
        elif request.form.get("status", "Active") not in {"Active", "Inactive"}:
            flash("Choose a valid student status.", "danger")
            return _student_form(student)
        elif (department_id and not db.session.get(Department, department_id)) or (course_id and not db.session.get(Course, course_id)) or (class_section_id and not db.session.get(ClassSection, class_section_id)):
            flash("Choose valid department, course and class records.", "danger")
            return _student_form(student)
        else:
            try:
                if student.profile is None:
                    student.profile = StudentProfile(student=student)
                student.profile.department_id = department_id
                student.profile.course_id = course_id
                student.profile.class_section_id = class_section_id
                student.profile.admission_date = admission_date
                student.profile.guardian_name = request.form.get("guardian_name", "").strip() or None
                student.profile.guardian_phone = request.form.get("guardian_phone", "").strip() or None
                student.profile.address = request.form.get("address", "").strip() or None
                student.profile.status = request.form.get("status", "Active")
                photo_upload = request.files.get("photo")
                if photo_upload and photo_upload.filename:
                    student.profile.photo_filename = save_student_photo(photo_upload)
                if student.profile.user:
                    student.profile.user.is_active = student.profile.status == "Active"
                elif password:
                    account = User(username=student.roll_no, email=student.email)
                    account.set_password(password)
                    account.roles.append(_role("student"))
                    db.session.add(account)
                    db.session.flush()
                    student.profile.user_id = account.id
                if student.profile.class_section_id:
                    section = db.session.get(ClassSection, student.profile.class_section_id)
                    if section:
                        student.profile.course_id = section.course_id
                        student.profile.department_id = section.course.department_id
                        student.course = section.course.name
                        student.semester = section.semester
                elif student.profile.course_id:
                    selected_course = db.session.get(Course, student.profile.course_id)
                    if selected_course:
                        student.profile.department_id = selected_course.department_id
                if student.profile and student.profile.user:
                    student.profile.user.username = student.roll_no
                    student.profile.user.email = student.email
                _audit("update", "student", student.id, f"Updated student {student.roll_no}")
                db.session.commit()
                flash("Student details updated.", "success")
                return redirect(url_for("admin.students"))
            except (ValueError, RuntimeError) as exc:
                db.session.rollback()
                flash(str(exc), "danger")
            except IntegrityError:
                db.session.rollback()
                flash("That roll number or email is already in use.", "danger")
    return _student_form(student)


@admin_bp.route("/students/<int:student_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_student(student_id):
    student = db.get_or_404(Student, student_id)
    roll_no = student.roll_no
    profile = student.profile
    if profile and profile.user:
        db.session.delete(profile.user)
    for model in (AttendanceRecord, LegacyResult):
        model.query.filter_by(student_id=student.id).delete(synchronize_session=False)
    _audit("delete", "student", student.id, f"Deleted student {roll_no}")
    db.session.delete(student)
    db.session.commit()
    flash("Student record deleted.", "info")
    return redirect(url_for("admin.students"))


@admin_bp.route("/students/<int:student_id>/photo")
@roles_required("admin")
def student_photo(student_id):
    student = db.get_or_404(Student, student_id)
    if not student.profile or not student.profile.photo_filename:
        abort(404)
    result = download_private_file(student.profile.photo_filename, "student-photo.jpg", "image/jpeg", as_attachment=False)
    return result if result else ("", 404)


@admin_bp.route("/teachers", methods=["GET", "POST"])
@roles_required("admin")
def teachers():
    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip().upper()
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower() or None
        password = request.form.get("password", "")
        if not employee_id or not name or len(password) < 12:
            flash("Employee ID, name and a password of at least 12 characters are required.", "danger")
        else:
            teacher = Teacher(
                employee_id=employee_id,
                name=name,
                email=email,
                phone=request.form.get("phone", "").strip() or None,
                department_id=request.form.get("department_id", type=int) or None,
            )
            account = User(username=employee_id, email=email)
            account.set_password(password)
            account.roles.append(_role("teacher"))
            teacher.user = account
            db.session.add(teacher)
            _audit("create", "teacher", employee_id, f"Created teacher {employee_id}")
            try:
                db.session.commit()
                flash("Teacher account created. Share the password securely with the teacher.", "success")
                return redirect(url_for("admin.teachers"))
            except IntegrityError:
                db.session.rollback()
                flash("That employee ID or email is already registered.", "danger")
    return render_template("teachers.html", teachers=Teacher.query.order_by(Teacher.name).all(), departments=Department.query.order_by(Department.name).all())


@admin_bp.route("/teachers/<int:teacher_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_teacher(teacher_id):
    teacher = db.get_or_404(Teacher, teacher_id)
    if teacher.user:
        db.session.delete(teacher.user)
    _audit("delete", "teacher", teacher.id, f"Deleted teacher {teacher.employee_id}")
    db.session.delete(teacher)
    db.session.commit()
    flash("Teacher record deleted.", "info")
    return redirect(url_for("admin.teachers"))


@admin_bp.route("/users")
@roles_required("admin")
def users():
    return render_template("admin/users.html", users=User.query.order_by(User.username).all())


@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@roles_required("admin")
def toggle_user(user_id):
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("You cannot deactivate your own active account.", "danger")
    elif user.is_active and user.has_role("admin") and User.query.join(User.roles).filter(Role.name == "admin", User.is_active.is_(True)).count() <= 1:
        flash("The last active administrator cannot be deactivated.", "danger")
    else:
        user.is_active = not user.is_active
        _audit("activate" if user.is_active else "deactivate", "user", user.id, user.username)
        db.session.commit()
        flash("Account status updated.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/departments", methods=["GET", "POST"])
@roles_required("admin")
def departments():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()
        if not name or not code:
            flash("Department name and code are required.", "danger")
        else:
            db.session.add(Department(name=name, code=code, description=request.form.get("description", "").strip() or None))
            try:
                db.session.commit()
                flash("Department added.", "success")
                return redirect(url_for("admin.departments"))
            except IntegrityError:
                db.session.rollback()
                flash("A department with that name or code already exists.", "danger")
    return render_template("departments.html", departments=Department.query.order_by(Department.name).all())


@admin_bp.route("/departments/<int:department_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_department(department_id):
    department = db.get_or_404(Department, department_id)
    if Course.query.filter_by(department_id=department.id).first() or Teacher.query.filter_by(department_id=department.id).first():
        flash("Move its courses and teachers before deleting this department.", "warning")
    else:
        db.session.delete(department)
        db.session.commit()
        flash("Department deleted.", "info")
    return redirect(url_for("admin.departments"))


@admin_bp.route("/courses", methods=["GET", "POST"])
@roles_required("admin")
def courses():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        code = request.form.get("code", "").strip().upper()
        department_id = request.form.get("department_id", type=int)
        duration = request.form.get("duration_semesters", type=int)
        department = db.session.get(Department, department_id) if department_id else None
        if not name or not code or not department or not duration or duration < 1 or duration > 16:
            flash("Enter a course name, code, department and valid semester count.", "danger")
        else:
            db.session.add(Course(name=name, code=code, department_id=department.id, duration_semesters=duration))
            try:
                db.session.commit()
                flash("Course added.", "success")
                return redirect(url_for("admin.courses"))
            except IntegrityError:
                db.session.rollback()
                flash("That course code is already used in this department.", "danger")
    return render_template("courses.html", courses=Course.query.order_by(Course.name).all(), departments=Department.query.order_by(Department.name).all())


@admin_bp.route("/classes", methods=["GET", "POST"])
@roles_required("admin")
def classes():
    if request.method == "POST":
        course_id = request.form.get("course_id", type=int)
        semester = request.form.get("semester", "").strip()
        section = request.form.get("section", "A").strip().upper()
        if not db.session.get(Course, course_id) or not semester or not section:
            flash("Choose a course and enter a semester and section.", "danger")
        else:
            db.session.add(ClassSection(course_id=course_id, semester=semester, section=section))
            try:
                db.session.commit()
                flash("Class section added.", "success")
                return redirect(url_for("admin.classes"))
            except IntegrityError:
                db.session.rollback()
                flash("That course, semester and section already exists.", "danger")
    return render_template("classes.html", classes=ClassSection.query.order_by(ClassSection.course_id, ClassSection.semester, ClassSection.section).all(), courses=Course.query.order_by(Course.name).all())


@admin_bp.route("/subjects", methods=["GET", "POST"])
@roles_required("admin")
def subjects():
    if request.method == "POST":
        if request.form.get("action") == "assign_class":
            subject = db.session.get(Subject, request.form.get("subject_id", type=int))
            teacher = db.session.get(Teacher, request.form.get("teacher_id", type=int))
            class_section = db.session.get(ClassSection, request.form.get("class_section_id", type=int))
            if not subject or not teacher or not class_section or class_section.course_id != subject.course_id or class_section.semester != subject.semester:
                flash("Choose a valid teacher, subject and matching course section.", "danger")
            elif subject.teacher_id not in {None, teacher.id}:
                flash("Choose the teacher already assigned to this subject, or update its subject assignment first.", "danger")
            else:
                subject.teacher_id = teacher.id
                db.session.add(TeacherClassAssignment(teacher_id=teacher.id, subject_id=subject.id, class_section_id=class_section.id))
                try:
                    db.session.commit()
                    flash("Teacher assigned to that class section.", "success")
                    return redirect(url_for("admin.subjects"))
                except IntegrityError:
                    db.session.rollback()
                    flash("That teacher already has this subject section.", "info")
            return redirect(url_for("admin.subjects"))
        code = request.form.get("code", "").strip().upper()
        name = request.form.get("name", "").strip()
        course_id = request.form.get("course_id", type=int)
        semester = request.form.get("semester", "").strip()
        teacher_id = request.form.get("teacher_id", type=int) or None
        if not code or not name or not db.session.get(Course, course_id) or not semester or (teacher_id and not db.session.get(Teacher, teacher_id)):
            flash("Complete the subject code, name, course and semester.", "danger")
        else:
            db.session.add(Subject(code=code, name=name, course_id=course_id, semester=semester, teacher_id=teacher_id))
            try:
                db.session.commit()
                flash("Subject added and teacher assignment saved.", "success")
                return redirect(url_for("admin.subjects"))
            except IntegrityError:
                db.session.rollback()
                flash("That subject code already exists for this course and semester.", "danger")
    return render_template("subjects.html", subjects=Subject.query.order_by(Subject.name).all(), courses=Course.query.order_by(Course.name).all(), teachers=Teacher.query.filter_by(is_active=True).order_by(Teacher.name).all(), classes=ClassSection.query.order_by(ClassSection.course_id, ClassSection.semester, ClassSection.section).all(), teacher_class_assignments=TeacherClassAssignment.query.order_by(TeacherClassAssignment.id.desc()).all())


@admin_bp.route("/attendance", methods=["GET", "POST"])
@roles_required("admin")
def attendance():
    if request.method == "POST":
        student_id = request.form.get("student_id", type=int)
        subject_id = request.form.get("subject_id", type=int) or None
        raw_date = request.form.get("attendance_date", "")
        status = request.form.get("status", "")
        student = db.session.get(Student, student_id) if student_id else None
        try:
            attendance_date = date.fromisoformat(raw_date)
        except ValueError:
            attendance_date = None
        if not student or not attendance_date or status not in {"Present", "Absent", "Leave"}:
            flash("Choose a student, valid date and attendance status.", "danger")
        elif subject_id and not db.session.get(Subject, subject_id):
            flash("Choose a valid subject.", "danger")
        elif AttendanceRecord.query.filter_by(student_id=student.id, attendance_date=attendance_date, subject_id=subject_id).first():
            flash("Attendance for that student, date and subject is already recorded.", "warning")
        else:
            db.session.add(AttendanceRecord(student_id=student.id, attendance_date=attendance_date, subject_id=subject_id, status=status, marked_by_id=current_user.id))
            _audit("create", "attendance", student.id, f"{status} on {attendance_date.isoformat()}")
            db.session.commit()
            flash("Attendance saved.", "success")
            return redirect(url_for("admin.attendance"))
    pagination = AttendanceRecord.query.order_by(AttendanceRecord.attendance_date.desc(), AttendanceRecord.id.desc()).paginate(page=max(1, request.args.get("page", 1, type=int) or 1), per_page=50, error_out=False)
    return render_template("attendance.html", students=Student.query.order_by(Student.name).all(), subjects=Subject.query.order_by(Subject.name).all(), records=pagination.items, pagination=pagination, today=date.today().isoformat())


@admin_bp.route("/attendance/<int:attendance_id>/correct", methods=["POST"])
@roles_required("admin")
def correct_attendance(attendance_id):
    entry = db.get_or_404(AttendanceRecord, attendance_id)
    new_status = request.form.get("status", "")
    reason = request.form.get("reason", "").strip()
    if new_status not in {"Present", "Absent", "Leave"} or not reason:
        flash("Choose a status and provide a correction reason.", "danger")
    elif new_status != entry.status:
        db.session.add(AttendanceAudit(attendance_id=entry.id, changed_by_id=current_user.id, previous_status=entry.status, new_status=new_status, reason=reason))
        entry.status = new_status
        _audit("correct", "attendance", entry.id, reason)
        db.session.commit()
        flash("Attendance correction saved in the audit history.", "success")
    return redirect(url_for("admin.attendance"))


@admin_bp.route("/attendance/audit")
@roles_required("admin")
def attendance_audit():
    pagination = AttendanceAudit.query.order_by(AttendanceAudit.changed_at.desc()).paginate(page=max(1, request.args.get("page", 1, type=int) or 1), per_page=50, error_out=False)
    return render_template("admin/attendance_audit.html", entries=pagination.items, pagination=pagination)


@admin_bp.route("/results", methods=["GET", "POST"])
@roles_required("admin")
def results():
    if request.method == "POST":
        student_id = request.form.get("student_id", type=int)
        subject = request.form.get("subject", "").strip()
        raw_marks = request.form.get("marks", "")
        student = db.session.get(Student, student_id) if student_id else None
        try:
            marks = float(raw_marks)
        except ValueError:
            marks = -1
        if not student or not subject or not 0 <= marks <= 100:
            flash("Choose a student, subject and marks between 0 and 100.", "danger")
        else:
            db.session.add(LegacyResult(student_id=student.id, subject=subject, marks=marks))
            _audit("create", "result", student.id, f"Added {subject} marks")
            db.session.commit()
            flash("Result added.", "success")
            return redirect(url_for("admin.results"))
    result_rows = db.session.execute(
        select(LegacyResult, Student.roll_no, Student.name)
        .join(Student, Student.id == LegacyResult.student_id)
        .order_by(Student.name, LegacyResult.subject)
    ).all()
    rows = [
        {"id": record.id, "roll_no": roll_no, "name": name, "subject": record.subject, "marks": record.marks}
        for record, roll_no, name in result_rows
    ]
    return render_template("results.html", students=Student.query.order_by(Student.name).all(), results=rows)


@admin_bp.route("/results/<int:result_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_result(result_id):
    result = db.get_or_404(LegacyResult, result_id)
    _audit("delete", "result", result.id, result.subject)
    db.session.delete(result)
    db.session.commit()
    flash("Result entry deleted.", "info")
    return redirect(url_for("admin.results"))


@admin_bp.route("/fees", methods=["GET", "POST"])
@roles_required("admin")
def fees():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        course_id = request.form.get("course_id", type=int) or None
        raw_amount = request.form.get("amount", "")
        try:
            amount = Decimal(raw_amount).quantize(Decimal("0.01"))
            due_date = date.fromisoformat(request.form.get("due_date", "")) if request.form.get("due_date") else None
        except (InvalidOperation, ValueError):
            amount = Decimal("0")
            due_date = None
        if not amount.is_finite():
            amount = Decimal("0")
        if not name or amount <= 0 or (course_id and not db.session.get(Course, course_id)):
            flash("Enter a fee name, positive amount and valid course.", "danger")
        else:
            db.session.add(FeeStructure(name=name, course_id=course_id, amount=amount, due_date=due_date, semester=request.form.get("semester", "").strip() or None))
            db.session.commit()
            flash("Fee structure created. Assign it to students to add it to their ledger.", "success")
            return redirect(url_for("admin.fees"))
    ledger_pagination = StudentFee.query.order_by(StudentFee.id.desc()).paginate(page=max(1, request.args.get("page", 1, type=int) or 1), per_page=50, error_out=False)
    return render_template("admin/fees.html", structures=FeeStructure.query.order_by(FeeStructure.id.desc()).all(), fees=ledger_pagination.items, ledger_pagination=ledger_pagination, courses=Course.query.order_by(Course.name).all())


@admin_bp.route("/fees/<int:fee_id>/assign", methods=["POST"])
@roles_required("admin")
def assign_fee(fee_id):
    structure = db.get_or_404(FeeStructure, fee_id)
    query = Student.query
    if structure.course_id:
        course = db.session.get(Course, structure.course_id)
        profile_ids = StudentProfile.query.filter_by(course_id=structure.course_id).with_entities(StudentProfile.student_id)
        query = query.filter(or_(Student.id.in_(profile_ids), Student.course == course.name if course else Student.id == -1))
    if structure.semester:
        query = query.filter(Student.semester == structure.semester)
    target_students = query.all()
    assigned = 0
    assigned_student_ids = []
    for student in target_students:
        if not StudentFee.query.filter_by(student_id=student.id, fee_structure_id=structure.id).first():
            db.session.add(StudentFee(student_id=student.id, fee_structure_id=structure.id, amount_due=structure.amount))
            assigned += 1
            assigned_student_ids.append(student.id)
    db.session.commit()
    _notify_student_ids(assigned_student_ids, "New fee assigned", f"{structure.name} (₹{structure.amount}) has been added to your fee ledger.")
    flash(f"Fee assigned to {assigned} student(s).", "success")
    return redirect(url_for("admin.fees"))


@admin_bp.route("/fees/payments", methods=["POST"])
@roles_required("admin")
def record_payment():
    fee = db.session.get(StudentFee, request.form.get("student_fee_id", type=int))
    try:
        amount = Decimal(request.form.get("amount", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        amount = Decimal("0")
    if not amount.is_finite():
        amount = Decimal("0")
    reference = request.form.get("reference", "").strip() or None
    method = request.form.get("method", "Manual")
    if not fee or amount <= 0 or method not in {"Manual", "Bank transfer", "Cheque"}:
        flash("Choose a fee and enter a positive, verified payment amount.", "danger")
    elif amount > fee.amount_due - fee.amount_paid:
        flash("Payment exceeds the remaining balance.", "danger")
    else:
        db.session.add(Payment(student_fee_id=fee.id, amount=amount, reference=reference, method=method, recorded_by_id=current_user.id))
        try:
            db.session.commit()
            flash("Payment record saved. No gateway payment was processed.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("That payment reference has already been recorded.", "danger")
    return redirect(url_for("admin.fees"))


@admin_bp.route("/payments/<int:payment_id>/receipt")
@roles_required("admin")
def payment_receipt(payment_id):
    payment = db.get_or_404(Payment, payment_id)
    return render_template("receipt.html", payment=payment)


@admin_bp.route("/exams", methods=["GET", "POST"])
@roles_required("admin")
def exams():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        subject = db.session.get(Subject, request.form.get("subject_id", type=int))
        try:
            exam_date = date.fromisoformat(request.form.get("exam_date", ""))
            max_marks = Decimal(request.form.get("max_marks", "100")).quantize(Decimal("0.01"))
        except (ValueError, InvalidOperation):
            exam_date, max_marks = None, Decimal("0")
        if not max_marks.is_finite():
            max_marks = Decimal("0")
        if not name or not subject or not exam_date or max_marks <= 0:
            flash("Complete the exam name, subject, date and positive maximum marks.", "danger")
        else:
            db.session.add(Examination(name=name, subject_id=subject.id, exam_date=exam_date, max_marks=max_marks))
            db.session.commit()
            flash("Examination created.", "success")
            return redirect(url_for("admin.exams"))
    return render_template("admin/exams.html", exams=Examination.query.order_by(Examination.exam_date.desc()).all(), subjects=Subject.query.order_by(Subject.name).all(), students=Student.query.order_by(Student.name).all())


@admin_bp.route("/exams/<int:exam_id>/marks", methods=["POST"])
@roles_required("admin")
def save_exam_mark(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    student = db.session.get(Student, request.form.get("student_id", type=int))
    try:
        marks = Decimal(request.form.get("marks", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        marks = Decimal("-1")
    if not marks.is_finite():
        marks = Decimal("-1")
    if not student or marks < 0 or marks > exam.max_marks:
        flash("Choose a student and enter marks from 0 to the exam maximum.", "danger")
    else:
        result = ExamResult.query.filter_by(exam_id=exam.id, student_id=student.id).first()
        if result is None:
            result = ExamResult(exam_id=exam.id, student_id=student.id, marks=marks, entered_by_id=current_user.id)
            db.session.add(result)
        else:
            result.marks = marks
            result.entered_by_id = current_user.id
        db.session.commit()
        flash("Exam marks saved.", "success")
    return redirect(url_for("admin.exams"))


@admin_bp.route("/exams/<int:exam_id>/publish", methods=["POST"])
@roles_required("admin")
def publish_exam(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    exam.published = not exam.published
    db.session.commit()
    if exam.published:
        profiles = StudentProfile.query.join(ClassSection, StudentProfile.class_section_id == ClassSection.id).filter(
            ClassSection.course_id == exam.subject.course_id,
            ClassSection.semester == exam.subject.semester,
        ).all()
        _notify_student_ids([profile.student_id for profile in profiles], f"Results published: {exam.name}", f"Results for {exam.subject.name} are now available in your student portal.")
    flash("Results published." if exam.published else "Results hidden from student portals.", "success")
    return redirect(url_for("admin.exams"))


@admin_bp.route("/notices", methods=["GET", "POST"])
@roles_required("admin")
def notices():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        audience = request.form.get("audience", "all")
        if not title or not body or audience not in {"all", "student", "teacher"}:
            flash("Enter a title, message and valid audience.", "danger")
        else:
            db.session.add(Notice(title=title, body=body, audience=audience, author_id=current_user.id))
            db.session.commit()
            role_names = ["student", "teacher"] if audience == "all" else [audience]
            _notify_roles(role_names, f"New notice: {title}", body[:500])
            flash("Notice published.", "success")
            return redirect(url_for("admin.notices"))
    return render_template("admin/notices.html", notices=Notice.query.order_by(Notice.created_at.desc()).all())


@admin_bp.route("/notices/<int:notice_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_notice(notice_id):
    notice = db.get_or_404(Notice, notice_id)
    db.session.delete(notice)
    db.session.commit()
    flash("Notice deleted.", "info")
    return redirect(url_for("admin.notices"))


@admin_bp.route("/leave", methods=["GET", "POST"])
@roles_required("admin")
def leave_requests():
    if request.method == "POST":
        item = db.get_or_404(LeaveRequest, request.form.get("request_id", type=int))
        status = request.form.get("status", "")
        if status not in {"Approved", "Rejected"}:
            flash("Choose approve or reject.", "danger")
        else:
            item.status = status
            item.reviewed_by_id = current_user.id
            item.reviewed_at = datetime.now().astimezone()
            db.session.commit()
            if item.student_id:
                profile = StudentProfile.query.filter_by(student_id=item.student_id).first()
                if profile and profile.user_id:
                    _send_notification(profile.user_id, f"Leave request {status.lower()}", f"Your leave request for {item.starts_on} to {item.ends_on} was {status.lower()}.")
            elif item.teacher and item.teacher.user_id:
                _send_notification(item.teacher.user_id, f"Leave request {status.lower()}", f"Your leave request for {item.starts_on} to {item.ends_on} was {status.lower()}.")
            flash(f"Leave request {status.lower()}.", "success")
            return redirect(url_for("admin.leave_requests"))
    requests = LeaveRequest.query.order_by(LeaveRequest.created_at.desc()).all()
    return render_template("admin/leave.html", requests=requests)


@admin_bp.route("/reports")
@roles_required("admin")
def reports():
    students = Student.query.order_by(Student.name).all()
    attendance_rows = []
    for student in students:
        total = AttendanceRecord.query.filter_by(student_id=student.id).count()
        present = AttendanceRecord.query.filter_by(student_id=student.id, status="Present").count()
        attendance_rows.append({"student": student, "total": total, "present": present, "percentage": round(present * 100 / total, 1) if total else 0})
    return render_template("admin/reports.html", attendance_rows=attendance_rows, student_count=len(students), teacher_count=Teacher.query.count(), fees=StudentFee.query.all())


@admin_bp.route("/reports/attendance.csv")
@roles_required("admin")
def attendance_csv():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Roll number", "Student", "Subject", "Status", "Marked by"])
    records = AttendanceRecord.query.order_by(AttendanceRecord.attendance_date, AttendanceRecord.student_id).all()
    for record in records:
        writer.writerow([record.attendance_date.isoformat(), record.student.roll_no, record.student.name, record.subject.name if record.subject else "General", record.status, record.marked_by.username if record.marked_by else ""])
    return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv", as_attachment=True, download_name="attendance-report.csv")


@admin_bp.route("/reports/<report_type>.csv")
@roles_required("admin")
def report_csv(report_type):
    output = io.StringIO()
    writer = csv.writer(output)
    if report_type == "students":
        writer.writerow(["Roll number", "Name", "Email", "Phone", "Course", "Semester", "Section", "Department", "Status"])
        for student in Student.query.order_by(Student.name).all():
            profile = student.profile
            writer.writerow([student.roll_no, student.name, student.email or "", student.phone or "", profile.course.name if profile and profile.course else student.course or "", profile.class_section.semester if profile and profile.class_section else student.semester or "", profile.class_section.section if profile and profile.class_section else "", profile.department.name if profile and profile.department else "", profile.status if profile else "Active"])
    elif report_type == "fees":
        writer.writerow(["Roll number", "Student", "Fee", "Due date", "Amount due", "Amount paid", "Balance", "Status"])
        for fee in StudentFee.query.order_by(StudentFee.id).all():
            writer.writerow([fee.student.roll_no, fee.student.name, fee.fee_structure.name, fee.fee_structure.due_date or "", fee.amount_due, fee.amount_paid, max(Decimal("0.00"), fee.amount_due - fee.amount_paid), fee.payment_status])
    elif report_type == "results":
        writer.writerow(["Roll number", "Student", "Exam", "Subject", "Exam date", "Marks", "Maximum", "Percent", "Grade", "Published"])
        for result in ExamResult.query.join(Examination).order_by(Examination.exam_date, ExamResult.student_id).all():
            writer.writerow([result.student.roll_no, result.student.name, result.exam.name, result.exam.subject.name, result.exam.exam_date, result.marks, result.exam.max_marks, f"{result.percentage:.1f}%", result.grade, result.exam.published])
    else:
        abort(404)
    return send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv", as_attachment=True, download_name=f"{report_type}-report.csv")


@admin_bp.route("/library", methods=["GET", "POST"])
@roles_required("admin")
def library():
    action = request.form.get("action", "")
    if request.method == "POST" and action == "add_book":
        title = request.form.get("title", "").strip()
        author = request.form.get("author", "").strip()
        isbn = request.form.get("isbn", "").strip() or None
        copies = request.form.get("total_copies", type=int)
        if not title or not author or not copies or copies < 1:
            flash("Enter a title, author and at least one copy.", "danger")
        else:
            db.session.add(Book(title=title, author=author, isbn=isbn, total_copies=copies))
            try:
                db.session.commit()
                flash("Book added to the library.", "success")
                return redirect(url_for("admin.library"))
            except IntegrityError:
                db.session.rollback()
                flash("That ISBN is already in the library.", "danger")
    elif request.method == "POST" and action == "issue_book":
        book = db.session.get(Book, request.form.get("book_id", type=int))
        student = db.session.get(Student, request.form.get("student_id", type=int))
        try:
            due_on = date.fromisoformat(request.form.get("due_on", ""))
        except ValueError:
            due_on = None
        active_issues = BookIssue.query.filter_by(book_id=book.id, returned_on=None).count() if book else 0
        if not book or not student or not due_on or active_issues >= book.total_copies:
            flash("Choose a student and an available book with a valid due date.", "danger")
        else:
            db.session.add(BookIssue(book_id=book.id, student_id=student.id, due_on=due_on))
            db.session.commit()
            flash("Book issue recorded.", "success")
            return redirect(url_for("admin.library"))
    books = Book.query.order_by(Book.title).all()
    inventory = [{"book": book, "issued": BookIssue.query.filter_by(book_id=book.id, returned_on=None).count()} for book in books]
    issues = BookIssue.query.filter_by(returned_on=None).order_by(BookIssue.due_on).all()
    return render_template("admin/library.html", inventory=inventory, issues=issues, students=Student.query.order_by(Student.name).all())


@admin_bp.route("/library/issues/<int:issue_id>/return", methods=["POST"])
@roles_required("admin")
def return_book(issue_id):
    issue = db.get_or_404(BookIssue, issue_id)
    if issue.returned_on is None:
        issue.returned_on = date.today()
        db.session.commit()
        flash("Book return recorded.", "success")
    return redirect(url_for("admin.library"))


@admin_bp.route("/timetable", methods=["GET", "POST"])
@roles_required("admin")
def timetable():
    if request.method == "POST":
        class_section = db.session.get(ClassSection, request.form.get("class_section_id", type=int))
        subject = db.session.get(Subject, request.form.get("subject_id", type=int))
        teacher_id = request.form.get("teacher_id", type=int) or None
        weekday = request.form.get("weekday", type=int)
        starts_at = request.form.get("starts_at", "")
        ends_at = request.form.get("ends_at", "")
        try:
            start_time = datetime.strptime(starts_at, "%H:%M").time()
            end_time = datetime.strptime(ends_at, "%H:%M").time()
        except ValueError:
            start_time = end_time = None
        if not class_section or not subject or weekday not in range(7) or not start_time or not end_time or start_time >= end_time or (teacher_id and not db.session.get(Teacher, teacher_id)):
            flash("Enter a valid class, subject, day and time range.", "danger")
        elif subject.course_id != class_section.course_id or subject.semester != class_section.semester:
            flash("That subject is not part of this class section.", "danger")
        else:
            conflict_query = TimetableEntry.query.filter(
                TimetableEntry.weekday == weekday,
                TimetableEntry.starts_at < ends_at,
                TimetableEntry.ends_at > starts_at,
            )
            conflict = conflict_query.filter(
                or_(TimetableEntry.class_section_id == class_section.id, (TimetableEntry.teacher_id == teacher_id) if teacher_id else TimetableEntry.id == -1)
            ).first()
            if conflict:
                flash("That time overlaps an existing class or teacher entry.", "danger")
            else:
                db.session.add(TimetableEntry(class_section_id=class_section.id, subject_id=subject.id, teacher_id=teacher_id, weekday=weekday, starts_at=starts_at, ends_at=ends_at, room=request.form.get("room", "").strip() or None))
                db.session.commit()
                flash("Timetable entry added.", "success")
                return redirect(url_for("admin.timetable"))
    return render_template("admin/timetable.html", entries=TimetableEntry.query.order_by(TimetableEntry.weekday, TimetableEntry.starts_at).all(), classes=ClassSection.query.order_by(ClassSection.course_id, ClassSection.semester, ClassSection.section).all(), subjects=Subject.query.order_by(Subject.name).all(), teachers=Teacher.query.filter_by(is_active=True).order_by(Teacher.name).all())


@admin_bp.route("/timetable/<int:entry_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_timetable_entry(entry_id):
    entry = db.get_or_404(TimetableEntry, entry_id)
    db.session.delete(entry)
    db.session.commit()
    flash("Timetable entry removed.", "info")
    return redirect(url_for("admin.timetable"))
