# ExamFlow — Examination Management Portal

This project is built with the required stack only:

- **Flask** — API and session authentication
- **Vue 3 (CDN)** — user interface
- **Bootstrap 5** — styling and responsive layout
- **Jinja2** — only the HTML entry point; the application UI is Vue
- **SQLite** — only database; all tables and the initial Admin are created programmatically
- **Redis** — cache and Celery broker/result backend
- **Celery + Redis** — scheduled reminders, monthly report, and asynchronous CSV export

No Flask-Cors, ORM, second database, frontend framework, or additional CSS framework is used. Vue and Bootstrap are loaded from their CDNs, so the browser needs internet access when opening the local demo.

## Project layout

- `backend/database.py` — SQLite schema, indexes, database initialization, password hashing, one pre-created Admin
- `backend/auth.py` — student registration, login, logout, session restoration
- `backend/admin.py` — Admin dashboard, user/course/examination/rubric management, examiner assignment, timelines, slots, bookings, rescheduling, examiner reassignment, result publication, reports
- `backend/examiner.py` — examiner dashboard, assigned examinations, slot CRUD, booked students, rubric evaluation, completion
- `backend/student.py` — student dashboard, profile, examination search, booking/cancellation, history, results
- `backend/cache.py` — Redis cache, expiry and invalidation
- `backend/celery_app.py`, `backend/tasks.py` — scheduled jobs and CSV task
- `backend/jobs.py` — asynchronous CSV export API and download
- `frontend/templates/index.html` — Vue application entry point
- `frontend/static/app.js`, `style.css` — Vue UI and Bootstrap-based styling

## Requirements

- Python 3.10+
- Redis server running locally
- A browser with internet access for Vue and Bootstrap CDN assets

Install dependencies from the project root:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

The `backend/requirements.txt` intentionally contains only Flask, redis-py and Celery. Redis Server itself must be installed and running separately.

## Configure and run (Windows PowerShell)

Use a strong private password for the initial Admin. Set these environment variables in each terminal before starting its process. The `.env.example` file is a reference only; the project does not load `.env` files through an extra library.

```powershell
$env:EMP_SECRET_KEY = "replace-with-a-long-random-secret"
$env:EMP_ADMIN_EMAIL = "admin@emp.local"
$env:EMP_ADMIN_PASSWORD = "ChangeThisAdminPassword123!"
$env:REDIS_URL = "redis://localhost:6379/0"
```

Start Redis Server first. Then open three PowerShell terminals in the `EMP_COMPLETE` project folder.

**Terminal 1 — Flask API and Vue UI**

```powershell
.\.venv\Scripts\Activate.ps1
$env:EMP_SECRET_KEY = "replace-with-a-long-random-secret"
$env:EMP_ADMIN_EMAIL = "admin@emp.local"
$env:EMP_ADMIN_PASSWORD = "ChangeThisAdminPassword123!"
$env:REDIS_URL = "redis://localhost:6379/0"
python backend\app.py
```

The first startup creates `backend/emp.db`, all tables/indexes, and exactly one Admin account. Do not create the database manually. Open `http://127.0.0.1:5000`.

**Terminal 2 — Celery worker**

```powershell
.\.venv\Scripts\Activate.ps1
$env:REDIS_URL = "redis://localhost:6379/0"
cd backend
celery -A celery_app.celery_app worker --loglevel=info --pool=solo
```

**Terminal 3 — Celery Beat scheduler**

```powershell
.\.venv\Scripts\Activate.ps1
$env:REDIS_URL = "redis://localhost:6379/0"
cd backend
celery -A celery_app.celery_app beat --loglevel=info
```

## Email configuration for scheduled jobs

The daily reminder and monthly Admin report require a working SMTP account. Configure these variables in the Flask and Celery terminals:

```powershell
$env:EMP_SMTP_HOST = "your-smtp-host"
$env:EMP_SMTP_PORT = "587"
$env:EMP_SMTP_USER = "your-smtp-username"
$env:EMP_SMTP_PASSWORD = "your-smtp-app-password"
$env:EMP_EMAIL_FROM = "your-sender-address"
```

- Daily examination reminder: scheduled every day at **08:00 Asia/Kolkata** for students with a booking on the following day. Includes examination, date/time, assigned examiner and instructions.
- Monthly Admin report: scheduled on the **1st day of each month at 09:00 Asia/Kolkata**. Generates an HTML email with examinations conducted, students evaluated, completed bookings, pending evaluations and most active examiners.
- Student CSV export: triggered from the Student dashboard or bookings page. The worker generates a CSV with Student ID, Examination Name, Course, Examination Date, Examiner, Marks Obtained and Booking Status. The UI polls the job and automatically alerts/downloads when it is ready.

## Main workflow

1. The pre-created Admin logs in. Admin creates courses and examiner accounts.
2. Admin creates an examination, configures slot-creation and booking windows, assigns one or more examiners, and creates rubric criteria whose maximum marks add up to the examination maximum.
3. Admin moves the examination from `DRAFT` to `SLOT_CREATION`.
4. Assigned examiners create, update or remove their slots only during the configured slot-creation period and before booking starts.
5. Admin moves the examination to `BOOKING_OPEN`. Students register, search/filter available examinations and book one slot per examination.
6. Capacity is checked transactionally; a slot is marked `FULL` when capacity is reached. Students may cancel only while booking remains open and before the booking deadline.
7. Examiners view booked students and submit marks/remarks against every rubric criterion. Evaluated bookings become `COMPLETED`.
8. Admin closes the examination, checks pending evaluations, marks it completed, and publishes results. Students can then view marks and feedback.
9. Admin can search users/examinations/bookings, view all slots and historical bookings, reschedule slots/bookings, and reassign a student to another assigned examiner's available slot.

## API overview

- Authentication: `/api/auth/register`, `/api/auth/login`, `/api/auth/me`, `/api/auth/logout`
- Admin: `/api/admin/dashboard`, `/users`, `/courses`, `/examiners`, `/examinations`, `/slots`, `/bookings`, `/reports`
- Admin management endpoints: course `PUT/DELETE`; user `PUT/PATCH/DELETE`; examination `PUT/DELETE`, `/examiners`, `/status`, `/rubrics`; rubric `PUT/DELETE`; slot `PUT/DELETE`; booking `DELETE`, `/reschedule`, `/reassign-examiner`; `/publish-results`
- Examiner: `/api/examiner/dashboard`, `/examinations`, `/slots`, `/bookings`, `/evaluations`, `/examinations/<id>/status`
- Student: `/api/student/dashboard`, `/profile`, `/examinations`, `/bookings`, `/history`, `/results`, `/exports`
- Health: `/api/health` (also reports Redis connectivity)

## Data preservation and removal behavior

- Removing a course deactivates it; existing examination history remains.
- Removing/deactivating a student or examiner disables their login but preserves records that reference them.
- An examination can be permanently deleted only when it has no booking history. Examinations with bookings are retained to preserve audit/history data.
- Removing a slot marks it cancelled; Admin cancellation also cancels active bookings for that slot while preserving their records.
- Rubrics are locked after the first evaluation is submitted so historical scores are not silently redefined.

## Verification status and limitations

The source files pass Python syntax compilation and the JavaScript file passes Node syntax checking. The SQLite schema and programmatic single-Admin creation were smoke-tested. A full Flask/Redis/Celery end-to-end run was **not** performed in the build environment because the required packages and Redis server were not available there. Run the local workflow above and verify your course's rubric before submission. Scheduled email jobs will retry if SMTP is unavailable; set the SMTP variables before relying on them.

## Local acceptance checklist

Use a fresh local database for the first run, then test the full sequence with separate browser sessions (or separate browsers) for Admin, Examiner and Student:

1. Confirm `/api/health` reports `redis: true`; confirm the Admin account already exists and that no Admin registration option is shown.
2. As Admin, create a course and examiner; edit the course and examiner; deactivate/reactivate the examiner.
3. Create an examination with a future slot-creation window, a later booking window, an assigned examiner, and a maximum mark value. Add multiple rubric criteria whose maximum marks sum exactly to the examination maximum.
4. Move the examination to `SLOT_CREATION`. As the assigned Examiner, create slots; edit and remove a slot before booking starts. Confirm an unassigned examiner and an out-of-window request are rejected.
5. Move the examination to `BOOKING_OPEN`. Register a Student; search/filter the examination; book a slot. Try booking a second slot in the same examination and try exceeding slot capacity; both should be rejected. Confirm the full slot shows `FULL`.
6. Cancel a booking before the booking deadline and confirm the seat becomes available. Confirm cancellation is rejected after the booking window closes. Rebook if needed and verify the cancellation record remains in history.
7. As Admin, view all slots and bookings; reschedule a booking; reassign a student to another examiner who has an available slot for that examination; cancel a booking if needed.
8. As Examiner, view the booked students and submit marks for every rubric criterion plus remarks. Confirm unassigned examiners cannot access/evaluate that booking.
9. As Admin, move the examination to `CLOSED`, verify it cannot be completed while evaluations are pending, mark it `COMPLETED`, and publish results. Confirm the Student can see marks and feedback only after publication.
10. As Student, update profile, view booking status/history, and export the CSV. Keep the Celery worker running and confirm the UI automatically alerts/downloads when the export completes.
11. Configure SMTP and keep Celery Beat + worker running to test the daily reminder and first-of-month HTML report. The scheduled tasks cannot deliver email until valid SMTP settings are supplied. Keep the machine's local timezone set to Asia/Kolkata for the date-window checks and report-period calculations.


