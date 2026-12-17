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
SQLite database file `students.db` is created automatically in this folder the first time the app runs. Tables: `students`, `attendance`, `results`.

## Important note
This is an academic demonstration project. The login credentials and Flask secret key are hard-coded for local demonstration only. For real deployment, use hashed passwords, environment-based secrets, CSRF protection, HTTPS, and proper role-based access control.

## Deploy on Vercel

1. Push this project to GitHub.
2. Import the repository in Vercel.
3. Keep the default framework/preset settings and deploy.
4. In Vercel Project Settings → Environment Variables, add:
   - `SECRET_KEY` = a long random secret value
5. Redeploy the project after adding the variable.

The included `vercel.json` routes web requests to `app.py`.

> **Database note:** This project uses SQLite for a simple local academic demo. Vercel serverless deployments have ephemeral filesystems, so database changes may be reset during redeployment or cold starts. For permanent production data, replace SQLite with a hosted database such as Vercel Postgres or another managed database.
