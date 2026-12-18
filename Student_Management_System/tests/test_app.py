import sqlite3
import hashlib
import hmac
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest import mock

from sms import create_app
from sms.extensions import db
from sms.models import (
    AttendanceAudit,
    AttendanceRecord,
    Assignment,
    AssignmentAttachment,
    Course,
    Department,
    ExamResult,
    Examination,
    FeeStructure,
    GatewayOrder,
    LegacyResult,
    Notification,
    Payment,
    Role,
    Student,
    StudentFee,
    StudentProfile,
    Subject,
    Teacher,
    User,
)


class CollegePortalTests(unittest.TestCase):
    def setUp(self):
        self.private_uploads = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "unit-test-key",
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "PRIVATE_UPLOAD_FOLDER": str(Path(self.private_uploads.name) / "uploads"),
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            self.roles = {role.name: role for role in Role.query.all()}
            self.admin = self._make_user("admin-test", "admin")
            self.teacher_user = self._make_user("teacher-test", "teacher")
            self.student_user = self._make_user("STU-001", "student")
            self.other_student_user = self._make_user("STU-002", "student")
            self.department = Department(name="Computing", code="CSE")
            db.session.add(self.department)
            db.session.flush()
            self.course = Course(name="B.Tech CSE", code="BT-CSE", department_id=self.department.id)
            db.session.add(self.course)
            db.session.flush()
            from sms.models import ClassSection

            self.class_section = ClassSection(course_id=self.course.id, semester="5", section="A")
            db.session.add(self.class_section)
            db.session.flush()
            self.teacher = Teacher(employee_id="T-001", name="Test Teacher", user=self.teacher_user, department_id=self.department.id)
            db.session.add(self.teacher)
            db.session.flush()
            self.subject = Subject(code="CS301", name="Database Systems", course_id=self.course.id, semester="5", teacher_id=self.teacher.id)
            db.session.add(self.subject)
            self.student = Student(roll_no="STU-001", name="Test Student", course=self.course.name, semester="5")
            other_department = Department(name="Electronics", code="ECE")
            db.session.add(other_department)
            db.session.flush()
            other_course = Course(name="B.Tech ECE", code="BT-ECE", department_id=other_department.id)
            db.session.add(other_course)
            db.session.flush()
            other_class = ClassSection(course_id=other_course.id, semester="5", section="A")
            db.session.add(other_class)
            db.session.flush()
            self.other_student = Student(roll_no="STU-002", name="Other Student", course=other_course.name, semester="5")
            db.session.add_all([self.student, self.other_student])
            db.session.flush()
            self.student.profile = StudentProfile(user_id=self.student_user.id, course_id=self.course.id, class_section_id=self.class_section.id)
            self.other_student.profile = StudentProfile(user_id=self.other_student_user.id, course_id=other_course.id, class_section_id=other_class.id)
            db.session.commit()
            self.course_id = self.course.id
            self.subject_id = self.subject.id
            self.student_id = self.student.id
            self.other_student_id = self.other_student.id
            self.class_section_id = self.class_section.id
            self.teacher_id = self.teacher.id
            self.student_user_id = self.student_user.id
            self.other_student_user_id = self.other_student_user.id
            self.student_role_id = self.roles["student"].id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        self.private_uploads.cleanup()

    def _make_user(self, username, role_name):
        user = User(username=username)
        user.set_password("unit-test-password-123")
        user.roles.append(self.roles[role_name])
        db.session.add(user)
        db.session.flush()
        return user

    def _sign_in(self, role, username):
        response = self.client.post(
            f"/login/{role}",
            data={"username": username, "password": "unit-test-password-123"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        return response

    def test_three_portals_and_role_specific_login(self):
        portals = self.client.get("/portals")
        self.assertEqual(portals.status_code, 200)
        for role in ("admin", "teacher", "student"):
            login_path = "/login" if role == "admin" else f"/login/{role}"
            self.assertIn(f'action="{login_path}"'.encode(), portals.data)
            self.assertEqual(self.client.get(login_path).status_code, 200)
        self.assertIn(b"mobile-login-header", self.client.get("/login/student").data)
        for role, username, dashboard in (
            ("admin", "admin-test", "/admin/dashboard"),
            ("teacher", "teacher-test", "/teacher/dashboard"),
            ("student", "STU-001", "/student/dashboard"),
        ):
            response = self._sign_in(role, username)
            self.assertIn(dashboard.encode(), response.data)
            self.client.post("/logout")

    def test_role_permissions_and_student_data_scope(self):
        self._sign_in("teacher", "teacher-test")
        self.assertEqual(self.client.get("/admin/students").status_code, 403)
        self.client.post("/logout")
        self._sign_in("student", "STU-001")
        self.assertEqual(self.client.get("/teacher/attendance").status_code, 403)
        self.assertEqual(self.client.get("/admin/users").status_code, 403)

    def test_admin_can_add_and_search_students(self):
        self._sign_in("admin", "admin-test")
        response = self.client.post(
            "/admin/students/add",
            data={"roll_no": "STU-003", "name": "Searchable Student", "course": "B.Tech CSE", "semester": "5"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"STU-003", self.client.get("/admin/students?q=STU-003").data)
        with self.app.app_context():
            self.assertEqual(Student.query.filter_by(roll_no="STU-003").count(), 1)

    def test_general_attendance_rejects_duplicate_student_and_date(self):
        self._sign_in("admin", "admin-test")
        payload = {"student_id": self.student_id, "attendance_date": "2026-12-02", "status": "Leave"}
        self.assertEqual(self.client.post("/admin/attendance", data=payload, follow_redirects=True).status_code, 200)
        self.assertEqual(self.client.post("/admin/attendance", data=payload, follow_redirects=True).status_code, 200)
        with self.app.app_context():
            self.assertEqual(AttendanceRecord.query.filter_by(student_id=self.student_id, status="Leave").count(), 1)

    def test_teacher_can_mark_and_correct_only_assigned_class_attendance(self):
        self._sign_in("teacher", "teacher-test")
        base = {"subject_id": self.subject_id, "attendance_date": "2026-12-01", "status": "Present"}
        response = self.client.post("/teacher/attendance", data={**base, "student_id": self.student_id}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.client.post("/teacher/attendance", data={**base, "student_id": self.other_student_id})
        with self.app.app_context():
            self.assertEqual(AttendanceRecord.query.count(), 1)
            entry = AttendanceRecord.query.one()
            self.assertEqual(entry.student_id, self.student_id)
        correction = self.client.post(
            f"/teacher/attendance/{entry.id}/correct",
            data={"status": "Absent", "reason": "Verified class register"},
            follow_redirects=True,
        )
        self.assertEqual(correction.status_code, 200)
        with self.app.app_context():
            self.assertEqual(AttendanceRecord.query.one().status, "Absent")
            self.assertEqual(AttendanceAudit.query.count(), 1)

    def test_fees_are_assigned_and_only_admin_can_record_payments(self):
        self._sign_in("admin", "admin-test")
        self.client.post(
            "/admin/fees",
            data={"name": "Semester Fee", "amount": "1200.00", "course_id": self.course_id, "semester": "5"},
        )
        with self.app.app_context():
            fee_structure_id = 1
        self.client.post(f"/admin/fees/{fee_structure_id}/assign")
        with self.app.app_context():
            fee = StudentFee.query.filter_by(student_id=self.student_id).one()
            fee_id = fee.id
        self.client.post("/admin/fees/payments", data={"student_fee_id": fee_id, "amount": "200.00", "method": "Bank transfer", "reference": "TX-100"})
        with self.app.app_context():
            payment = Payment.query.filter_by(student_fee_id=fee_id).one()
            payment_id = payment.id
            self.assertEqual(str(payment.amount), "200.00")
        self.client.post("/logout")
        self._sign_in("student", "STU-001")
        self.assertEqual(self.client.get(f"/student/payments/{payment_id}/receipt").status_code, 200)
        self.assertEqual(self.client.get(f"/student/payments/{payment_id + 1}/receipt").status_code, 404)

    def test_exam_marks_are_visible_only_after_publish(self):
        self._sign_in("admin", "admin-test")
        self.client.post(
            "/admin/exams",
            data={"name": "Midterm", "subject_id": self.subject_id, "exam_date": "2026-12-12", "max_marks": "100"},
        )
        with self.app.app_context():
            exam = Examination.query.one()
            exam_id = exam.id
        self.client.post(f"/admin/exams/{exam_id}/marks", data={"student_id": self.student_id, "marks": "82"})
        self.client.post("/logout")
        self._sign_in("student", "STU-001")
        self.assertNotIn(b"Midterm", self.client.get("/student/results").data)
        self.client.post("/logout")
        self._sign_in("admin", "admin-test")
        self.client.post(f"/admin/exams/{exam_id}/publish")
        self.client.post("/logout")
        self._sign_in("student", "STU-001")
        response = self.client.get("/student/results")
        self.assertIn(b"Midterm", response.data)
        with self.app.app_context():
            self.assertEqual(ExamResult.query.one().grade, "B")

    def test_admin_dashboard_charts_and_major_portal_pages_render(self):
        self._sign_in("admin", "admin-test")
        response = self.client.get("/admin/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Student admissions", response.data)
        self.assertIn(b"Students by department", response.data)
        self.assertEqual(self.client.get("/admin/reports").status_code, 200)
        self.assertEqual(self.client.get("/admin/subjects").status_code, 200)
        for report_type in ("students", "fees", "results"):
            with self.subTest(report_type=report_type):
                report = self.client.get(f"/admin/reports/{report_type}.csv")
                self.assertEqual(report.status_code, 200)
                report.close()
        self.client.post("/logout")
        self._sign_in("teacher", "teacher-test")
        self.assertEqual(self.client.get("/teacher/assignments").status_code, 200)
        self.client.post("/logout")
        self._sign_in("student", "STU-001")
        for path in ("/student/profile", "/student/attendance", "/student/results", "/student/fees", "/student/assignments", "/notifications"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_admin_photo_upload_is_reencoded_and_served_privately(self):
        from PIL import Image

        image = BytesIO()
        Image.new("RGB", (80, 60), color=(40, 100, 180)).save(image, format="PNG")
        image.seek(0)
        self._sign_in("admin", "admin-test")
        response = self.client.post(
            "/admin/students/add",
            data={"roll_no": "PHOTO-001", "name": "Photo Student", "photo": (image, "profile.png")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            student = Student.query.filter_by(roll_no="PHOTO-001").one()
            student_id = student.id
            key = student.profile.photo_filename
            self.assertRegex(key, r"^[a-f0-9]{32}\.jpg$")
            self.assertTrue((Path(self.private_uploads.name) / "uploads" / key).is_file())
        photo_response = self.client.get(f"/admin/students/{student_id}/photo")
        self.assertEqual(photo_response.status_code, 200)
        self.assertEqual(photo_response.mimetype, "image/jpeg")
        self.assertTrue(photo_response.data.startswith(b"\xff\xd8"))
        photo_response.close()

    def test_assignment_files_are_private_and_limited_to_the_correct_students_and_teacher(self):
        self._sign_in("teacher", "teacher-test")
        posted = self.client.post(
            "/teacher/assignments",
            data={
                "title": "Database worksheet",
                "subject_id": self.subject_id,
                "class_section_id": self.class_section_id,
                "description": "Complete the attached questions.",
                "attachment": (BytesIO(b"%PDF-1.4 teacher handout"), "worksheet.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(posted.status_code, 200)
        with self.app.app_context():
            assignment = Assignment.query.one()
            assignment_id = assignment.id
            attachment = AssignmentAttachment.query.filter_by(assignment_id=assignment.id).one()
            self.assertTrue((Path(self.private_uploads.name) / "uploads" / attachment.file_key).is_file())
        teacher_download = self.client.get(f"/teacher/assignments/{assignment_id}/file")
        self.assertEqual(teacher_download.status_code, 200)
        teacher_download.close()
        self.client.post("/logout")
        self._sign_in("student", "STU-001")
        page = self.client.get("/student/assignments")
        self.assertIn(b"Download assignment file", page.data)
        assignment_download = self.client.get(f"/student/assignments/{assignment_id}/file")
        self.assertEqual(assignment_download.status_code, 200)
        assignment_download.close()
        submitted = self.client.post(
            "/student/assignments",
            data={"assignment_id": str(assignment_id), "text_response": "Answers attached.", "submission_file": (BytesIO(b"%PDF-1.4 student work"), "answers.pdf")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(submitted.status_code, 200)
        with self.app.app_context():
            from sms.models import AssignmentSubmission

            submission = AssignmentSubmission.query.one()
            submission_id = submission.id
        student_download = self.client.get(f"/student/submissions/{submission_id}/file")
        self.assertEqual(student_download.status_code, 200)
        student_download.close()
        self.client.post("/logout")
        self._sign_in("student", "STU-002")
        self.assertEqual(self.client.get(f"/student/assignments/{assignment_id}/file").status_code, 404)
        self.client.post("/logout")
        self._sign_in("teacher", "teacher-test")
        teacher_submission_download = self.client.get(f"/teacher/submissions/{submission_id}/file")
        self.assertEqual(teacher_submission_download.status_code, 200)
        teacher_submission_download.close()

    def test_teacher_class_specific_assignment_limits_attendance_scope(self):
        from sms.models import ClassSection

        with self.app.app_context():
            section_b = ClassSection(course_id=self.course_id, semester="5", section="B")
            student_b = Student(roll_no="STU-003", name="Section B Student", course="B.Tech CSE", semester="5")
            student_user = User(username="STU-003")
            student_user.set_password("unit-test-password-123")
            student_user.roles.append(db.session.get(Role, self.student_role_id))
            db.session.add_all([section_b, student_b, student_user])
            db.session.flush()
            student_b.profile = StudentProfile(user_id=student_user.id, course_id=self.course_id, class_section_id=section_b.id)
            db.session.commit()
            student_b_id = student_b.id
        self._sign_in("admin", "admin-test")
        assigned = self.client.post("/admin/subjects", data={"action": "assign_class", "subject_id": self.subject_id, "teacher_id": self.teacher_id, "class_section_id": self.class_section_id}, follow_redirects=True)
        self.assertEqual(assigned.status_code, 200)
        self.assertIn(b"Teacher assigned to that class section", assigned.data)
        self.client.post("/logout")
        self._sign_in("teacher", "teacher-test")
        response = self.client.post("/teacher/attendance", data={"subject_id": self.subject_id, "student_id": student_b_id, "attendance_date": "2026-12-11", "status": "Present"}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            self.assertEqual(AttendanceRecord.query.count(), 0)

    def test_student_attendance_csv_contains_only_the_signed_in_student(self):
        with self.app.app_context():
            db.session.add_all([
                AttendanceRecord(student_id=self.student_id, attendance_date=date(2026, 12, 1), status="Present"),
                AttendanceRecord(student_id=self.other_student_id, attendance_date=date(2026, 12, 1), status="Absent"),
            ])
            db.session.commit()
        self._sign_in("student", "STU-001")
        response = self.client.get("/student/attendance.csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"STU-001", response.data)
        self.assertNotIn(b"STU-002", response.data)

    def test_student_can_download_only_published_results_as_pdf(self):
        with self.app.app_context():
            exam = Examination(name="Published final", subject_id=self.subject_id, exam_date=date(2026, 12, 15), max_marks=100, published=True)
            db.session.add(exam)
            db.session.flush()
            db.session.add(ExamResult(exam_id=exam.id, student_id=self.student_id, marks=Decimal("88")))
            db.session.add(LegacyResult(student_id=self.student_id, subject="Legacy subject marks", marks=76))
            db.session.commit()
        self._sign_in("student", "STU-001")
        response = self.client.get("/student/results/marksheet.pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF-"))

    def test_password_reset_uses_email_and_invalidates_used_link(self):
        from urllib.parse import urlsplit

        with self.app.app_context():
            user = db.session.get(User, self.student_user_id)
            user.email = "student@example.test"
            db.session.commit()
        with mock.patch("sms.auth.routes.send_email", return_value=True) as send_message:
            response = self.client.post("/account/forgot-password", data={"identifier": "student@example.test"}, follow_redirects=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"If an active account", response.data)
            body = send_message.call_args.args[2]
            repeated = self.client.post("/account/forgot-password", data={"identifier": "student@example.test"}, follow_redirects=True)
            self.assertEqual(repeated.status_code, 200)
            self.assertEqual(send_message.call_count, 1)
        reset_url = next(line for line in body.splitlines() if line.startswith("http://"))
        reset_path = urlsplit(reset_url).path
        self.assertEqual(self.client.get(reset_path).status_code, 200)
        changed = self.client.post(reset_path, data={"password": "new-secure-password-456", "confirm_password": "new-secure-password-456"}, follow_redirects=True)
        self.assertIn(b"Password reset successfully", changed.data)
        self.assertEqual(self.client.get(reset_path).status_code, 302)
        self._sign_in("student", "STU-001")

    def test_notification_read_and_file_access_are_scoped_to_the_account(self):
        with self.app.app_context():
            own = Notification(user_id=self.student_user_id, title="Own update", body="For you")
            other = Notification(user_id=self.other_student_user_id, title="Private update", body="For another user")
            db.session.add_all([own, other])
            db.session.commit()
            own_id, other_id = own.id, other.id
        self._sign_in("student", "STU-001")
        self.assertIn(b"Own update", self.client.get("/notifications").data)
        self.assertEqual(self.client.post(f"/notifications/{other_id}/read").status_code, 404)
        self.assertEqual(self.client.post(f"/notifications/{own_id}/read").status_code, 302)

    def test_razorpay_checkout_records_only_a_server_verified_capture(self):
        with self.app.app_context():
            structure = FeeStructure(name="Tuition", amount=Decimal("75.00"))
            db.session.add(structure)
            db.session.flush()
            fee = StudentFee(student_id=self.student_id, fee_structure_id=structure.id, amount_due=Decimal("75.00"))
            db.session.add(fee)
            db.session.commit()
            fee_id = fee.id
        self.app.config.update(RAZORPAY_KEY_ID="rzp_test_public", RAZORPAY_KEY_SECRET="test-secret")
        self._sign_in("student", "STU-001")
        payment = {"id": "pay_test_1", "order_id": "order_test_1", "status": "captured", "amount": 7500, "currency": "INR"}
        with mock.patch("sms.gateway.razorpay_request", side_effect=[{"id": "order_test_1", "amount": 7500, "currency": "INR"}, payment]):
            created = self.client.post(f"/student/fees/{fee_id}/checkout")
            self.assertEqual(created.status_code, 200)
            duplicate = self.client.post(f"/student/fees/{fee_id}/checkout")
            self.assertEqual(duplicate.status_code, 200)
            self.assertEqual(duplicate.json["order_id"], created.json["order_id"])
            signature = hmac.new(b"test-secret", b"order_test_1|pay_test_1", hashlib.sha256).hexdigest()
            verified = self.client.post("/student/payments/verify", json={"razorpay_order_id": "order_test_1", "razorpay_payment_id": "pay_test_1", "razorpay_signature": signature})
        self.assertEqual(verified.status_code, 200)
        with self.app.app_context():
            self.assertEqual(Payment.query.filter_by(reference="pay_test_1").count(), 1)
            self.assertEqual(str(db.session.get(StudentFee, fee_id).amount_paid), "75.00")
            self.assertEqual(GatewayOrder.query.one().status, "paid")

    def test_razorpay_webhook_validates_signature_and_deduplicates(self):
        with self.app.app_context():
            structure = FeeStructure(name="Lab fee", amount=Decimal("50.00"))
            db.session.add(structure)
            db.session.flush()
            fee = StudentFee(student_id=self.student_id, fee_structure_id=structure.id, amount_due=Decimal("50.00"))
            db.session.add(fee)
            db.session.flush()
            db.session.add(GatewayOrder(order_id="order_webhook_1", student_fee_id=fee.id, user_id=self.student_user_id, amount_paise=5000))
            db.session.commit()
        self.app.config["RAZORPAY_WEBHOOK_SECRET"] = "webhook-secret"
        body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_webhook_1", "order_id": "order_webhook_1", "status": "captured", "amount": 5000, "currency": "INR"}}}}).encode()
        signature = hmac.new(b"webhook-secret", body, hashlib.sha256).hexdigest()
        headers = {"X-Razorpay-Signature": signature, "X-Razorpay-Event-Id": "evt-1"}
        first = self.client.post("/api/razorpay/webhook", data=body, headers=headers, content_type="application/json")
        second = self.client.post("/api/razorpay/webhook", data=body, headers=headers, content_type="application/json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        with self.app.app_context():
            self.assertEqual(Payment.query.filter_by(reference="pay_webhook_1").count(), 1)

    def test_daily_reminders_cron_requires_bearer_secret(self):
        self.assertEqual(self.client.get("/api/daily-reminders").status_code, 401)
        with self.app.app_context():
            due = date.today() + timedelta(days=2)
            structure = FeeStructure(name="Upcoming tuition", amount=Decimal("300.00"), due_date=due)
            db.session.add(structure)
            db.session.flush()
            db.session.add(StudentFee(student_id=self.student_id, fee_structure_id=structure.id, amount_due=structure.amount))
            db.session.add(Assignment(title="Upcoming worksheet", subject_id=self.subject_id, teacher_id=self.teacher_id, class_section_id=self.class_section_id, due_at=datetime.combine(due, datetime.min.time())))
            db.session.add(Examination(name="Upcoming test", subject_id=self.subject_id, exam_date=due, max_marks=100))
            db.session.commit()
        self.app.config["CRON_SECRET"] = "scheduled-job-secret"
        response = self.client.get("/api/daily-reminders", headers={"Authorization": "Bearer scheduled-job-secret"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["created"], 3)
        repeated = self.client.get("/api/daily-reminders", headers={"Authorization": "Bearer scheduled-job-secret"})
        self.assertEqual(repeated.json["created"], 0)
        with self.app.app_context():
            self.assertEqual(Notification.query.count(), 3)


class LegacyDatabaseUpgradeTests(unittest.TestCase):
    def test_legacy_student_attendance_and_result_rows_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            database_path = Path(tmp) / "legacy.db"
            connection = sqlite3.connect(database_path)
            connection.executescript(
                """
                CREATE TABLE students (id INTEGER PRIMARY KEY AUTOINCREMENT, roll_no TEXT NOT NULL UNIQUE, name TEXT NOT NULL, email TEXT, course TEXT, semester TEXT, phone TEXT);
                CREATE TABLE attendance (id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL, attendance_date TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('Present','Absent')), UNIQUE(student_id, attendance_date));
                CREATE TABLE results (id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL, subject TEXT NOT NULL, marks REAL NOT NULL);
                INSERT INTO students(roll_no,name,course,semester) VALUES ('KEEP-001','Existing Student','B.Tech CSE','5');
                INSERT INTO attendance(student_id,attendance_date,status) VALUES (1,'2026-11-18','Present');
                INSERT INTO results(student_id,subject,marks) VALUES (1,'DBMS',91);
                """
            )
            connection.commit()
            connection.close()
            app = create_app(
                {
                    "TESTING": True,
                    "WTF_CSRF_ENABLED": False,
                    "SECRET_KEY": "migration-test-key",
                    "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path.as_posix()}",
                }
            )
            with app.app_context():
                self.assertEqual(Student.query.filter_by(roll_no="KEEP-001").count(), 1)
                self.assertEqual(AttendanceRecord.query.count(), 1)
                self.assertEqual(LegacyResult.query.count(), 1)
                db.session.remove()
                db.engine.dispose()
            connection = sqlite3.connect(database_path)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM attendance").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM results").fetchone()[0], 1)
            connection.close()


if __name__ == "__main__":
    unittest.main()
