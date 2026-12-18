# Student Management System

A beginner-friendly CSE minor project built with Python Flask and SQLite.

## Features
- Admin login (demo credentials)
- Dashboard with student and attendance counts
- Add, view, search, edit and delete student records
- Record daily attendance (Present/Absent)
- Add and delete subject-wise marks (0–100)
- SQLite database is created automatically

## Requirements
- Python 3.9 or newer
- VS Code
- Internet connection for the first-time Flask installation

## Run in VS Code

1. Extract the ZIP file.
2. Open the `Student_Management_System` folder in VS Code.
3. Open Terminal → New Terminal.
4. Create a virtual environment:

   Windows:
   ```bash
   py -m venv venv
   venv\Scripts\activate
   ```

   macOS/Linux:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```

5. Install Flask:
   ```bash
   pip install -r requirements.txt
   ```
6. Start the application:
   ```bash
   python app.py
   ```
7. Open the browser at `http://127.0.0.1:5000`.

## Demo login
- Username: `admin`
- Password: `admin123`

## First demo checklist
1. Log in.
2. Add two sample students with different roll numbers.
3. Search by name or roll number.
4. Edit one record and demonstrate the update.
5. Record attendance for a student.
6. Add a subject result with marks.
7. Delete a sample record if required.

## Database
For local development, the app creates a SQLite database file named `students.db`. On Vercel, set `DATABASE_URL` (or `POSTGRES_URL`) to a hosted PostgreSQL connection string; the app creates the `students`, `attendance`, and `results` tables automatically. If no database URL is configured, the app uses `/tmp/students.db` so the demo can still start, but that storage is temporary and may differ across function instances. Connect PostgreSQL for persistent records.

## Important note
This is an academic demonstration project. The login credentials and Flask secret key are hard-coded for local demonstration only. For real deployment, use hashed passwords, environment-based secrets, CSRF protection, HTTPS, and proper role-based access control.

## Deploy on Vercel

1. Push this project to GitHub.
2. Import the repository in Vercel.
3. Set the Vercel Root Directory to `Student_Management_System` if the repository contains this project in that subfolder.
4. Add a PostgreSQL database through a Vercel Marketplace provider such as Neon or Supabase, then connect it to the Vercel project. Make sure the database URL is available as `DATABASE_URL` or `POSTGRES_URL` in the Production environment.
5. In Vercel Project Settings → Environment Variables, add `SECRET_KEY` with a long random value.
6. Redeploy after connecting the database and adding the environment variables.

The included `vercel.json` routes web requests to `app.py`. The bundled `students.db` is used only for local development; records in it are not copied automatically to PostgreSQL.
