from datetime import date, datetime, timezone

from sqlalchemy import text
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc)


user_roles = db.Table(
    "user_roles",
    db.Column("user_id", db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    db.Column("role_id", db.Integer, db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
)


class Role(db.Model):
    __tablename__ = "roles"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(32), unique=True, nullable=False)
    description = db.Column(db.String(160), nullable=False, default="")


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(254), unique=True, nullable=True, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    roles = db.relationship("Role", secondary=user_roles, lazy="selectin")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def has_role(self, role_name):
        return any(role.name == role_name for role in self.roles)

    @property
    def primary_role(self):
        return next((role.name for role in self.roles if role.name == "admin"), None) or next(
            (role.name for role in self.roles), None
        )


class Department(db.Model):
    __tablename__ = "departments"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    code = db.Column(db.String(20), unique=True, nullable=False)
    description = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class Course(db.Model):
    __tablename__ = "courses"
    __table_args__ = (db.UniqueConstraint("department_id", "code", name="uq_course_department_code"),)

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    code = db.Column(db.String(24), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id", ondelete="RESTRICT"), nullable=False, index=True)
    duration_semesters = db.Column(db.Integer, nullable=False, default=8)
    department = db.relationship("Department")


class ClassSection(db.Model):
    __tablename__ = "class_sections"
    __table_args__ = (db.UniqueConstraint("course_id", "semester", "section", name="uq_class_course_semester_section"),)

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    semester = db.Column(db.String(16), nullable=False)
    section = db.Column(db.String(16), nullable=False, default="A")
    course = db.relationship("Course")


class Teacher(db.Model):
    __tablename__ = "teachers"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=True)
    phone = db.Column(db.String(32), nullable=True)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), unique=True, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    department = db.relationship("Department")
    user = db.relationship("User", backref=db.backref("teacher_profile", uselist=False))


class Student(db.Model):
    """Legacy-compatible student table; the original SQLite records stay in place."""

    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    roll_no = db.Column(db.String(80), nullable=False, unique=True, index=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), nullable=True)
    course = db.Column(db.String(120), nullable=True)
    semester = db.Column(db.String(16), nullable=True)
    phone = db.Column(db.String(32), nullable=True)

    profile = db.relationship("StudentProfile", back_populates="student", uselist=False, cascade="all, delete-orphan")


class StudentProfile(db.Model):
    __tablename__ = "student_profiles"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), unique=True, nullable=True)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="SET NULL"), nullable=True)
    class_section_id = db.Column(db.Integer, db.ForeignKey("class_sections.id", ondelete="SET NULL"), nullable=True)
    admission_date = db.Column(db.Date, nullable=True)
    guardian_name = db.Column(db.String(120), nullable=True)
    guardian_phone = db.Column(db.String(32), nullable=True)
    address = db.Column(db.Text, nullable=True)
    photo_filename = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(16), nullable=False, default="Active")
    student = db.relationship("Student", back_populates="profile")
    user = db.relationship("User", backref=db.backref("student_profile", uselist=False))
    department = db.relationship("Department")
    course = db.relationship("Course")
    class_section = db.relationship("ClassSection")


class Subject(db.Model):
    __tablename__ = "subjects"
    __table_args__ = (db.UniqueConstraint("course_id", "semester", "code", name="uq_subject_course_semester_code"),)

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(24), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    semester = db.Column(db.String(16), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teachers.id", ondelete="SET NULL"), nullable=True, index=True)
    course = db.relationship("Course")
    teacher = db.relationship("Teacher")


class TeacherClassAssignment(db.Model):
    __tablename__ = "teacher_class_assignments"
    __table_args__ = (db.UniqueConstraint("teacher_id", "subject_id", "class_section_id", name="uq_teacher_subject_section"),)

    id = db.Column(db.Integer, primary_key=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teachers.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True)
    class_section_id = db.Column(db.Integer, db.ForeignKey("class_sections.id", ondelete="CASCADE"), nullable=False, index=True)
    teacher = db.relationship("Teacher")
    subject = db.relationship("Subject")
    class_section = db.relationship("ClassSection")


class AttendanceRecord(db.Model):
    __tablename__ = "attendance_records"
    __table_args__ = (
        db.CheckConstraint("status IN ('Present', 'Absent', 'Leave')", name="ck_attendance_status"),
        db.Index("uq_attendance_student_date_subject", "student_id", "attendance_date", "subject_id", unique=True, sqlite_where=text("subject_id IS NOT NULL"), postgresql_where=text("subject_id IS NOT NULL")),
        db.Index("uq_attendance_student_date_general", "student_id", "attendance_date", unique=True, sqlite_where=text("subject_id IS NULL"), postgresql_where=text("subject_id IS NULL")),
        db.Index("ix_attendance_date_section", "attendance_date", "class_section_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    class_section_id = db.Column(db.Integer, db.ForeignKey("class_sections.id", ondelete="SET NULL"), nullable=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id", ondelete="SET NULL"), nullable=True)
    attendance_date = db.Column(db.Date, nullable=False, default=date.today)
    status = db.Column(db.String(12), nullable=False)
    marked_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    legacy_id = db.Column(db.Integer, unique=True, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    student = db.relationship("Student")
    class_section = db.relationship("ClassSection")
    subject = db.relationship("Subject")
    marked_by = db.relationship("User")


class AttendanceAudit(db.Model):
    __tablename__ = "attendance_audits"

    id = db.Column(db.Integer, primary_key=True)
    attendance_id = db.Column(db.Integer, db.ForeignKey("attendance_records.id", ondelete="CASCADE"), nullable=False, index=True)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    previous_status = db.Column(db.String(12), nullable=False)
    new_status = db.Column(db.String(12), nullable=False)
    reason = db.Column(db.String(300), nullable=False)
    changed_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    attendance = db.relationship("AttendanceRecord")
    changed_by = db.relationship("User")


class FeeStructure(db.Model):
    __tablename__ = "fee_structures"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=True, index=True)
    semester = db.Column(db.String(16), nullable=True)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    due_date = db.Column(db.Date, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    course = db.relationship("Course")


class StudentFee(db.Model):
    __tablename__ = "student_fees"
    __table_args__ = (db.UniqueConstraint("student_id", "fee_structure_id", name="uq_student_fee_assignment"),)

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    fee_structure_id = db.Column(db.Integer, db.ForeignKey("fee_structures.id", ondelete="RESTRICT"), nullable=False)
    amount_due = db.Column(db.Numeric(12, 2), nullable=False)
    student = db.relationship("Student")
    fee_structure = db.relationship("FeeStructure")
    payments = db.relationship("Payment", back_populates="student_fee", cascade="all, delete-orphan")

    @property
    def amount_paid(self):
        return sum((payment.amount for payment in self.payments), start=0)

    @property
    def payment_status(self):
        paid = self.amount_paid
        if paid <= 0:
            return "Pending"
        return "Paid" if paid >= self.amount_due else "Partial"


class Payment(db.Model):
    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    student_fee_id = db.Column(db.Integer, db.ForeignKey("student_fees.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    paid_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    reference = db.Column(db.String(100), nullable=True, unique=True)
    method = db.Column(db.String(32), nullable=False, default="Manual")
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    student_fee = db.relationship("StudentFee", back_populates="payments")
    recorded_by = db.relationship("User")


class Examination(db.Model):
    __tablename__ = "examinations"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True)
    exam_date = db.Column(db.Date, nullable=False)
    max_marks = db.Column(db.Numeric(7, 2), nullable=False, default=100)
    published = db.Column(db.Boolean, nullable=False, default=False)
    subject = db.relationship("Subject")
    results = db.relationship("ExamResult", back_populates="exam", cascade="all, delete-orphan")


class ExamResult(db.Model):
    __tablename__ = "exam_results"
    __table_args__ = (db.UniqueConstraint("exam_id", "student_id", name="uq_exam_student_result"),)

    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("examinations.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    marks = db.Column(db.Numeric(7, 2), nullable=False)
    entered_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    exam = db.relationship("Examination", back_populates="results")
    student = db.relationship("Student")
    entered_by = db.relationship("User")

    @property
    def percentage(self):
        return float(self.marks / self.exam.max_marks * 100) if self.exam.max_marks else 0

    @property
    def grade(self):
        score = self.percentage
        return "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"


class LegacyResult(db.Model):
    __tablename__ = "results"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    subject = db.Column(db.String(120), nullable=False)
    marks = db.Column(db.Float, nullable=False)


class Assignment(db.Model):
    __tablename__ = "assignments"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teachers.id", ondelete="SET NULL"), nullable=True)
    class_section_id = db.Column(db.Integer, db.ForeignKey("class_sections.id", ondelete="SET NULL"), nullable=True)
    due_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    subject = db.relationship("Subject")
    teacher = db.relationship("Teacher")
    class_section = db.relationship("ClassSection")


class AssignmentSubmission(db.Model):
    __tablename__ = "assignment_submissions"
    __table_args__ = (db.UniqueConstraint("assignment_id", "student_id", name="uq_assignment_student_submission"),)

    id = db.Column(db.Integer, primary_key=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    submitted_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    file_filename = db.Column(db.String(255), nullable=True)
    text_response = db.Column(db.Text, nullable=True)
    marks = db.Column(db.Numeric(7, 2), nullable=True)
    feedback = db.Column(db.Text, nullable=True)
    assignment = db.relationship("Assignment")
    student = db.relationship("Student")


class AssignmentAttachment(db.Model):
    __tablename__ = "assignment_attachments"

    id = db.Column(db.Integer, primary_key=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    file_key = db.Column(db.String(80), nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    assignment = db.relationship("Assignment")


class TimetableEntry(db.Model):
    __tablename__ = "timetable_entries"
    __table_args__ = (db.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_timetable_weekday"),)

    id = db.Column(db.Integer, primary_key=True)
    class_section_id = db.Column(db.Integer, db.ForeignKey("class_sections.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teachers.id", ondelete="SET NULL"), nullable=True)
    weekday = db.Column(db.Integer, nullable=False)
    starts_at = db.Column(db.String(5), nullable=False)
    ends_at = db.Column(db.String(5), nullable=False)
    room = db.Column(db.String(40), nullable=True)
    class_section = db.relationship("ClassSection")
    subject = db.relationship("Subject")
    teacher = db.relationship("Teacher")


class Notice(db.Model):
    __tablename__ = "notices"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False)
    body = db.Column(db.Text, nullable=False)
    audience = db.Column(db.String(16), nullable=False, default="all")
    published = db.Column(db.Boolean, nullable=False, default=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class LeaveRequest(db.Model):
    __tablename__ = "leave_requests"
    __table_args__ = (db.CheckConstraint("(student_id IS NOT NULL) OR (teacher_id IS NOT NULL)", name="ck_leave_request_owner"),)

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=True, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teachers.id", ondelete="CASCADE"), nullable=True, index=True)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="Pending")
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    student = db.relationship("Student")
    teacher = db.relationship("Teacher")
    reviewed_by = db.relationship("User")


class Book(db.Model):
    __tablename__ = "library_books"

    id = db.Column(db.Integer, primary_key=True)
    isbn = db.Column(db.String(24), unique=True, nullable=True)
    title = db.Column(db.String(180), nullable=False, index=True)
    author = db.Column(db.String(120), nullable=False)
    total_copies = db.Column(db.Integer, nullable=False, default=1)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class BookIssue(db.Model):
    __tablename__ = "book_issues"

    id = db.Column(db.Integer, primary_key=True)
    book_id = db.Column(db.Integer, db.ForeignKey("library_books.id", ondelete="RESTRICT"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    issued_on = db.Column(db.Date, nullable=False, default=date.today)
    due_on = db.Column(db.Date, nullable=False)
    returned_on = db.Column(db.Date, nullable=True)
    book = db.relationship("Book")
    student = db.relationship("Student")


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)
    read_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    user = db.relationship("User")


class GatewayOrder(db.Model):
    __tablename__ = "gateway_orders"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.String(80), nullable=False, unique=True, index=True)
    payment_id = db.Column(db.String(80), nullable=True, unique=True, index=True)
    student_fee_id = db.Column(db.Integer, db.ForeignKey("student_fees.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_paise = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="created")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    paid_at = db.Column(db.DateTime(timezone=True), nullable=True)
    student_fee = db.relationship("StudentFee")
    user = db.relationship("User")


class GatewayWebhookEvent(db.Model):
    __tablename__ = "gateway_webhook_events"

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.String(120), nullable=False, unique=True, index=True)
    event_type = db.Column(db.String(80), nullable=False)
    received_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class WebPushSubscription(db.Model):
    __tablename__ = "web_push_subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = db.Column(db.Text, nullable=False, unique=True)
    p256dh = db.Column(db.String(255), nullable=False)
    auth = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    user = db.relationship("User")


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    used_at = db.Column(db.DateTime(timezone=True), nullable=True)
    user = db.relationship("User")


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action = db.Column(db.String(80), nullable=False)
    entity_type = db.Column(db.String(80), nullable=False)
    entity_id = db.Column(db.String(80), nullable=True)
    details = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    actor = db.relationship("User")
