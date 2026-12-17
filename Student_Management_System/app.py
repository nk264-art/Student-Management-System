from flask import Flask, render_template, request, redirect, url_for, flash, session
import sqlite3
from pathlib import Path
from functools import wraps
import os

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret-key-before-deployment")
DB_PATH = Path(__file__).with_name("students.db")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                roll_no TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                email TEXT,
                course TEXT,
                semester TEXT,
                phone TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                attendance_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('Present', 'Absent')),
                UNIQUE(student_id, attendance_date),
                FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                subject TEXT NOT NULL,
                marks REAL NOT NULL CHECK(marks >= 0 AND marks <= 100),
                FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
            )
        """)
        db.commit()

# Initialize automatically for local runs and serverless deployments.
init_db()

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("logged_in"):
            flash("Please log in to access the dashboard.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

@app.route("/", methods=["GET"])
def index():
    return redirect(url_for("dashboard" if session.get("logged_in") else "login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        # Demo credentials for this academic project. Change before real deployment.
        if username == "admin" and password == "admin123":
            session["logged_in"] = True
            session["username"] = username
            flash("Welcome to Student Management System.", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    with get_db() as db:
        total = db.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        present = db.execute("SELECT COUNT(*) FROM attendance WHERE status='Present'").fetchone()[0]
        absent = db.execute("SELECT COUNT(*) FROM attendance WHERE status='Absent'").fetchone()[0]
        recent = db.execute("SELECT * FROM students ORDER BY id DESC LIMIT 5").fetchall()
    return render_template("dashboard.html", total=total, present=present, absent=absent, recent=recent)

@app.route("/students")
@login_required
def students():
    q = request.args.get("q", "").strip()
    with get_db() as db:
        if q:
            pattern = f"%{q}%"
            rows = db.execute("""SELECT * FROM students
                WHERE roll_no LIKE ? OR name LIKE ? OR course LIKE ?
                ORDER BY name""", (pattern, pattern, pattern)).fetchall()
        else:
            rows = db.execute("SELECT * FROM students ORDER BY name").fetchall()
    return render_template("students.html", students=rows, q=q)

@app.route("/students/add", methods=["GET", "POST"])
@login_required
def add_student():
    if request.method == "POST":
        data = [request.form.get(k, "").strip() for k in
                ("roll_no", "name", "email", "course", "semester", "phone")]
        if not data[0] or not data[1]:
            flash("Roll number and student name are required.", "danger")
            return render_template("student_form.html", student=None)
        try:
            with get_db() as db:
                db.execute("""INSERT INTO students
                    (roll_no, name, email, course, semester, phone)
                    VALUES (?, ?, ?, ?, ?, ?)""", data)
                db.commit()
            flash("Student added successfully.", "success")
            return redirect(url_for("students"))
        except sqlite3.IntegrityError:
            flash("That roll number already exists. Use a unique roll number.", "danger")
    return render_template("student_form.html", student=None)

@app.route("/students/<int:student_id>/edit", methods=["GET", "POST"])
@login_required
def edit_student(student_id):
    with get_db() as db:
        student = db.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
        if student is None:
            flash("Student record not found.", "danger")
            return redirect(url_for("students"))
        if request.method == "POST":
            data = [request.form.get(k, "").strip() for k in
                    ("roll_no", "name", "email", "course", "semester", "phone")]
            if not data[0] or not data[1]:
                flash("Roll number and student name are required.", "danger")
                return render_template("student_form.html", student=student)
            try:
                db.execute("""UPDATE students SET roll_no=?, name=?, email=?, course=?,
                    semester=?, phone=? WHERE id=?""", (*data, student_id))
                db.commit()
                flash("Student details updated.", "success")
                return redirect(url_for("students"))
            except sqlite3.IntegrityError:
                flash("That roll number is already assigned to another student.", "danger")
        return render_template("student_form.html", student=student)

@app.route("/students/<int:student_id>/delete", methods=["POST"])
@login_required
def delete_student(student_id):
    with get_db() as db:
        db.execute("DELETE FROM students WHERE id=?", (student_id,))
        db.commit()
    flash("Student record deleted.", "info")
    return redirect(url_for("students"))

@app.route("/attendance", methods=["GET", "POST"])
@login_required
def attendance():
    with get_db() as db:
        if request.method == "POST":
            student_id = request.form.get("student_id", type=int)
            attendance_date = request.form.get("attendance_date", "").strip()
            status = request.form.get("status", "")
            if not student_id or not attendance_date or status not in ("Present", "Absent"):
                flash("Please complete all attendance fields.", "danger")
            else:
                try:
                    db.execute("""INSERT INTO attendance(student_id, attendance_date, status)
                        VALUES (?, ?, ?)""", (student_id, attendance_date, status))
                    db.commit()
                    flash("Attendance saved.", "success")
                except sqlite3.IntegrityError:
                    flash("Attendance for this student and date is already recorded.", "warning")
        roster = db.execute("SELECT id, roll_no, name FROM students ORDER BY name").fetchall()
        records = db.execute("""SELECT a.attendance_date, a.status, s.roll_no, s.name
            FROM attendance a JOIN students s ON s.id=a.student_id
            ORDER BY a.attendance_date DESC, s.name LIMIT 100""").fetchall()
    return render_template("attendance.html", students=roster, records=records)

@app.route("/results", methods=["GET", "POST"])
@login_required
def results():
    with get_db() as db:
        if request.method == "POST":
            student_id = request.form.get("student_id", type=int)
            subject = request.form.get("subject", "").strip()
            marks = request.form.get("marks", type=float)
            if not student_id or not subject or marks is None or not 0 <= marks <= 100:
                flash("Enter a subject and marks between 0 and 100.", "danger")
            else:
                db.execute("INSERT INTO results(student_id, subject, marks) VALUES (?, ?, ?)",
                           (student_id, subject, marks))
                db.commit()
                flash("Result added.", "success")
        roster = db.execute("SELECT id, roll_no, name FROM students ORDER BY name").fetchall()
        rows = db.execute("""SELECT r.id, r.subject, r.marks, s.roll_no, s.name
            FROM results r JOIN students s ON s.id=r.student_id
            ORDER BY s.name, r.subject""").fetchall()
    return render_template("results.html", students=roster, results=rows)

@app.route("/results/<int:result_id>/delete", methods=["POST"])
@login_required
def delete_result(result_id):
    with get_db() as db:
        db.execute("DELETE FROM results WHERE id=?", (result_id,))
        db.commit()
    flash("Result entry deleted.", "info")
    return redirect(url_for("results"))


if __name__ == "__main__":
    app.run(debug=True)
