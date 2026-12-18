import sqlite3
import tempfile
import unittest
from pathlib import Path

from sms import create_app
from sms.extensions import db
from sms.models import (
    AttendanceAudit,
    AttendanceRecord,
    Course,
    Department,
    ExamResult,
    Examination,
    LegacyResult,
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
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "unit-test-key",
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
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

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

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


if __name__ == "__main__":
    unittest.main()
