# College Student Management System

A Flask application with separate administrator, teacher, and student portals. It keeps the original student, attendance, and result tables, and adds a SQLAlchemy data model for college administration modules.

## Current modules

- Role-based authentication, password hashing, CSRF protection, account password changes, and role checks
- Student records, profile details, optional student portal account, and search/filtering
- Teacher accounts, departments, courses, class sections, and subjects
- Attendance marking and duplicate prevention, correction audit history, personal/monthly student attendance, and CSV export
- Fee structures, student fee assignment, manually recorded payments, and printable receipts
- Examinations, marks, result publishing, and student result views
- Teacher assignments and text submissions, timetable, notices, leave requests, library issues/returns, and reports
- Responsive admin, teacher, and student pages; desktop shows all three sign-in forms side by side, while phones use a separate role chooser and mobile sign-in page
- Student search, department/course/class/semester/status filters, and paginated student lists

## Run locally in VS Code

Use Python 3.10 or newer.

1. Open `Student_Management_System` in VS Code and open a terminal there.
2. Create and activate a virtual environment:

   ```powershell
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

   On macOS/Linux use `python3 -m venv .venv` and `source .venv/bin/activate`.

3. Install packages:

   ```bash
   python -m pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`. Set a long random `SECRET_KEY`; for local SQLite, leave `DATABASE_URL` blank. The checked-in `students.db` remains the local database.
5. Start the app:

   ```bash
   python app.py
   ```

6. Open `http://127.0.0.1:5000/portals` and select a portal.

On first run the app creates missing tables and roles. Existing local student, attendance, and result rows are preserved. Legacy attendance rows are copied into the new subject-aware attendance table; the old `attendance` table is retained.

## Create accounts

Create the first local admin from the project directory:

```bash
flask --app app create-admin
```

The command prompts for a username and a password of at least 12 characters. Admins can add teacher accounts from **Teachers** and can optionally create a student portal account while adding a student. A student account signs in with the roll number and its assigned password. Teacher accounts sign in with the username created for that teacher.

There are no demo credentials or hard-coded passwords. If no admin account exists, the login page will not accept a guessed default password.

## Database and migrations

- Local development defaults to the existing `students.db` SQLite database.
- Production should use PostgreSQL. Configure `DATABASE_URL` with a PostgreSQL connection string. `postgres://` and `postgresql://` strings are normalized to the psycopg driver.
- `flask db upgrade` applies the included non-destructive baseline. It creates ORM tables if missing and intentionally does not drop or rewrite legacy tables. Subsequent schema changes can be created with `flask db migrate -m "describe change"`, reviewed, and applied with `flask db upgrade`.
- For normal startup, schema creation is additive and legacy attendance copy is automatic. To run Alembic commands without startup schema creation, set `AUTO_CREATE_SCHEMA=0` for that command.

The SQLite file is not copied to PostgreSQL automatically. Export and migrate existing records separately before switching a production deployment to a new database.

## Vercel deployment

The included `vercel.json` routes requests to the Flask app in `app.py`. In the Vercel project, set the root directory to `Student_Management_System` if this folder is nested in the Git repository. Connect a managed PostgreSQL provider and configure these Production environment variables before using the live portal:

- `DATABASE_URL`: managed PostgreSQL connection string
- `SECRET_KEY`: a stable, randomly generated secret
- `INITIAL_ADMIN_USERNAME` and `INITIAL_ADMIN_PASSWORD`: set temporarily to create the first admin on startup; use a password of at least 12 characters

After the admin account is created, remove both initial-admin variables and redeploy. Do not put real credentials in Git. Vercel's local filesystem is ephemeral; if PostgreSQL is not configured, records use temporary storage and may disappear across instances or restarts.

## Tests

Run the automated route, role-scope, attendance, fee, exam publication, and legacy database preservation tests with:

```bash
python -B -m unittest discover -s tests -v
```

## Current limitations

- No online payment gateway is configured; fee payments are only recorded after an offline payment is verified.
- Photo uploads and file-based assignment uploads are not enabled; student details and text submissions work.
- No password reset email, PDF marksheet generator, chart library, push notification delivery, or automatic scheduled reminders are configured.
- Reports currently include attendance CSV export and on-page student/fee summaries; broader downloadable report formats and student-side attendance downloads can be added.
- Dashboards use summary cards and lists; student growth/departments charts and notifications for pending tasks are not configured. Student lists are paginated, while other large tables currently use fixed result limits.
- Teacher authorization is based on assigned subjects and their course/semester. Class-specific subject assignment is not yet modeled.
