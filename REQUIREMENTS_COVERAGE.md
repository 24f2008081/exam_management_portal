# EMP assignment coverage matrix

This matrix maps the uploaded EMP assignment brief to the current project implementation.

## Mandatory stack

| Assignment requirement | Implementation |
|---|---|
| Flask API | `backend/app.py` and Flask blueprints in `backend/` |
| VueJS UI | Vue 3 CDN app in `frontend/static/app.js` |
| Vue CLI only if required | Not required; CDN integration is used |
| Jinja2 only as CDN entry point | `frontend/templates/index.html` is served as the SPA entry point; UI rendering is Vue |
| Bootstrap only CSS framework | Bootstrap 5 CDN plus small project-specific CSS in `style.css` |
| SQLite only | `backend/database.py`; no ORM or other database |
| Redis caching | `backend/cache.py` |
| Redis + Celery batch jobs | `backend/celery_app.py`, `backend/tasks.py`, `backend/jobs.py` |
| Local machine demo | Flask local server + local Redis + local Celery worker/beat |
| Programmatic database creation | `init_db()` creates all tables/indexes and initial Admin |
| No manual DB creation | No DB Browser or manual database setup required |
| Only allowed frameworks/libraries | Runtime requirements file contains Flask, redis-py and Celery; UI uses Vue and Bootstrap CDNs; remaining code uses Python standard library |

## Authentication and roles

| Requirement | Implementation |
|---|---|
| Student self-registration and login | `POST /api/auth/register`, `POST /api/auth/login` |
| Admin and Examiner login only | Same login endpoint; only Admin-created Examiner accounts; no Admin/Examiner registration path |
| Exactly one pre-created Admin | `init_db()` seeds Admin; partial unique SQLite index prevents a second Admin |
| Unified user model / role access | `users` table and `require_role()` decorator |

## Admin

| Requirement | Implementation |
|---|---|
| Dashboard totals: courses, exams, students, examiners, slots, bookings | `GET /api/admin/dashboard`; Admin Dashboard UI |
| Create/update/remove courses | `POST/PUT/DELETE /api/admin/courses`; removal deactivates to preserve history |
| Create/update/manage examinations | `POST/PUT/DELETE /api/admin/examinations`; deletion only when no booking history |
| Examination rubric CRUD | `GET/POST /api/admin/examinations/<id>/rubrics`, `PUT/DELETE /api/admin/rubrics/<id>` |
| Add/manage Examiners | `POST/GET/PUT/PATCH/DELETE /api/admin/users`; role restricted to Examiner creation; user deactivation preserves history |
| Configure examination timelines | Examination create/edit form and `PUT /api/admin/examinations/<id>` |
| Open/close examiner slot creation | Examination lifecycle `DRAFT → SLOT_CREATION → BOOKING_OPEN` |
| Open/close student booking | Examination lifecycle `BOOKING_OPEN → CLOSED` |
| View all slots and bookings | `GET /api/admin/slots`, `GET /api/admin/bookings` |
| Reschedule examination slots | `PUT /api/admin/slots/<id>` |
| Change assigned examiner | Slot examiner update and per-booking examiner reassignment endpoints |
| Reschedule bookings | `PUT /api/admin/bookings/<id>/reschedule` |
| Reassign student to another Examiner | `PUT /api/admin/bookings/<id>/reassign-examiner`; requires a target available slot belonging to an Examiner assigned to that examination |
| Search students and examiners | `GET /api/admin/users?q=...` searches names, email and department |
| Search examinations and bookings | `GET /api/admin/examinations?q=...`, `GET /api/admin/bookings?q=...` |
| Publish results | `POST /api/admin/examinations/<id>/publish-results`; requires closed/completed exam and no pending evaluations |
| Reports and statistics | `GET /api/admin/reports` and Admin Reports UI |

## Examiner

| Requirement | Implementation |
|---|---|
| Examiner login only after Admin creates account | Admin creates `EXAMINER` user; login checks active status |
| Dashboard: assigned exams, slots, booked students, pending evaluations | `GET /api/examiner/dashboard` and Examiner Dashboard UI |
| View assigned examinations | `GET /api/examiner/examinations` |
| Create slots only during slot-creation period | `POST /api/examiner/slots` checks assignment, lifecycle status and configured dates |
| Update/remove slots before booking starts | `PUT/DELETE /api/examiner/slots/<id>` checks the slot-creation period and booking start |
| View students booked into slots | `GET /api/examiner/bookings` |
| Evaluate using predefined rubric | `GET /api/examiner/bookings/<id>/rubrics`, `POST /api/examiner/evaluations` |
| Submit marks and remarks | Evaluation endpoint validates every rubric score and saves remarks |
| Update examination status / mark completed | `PATCH /api/examiner/examinations/<id>/status`; only after Admin closes exam and pending evaluations are zero |

## Student

| Requirement | Implementation |
|---|---|
| Register, login and update profile | Auth endpoints and `GET/PUT /api/student/profile` |
| Dashboard: available exams/slots, upcoming exams, bookings, published results | `GET /api/student/dashboard` and Student Dashboard UI |
| Search and filter examinations | `GET /api/student/examinations?q=...&exam_type=...`; UI search and type filter |
| Book available slots | `POST /api/student/bookings` |
| View booking status | `GET /api/student/bookings` |
| Cancel before deadline | `POST /api/student/bookings/<id>/cancel` checks booking state and deadline |
| View examination history | `GET /api/student/history` |
| View published marks and examiner feedback | `GET /api/student/results`; unpublished results are hidden |
| Edit profile | `PUT /api/student/profile` |

## Backend jobs

| Requirement | Implementation |
|---|---|
| Daily examination reminder by email / SMS / Chat webhook | Celery task `tasks.send_daily_reminders`, scheduled daily at 08:00 Asia/Kolkata; email contains exam, date/time, examiner and instructions |
| Monthly HTML Admin report | `tasks.send_monthly_report`, scheduled on day 1 at 09:00 Asia/Kolkata; HTML email includes exams conducted, unique students evaluated, completed bookings, pending evaluations and most active examiners |
| Student-triggered CSV history export | `POST /api/student/exports` queues `tasks.generate_student_export` |
| Required CSV columns | Student ID, Examination Name, Course, Examination Date, Examiner, Marks Obtained, Booking Status |
| Alert when export completes | Vue UI polls task status and displays an alert/download when the job is completed |

## Redis caching and business rules

| Requirement | Implementation |
|---|---|
| Cache frequently accessed examinations | Student examination list uses `emp:examinations:list` |
| Cache examination schedules | Per-examination `emp:schedules:<id>` keys |
| Cache examination rubrics | Per-examination `emp:rubrics:<id>` keys |
| Cache expiry | Examinations/schedules use 60 seconds; rubrics use 300 seconds |
| Invalidate changed data | Create/update/status/slot/booking/evaluation/rubric/user/course operations invalidate relevant keys |
| Slot creation only in slot window | Examiner API checks lifecycle + slot creation start/end |
| Student booking only in booking window | Student API checks lifecycle + booking start/end |
| One booking per examination | Transactional check blocks another active or completed booking for same exam |
| Prevent overbooking | `BEGIN IMMEDIATE` transaction and capacity check |
| Mark slot Full at capacity | Booking endpoint updates slot status to `FULL` |
| Evaluate only own booked students | Examiner endpoint verifies booking's slot examiner and active booking status |
| Admin reschedule/reassign | Admin booking/slot endpoints |
| Prevent duplicate booking | Transactional exam-level check plus partial unique index for active student-slot bookings |
| Preserve complete history | Cancel/deactivate instead of hard-delete where historical records may exist; exam hard-delete blocked when bookings exist |
| Admin historical access | Admin examination, slot, booking and report endpoints include historical records |

## Conditions for local demonstration

- Redis Server must be running.
- Flask API, Celery worker and Celery Beat must be started in separate terminals as shown in `README.md`.
- SMTP variables must be configured for email reminders and monthly reports.
- Vue and Bootstrap CDNs require browser internet access.
- The build environment could not run the full Flask/Redis/Celery integration test because those packages/services were unavailable there. Python/JavaScript syntax and SQLite schema/query smoke tests were run; execute the local acceptance checklist in `README.md` before submission.
