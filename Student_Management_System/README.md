# College Student Management System

A Flask application with separate administrator, teacher, and student portals. It preserves the original student, attendance, and result tables while adding related college-management modules.

## Implemented modules

- **Accounts and security:** role-specific sign-in, password hashing, CSRF protection, account password changes, email-based one-time password reset links, protected sessions, and role checks.
- **Administration:** paginated student directory with search and filters; student profile/photo management; teacher accounts; departments; courses; class sections; subject assignments scoped to a teacher and class section; attendance correction audit; fee structures and ledgers; examinations and result publication; library books and issues; notices; leave review; timetable; and downloadable CSV reports.
- **Teacher portal:** assigned classes and students; attendance marking and audited corrections; assignment posting with optional files; submission review and downloads; marks; timetable; and leave requests.
- **Student portal:** profile and private photo; attendance history, monthly percentage, shortage alert and personal CSV download; assignments and file submissions; timetable; results and PDF marksheet; fee ledger, verified payments and receipts; notices; leave; and library.
- **Dashboards:** admission and department charts, attendance and fee summaries, role-specific dashboards, recent records, and quick links.
- **Notifications:** in-app inbox, notice/result/fee/assignment/leave updates, daily due-fee, assignment and exam reminders, optional email delivery, and optional browser push notifications.
- **File storage:** photos are validated, resized and re-encoded; assignment files allow PDF, DOCX and UTF-8 TXT. Downloads are authenticated and scoped to the relevant student or teacher.
- **Online fees:** optional Razorpay checkout creates orders on the server and records a payment only after signature and captured-payment verification. Signed, deduplicated `payment.captured` webhooks provide a second confirmation path.
- **Pagination:** student, attendance, audit, fee-ledger and notification lists are paginated.

## Run locally in VS Code

Use Python 3.10 or newer.

1. Open `Student_Management_System` in VS Code and open a terminal there.
2. Create and activate a virtual environment:

   ```powershell
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

   On macOS/Linux use `python3 -m venv .venv` and `source .venv/bin/activate`.

3. Install dependencies:

   ```bash
   python -m pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`. Set a long random `SECRET_KEY`; leave `DATABASE_URL` blank to use the existing local `students.db` SQLite database.
5. Start the app:

   ```bash
   python app.py
   ```

6. Open `http://127.0.0.1:5000/portals` and choose a portal.

Normal startup creates missing tables additively, seeds role records, and copies legacy attendance rows into the newer subject-aware attendance table. It does not drop or rewrite the original student, attendance or result tables. Local uploaded files are stored privately under `instance/private_uploads`, outside the public static directory.

## Create accounts

Create the first administrator from the project directory:

```bash
flask --app app create-admin
```

The command prompts for a username and a password of at least 12 characters. Admins can add teacher accounts from **Teachers** and can optionally create a student portal account while adding a student. Student sign-in uses the roll number; teacher sign-in uses the employee ID or username.

There are no demo credentials or hard-coded passwords. Configure SMTP for account recovery email. Without SMTP, password-reset requests still show the same privacy-preserving response, but no email can be delivered.

## Database and migrations

- Local development defaults to the existing SQLite database.
- Production should use PostgreSQL. Set `DATABASE_URL` to its connection string; `postgres://` and `postgresql://` URLs are normalized to the psycopg driver.
- Apply migrations with `flask --app app db upgrade`. The included migrations create missing tables and preserve existing records. New integration tables cover class assignments, attachments, gateway orders/events, reset tokens and browser-push subscriptions.
- The SQLite file is not copied to PostgreSQL automatically. Export and migrate existing records separately before changing the production database URL.

## Optional integrations

These integrations are inactive until configured. The application does not report an email, push delivery, file upload, or payment as successful when the corresponding service is unavailable.

### Private file storage

Local development uses a private directory. Vercel disables uploads unless `UPLOADS_S3_BUCKET` is configured. Create a **private** S3 or S3-compatible bucket and provide its bucket name, region, and credentials through the hosting provider's secret environment variables. For an S3-compatible provider, set `AWS_ENDPOINT_URL`. Keep public bucket access disabled; downloads use short-lived signed URLs after the app checks the user's access.

### Email and password recovery

Set `SMTP_HOST`, `SMTP_PORT` (normally 587), `SMTP_USER`, `SMTP_PASSWORD`, and `MAIL_FROM`. Password reset links expire after 60 minutes and can be used once. The SMTP provider must allow outbound mail from the hosting environment.

### Razorpay payments

Create Razorpay API keys and set `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET`. Register `https://your-domain/api/razorpay/webhook` in Razorpay for the `payment.captured` event and set the independent `RAZORPAY_WEBHOOK_SECRET`. Test with Razorpay test credentials before enabling live keys. The browser callback alone cannot create a payment record: the app verifies its HMAC signature and asks Razorpay's Payments API for a captured INR payment matching the stored order and amount. Configure automatic capture in the Razorpay account for successful online checkout.

### Browser push and reminders

Generate a VAPID key pair in a private working directory with `vapid --gen`, then display its public application server key with `vapid --applicationServerKey`. Store the public value in `VAPID_PUBLIC_KEY` and the PEM contents of `private_key.pem` in `VAPID_PRIVATE_KEY`; never commit that private key. Also set `VAPID_SUBJECT`. Users must choose **Enable browser alerts** in a supported browser over HTTPS. Set a long random `CRON_SECRET` in the hosting environment. The included Vercel daily job calls `/api/daily-reminders` at 08:00 UTC and requires `Authorization: Bearer $CRON_SECRET`. The same endpoint can be scheduled by another host. In-app notifications work without push keys; SMTP email reminders require the SMTP settings above.

## Vercel deployment

The included `vercel.json` routes requests to `app.py` and schedules the daily reminder endpoint. Set the Vercel project root directory to `Student_Management_System` if this folder is nested in the repository.

Configure these Production environment variables before using the portal:

- `DATABASE_URL`: managed PostgreSQL connection string
- `SECRET_KEY`: stable, randomly generated secret
- `INITIAL_ADMIN_USERNAME` and `INITIAL_ADMIN_PASSWORD`: set temporarily to provision the first administrator; use a password of at least 12 characters
- `UPLOADS_S3_BUCKET`, `AWS_REGION`, and storage credentials for persistent uploads
- `CRON_SECRET` for the scheduled reminder route
- Optional Razorpay, SMTP and VAPID values described above

After the first administrator is created, remove both initial-admin variables and redeploy. Do not put real credentials in Git. Vercel's local filesystem is temporary; without PostgreSQL, records may disappear across instances or restarts. Photo and assignment uploads remain disabled on Vercel until private object storage is configured.

## Tests

Run the automated route, permission, data-scope, upload, password-reset, payment-verification, webhook, notification, report, and legacy-data tests with:

```bash
python -B -m unittest discover -s tests -v
```

External email, browser-push, S3 and Razorpay services are not contacted by the test suite; provider calls are mocked. Configure and test those integrations with their sandbox credentials in the target hosting environment before relying on them.
