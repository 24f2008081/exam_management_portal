import csv
import os
import smtplib
import html
import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from email.message import EmailMessage
 
from celery_app import celery_app
from database import get_db
 
logger = logging.getLogger(__name__)
 
EXPORT_DIR = Path(__file__).resolve().parent / 'exports'
EXPORT_DIR.mkdir(parents=True, exist_ok=True)
 
 
# ---------- email ----------
 
def send_email(to, subject, text_body, html_body=None):
    host = os.getenv('EMP_SMTP_HOST')
    sender = os.getenv('EMP_EMAIL_FROM', os.getenv('EMP_SMTP_USER', ''))
 
    if not host or not sender:
        raise RuntimeError(
            'Email is not configured. Set EMP_SMTP_HOST and EMP_EMAIL_FROM.'
        )
 
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = sender
    msg['To'] = to
    msg.set_content(text_body)
 
    if html_body:
        msg.add_alternative(html_body, subtype='html')
 
    port = int(os.getenv('EMP_SMTP_PORT', '587'))
 
    with smtplib.SMTP(host, port, timeout=25) as smtp:
        smtp.starttls()
 
        user = os.getenv('EMP_SMTP_USER')
        password = os.getenv('EMP_SMTP_PASSWORD')
 
        # some relays don't need a login
        if user and password:
            smtp.login(user, password)
 
        smtp.send_message(msg)
 
 
# ---------- 1. daily reminders (runs 8:00 IST, see celery_app) ----------
 
@celery_app.task(name='tasks.send_daily_reminders')
def send_daily_reminders():
    # remind students about exams happening tomorrow
    target_date = (datetime.now().date() + timedelta(days=1)).isoformat()
 
    c = get_db()
 
    sent = 0
    failed = 0
    errors = []
 
    try:
        rows = c.execute(
            """
            SELECT
                u.email,
                u.name AS student,
                e.name AS exam,
                e.instructions,
                s.slot_date,
                s.start_time,
                s.end_time,
                ex.name AS examiner
            FROM bookings b
            JOIN users u ON u.id=b.student_id
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN users ex ON ex.id=s.examiner_id
            WHERE b.status='BOOKED'
              AND u.status='ACTIVE'
              AND s.slot_date=?
            ORDER BY s.start_time
            """,
            (target_date,)
        ).fetchall()
 
        for r in rows:
            if not r['email']:
                failed += 1
                errors.append(f"Missing email for student {r['student']}")
                continue
 
            instructions = (
                r['instructions']
                or 'Please follow the instructions shared by your course faculty.'
            )
 
            body = (
                f"Hello {r['student']},\n\n"
                f"Your examination reminder:\n\n"
                f"Examination: {r['exam']}\n"
                f"Date: {r['slot_date']}\n"
                f"Time: {r['start_time']} - {r['end_time']}\n"
                f"Assigned examiner: {r['examiner']}\n"
                f"Instructions: {instructions}\n\n"
                f"Please be available on time.\n"
                f"Regards,\nExamination Management Portal"
            )
 
            # escape everything that goes into the HTML version
            safe = {
                key: html.escape(str(r[key] or ''))
                for key in (
                    'student', 'exam', 'slot_date',
                    'start_time', 'end_time', 'examiner'
                )
            }
            safe_instructions = html.escape(str(instructions))
 
            html_body = f"""
            <html>
            <body>
                <h2>Examination Reminder</h2>
                <p>Hello {safe['student']},</p>
                <p>This is a reminder for your upcoming examination.</p>
 
                <table border="1" cellpadding="8" cellspacing="0">
                    <tr><th>Examination</th><td>{safe['exam']}</td></tr>
                    <tr><th>Date</th><td>{safe['slot_date']}</td></tr>
                    <tr><th>Time</th><td>{safe['start_time']} - {safe['end_time']}</td></tr>
                    <tr><th>Assigned Examiner</th><td>{safe['examiner']}</td></tr>
                    <tr><th>Instructions</th><td>{safe_instructions}</td></tr>
                </table>
 
                <p>Please be available on time.</p>
                <p>Regards,<br>Examination Management Portal</p>
            </body>
            </html>
            """
 
            # one failed email shouldn't stop the rest
            try:
                send_email(r['email'], 'Examination Reminder', body, html_body)
                sent += 1
            except Exception as e:
                failed += 1
                errors.append(f"Email failed for {r['email']}: {str(e)[:200]}")
                logger.exception("Daily reminder failed for %s", r['email'])
 
        return {
            'target_date': target_date,
            'total_reminders': len(rows),
            'sent': sent,
            'failed': failed,
            'errors': errors
        }
 
    finally:
        c.close()
 
 
# ---------- 2. monthly admin report (1st of the month, 9:00 IST) ----------
 
@celery_app.task(name='tasks.send_monthly_report')
def send_monthly_report():
    # report covers the previous calendar month: [start, end)
    today = datetime.now().date()
    first_this_month = today.replace(day=1)
    last_prev_month = first_this_month - timedelta(days=1)
    first_prev_month = last_prev_month.replace(day=1)
 
    start = first_prev_month.isoformat()
    end = first_this_month.isoformat()
 
    c = get_db()
 
    try:
        stats = c.execute(
            """
            SELECT
                COUNT(DISTINCT CASE
                    WHEN e.status IN ('CLOSED', 'COMPLETED') THEN e.id
                END) AS examinations_conducted,
 
                COUNT(DISTINCT CASE
                    WHEN v.status='SUBMITTED' THEN v.student_id
                END) AS students_evaluated,
 
                COUNT(DISTINCT CASE
                    WHEN b.status='COMPLETED' THEN b.id
                END) AS completed_bookings,
 
                COUNT(DISTINCT CASE
                    WHEN b.status='BOOKED'
                     AND (v.id IS NULL OR v.status!='SUBMITTED')
                    THEN b.id
                END) AS pending_evaluations
 
            FROM examinations e
            LEFT JOIN slots s ON s.examination_id=e.id
            LEFT JOIN bookings b ON b.slot_id=s.id
            LEFT JOIN evaluations v ON v.booking_id=b.id
            WHERE s.slot_date>=?
              AND s.slot_date<?
            """,
            (start, end)
        ).fetchone()
 
        # top 10 examiners by submitted evaluations
        active = c.execute(
            """
            SELECT u.name, COUNT(v.id) AS evaluations
            FROM users u
            JOIN evaluations v
                ON v.examiner_id=u.id AND v.status='SUBMITTED'
            JOIN bookings b ON b.id=v.booking_id
            JOIN slots s ON s.id=b.slot_id
            WHERE s.slot_date>=?
              AND s.slot_date<?
            GROUP BY u.id
            ORDER BY evaluations DESC, u.name
            LIMIT 10
            """,
            (start, end)
        ).fetchall()
 
        admins = c.execute(
            """
            SELECT email
            FROM users
            WHERE role='ADMIN'
              AND status='ACTIVE'
              AND email IS NOT NULL
              AND email!=''
            """
        ).fetchall()
 
        labels = [
            ('Examinations Conducted', stats['examinations_conducted']),
            ('Students Evaluated', stats['students_evaluated']),
            ('Completed Bookings', stats['completed_bookings']),
            ('Pending Evaluations', stats['pending_evaluations']),
        ]
 
        active_text = (
            '\n'.join(f"{x['name']}: {x['evaluations']} evaluations" for x in active)
            or 'No examiner evaluations in this period.'
        )
 
        body = (
            f"Monthly Examination Report\n"
            f"Period: {start} to {end}\n\n"
            + '\n'.join(f'{name}: {value}' for name, value in labels)
            + '\n\nMost Active Examiners:\n'
            + active_text
        )
 
        rows_html = ''.join(
            f"<tr><th>{html.escape(str(name))}</th>"
            f"<td>{value if value is not None else 0}</td></tr>"
            for name, value in labels
        )
 
        examiner_html = ''.join(
            f"<li>{html.escape(str(x['name']))}: {x['evaluations']} evaluations</li>"
            for x in active
        ) or '<li>No examiner evaluations in this period.</li>'
 
        html_body = f"""
        <html>
        <body>
            <h1>Monthly Examination Report</h1>
 
            <p><strong>Reporting Period:</strong> {start} to {end}</p>
 
            <h2>Examination Statistics</h2>
            <table border="1" cellpadding="8" cellspacing="0">
                <tr><th>Metric</th><th>Count</th></tr>
                {rows_html}
            </table>
 
            <h2>Most Active Examiners</h2>
            <ol>
                {examiner_html}
            </ol>
 
            <p>Regards,<br>Examination Management Portal</p>
        </body>
        </html>
        """
 
        notified = 0
        failed = 0
        errors = []
 
        for admin in admins:
            try:
                send_email(
                    admin['email'],
                    'Monthly EMP Examination Report',
                    body,
                    html_body
                )
                notified += 1
            except Exception as e:
                failed += 1
                errors.append(f"{admin['email']}: {str(e)[:200]}")
                logger.exception(
                    "Monthly report email failed for %s", admin['email']
                )
 
        return {
            'period_start': start,
            'period_end': end,
            'admins_notified': notified,
            'email_failures': failed,
            'statistics': dict(stats),
            'active_examiners': [dict(x) for x in active],
            'errors': errors
        }
 
    finally:
        c.close()
 
 
# ---------- 3. student CSV export ----------
 
@celery_app.task(name='tasks.generate_student_export')
def generate_student_export(task_id, student_id):
    c = get_db()
    path = None
 
    try:
        # task_id ends up in a filename, so make sure it really is a UUID
        task_id = str(uuid.UUID(str(task_id)))
        student_id = int(student_id)
        path = EXPORT_DIR / f'{task_id}.csv'
 
        job = c.execute(
            "SELECT id FROM export_jobs WHERE task_id=? AND student_id=?",
            (task_id, student_id)
        ).fetchone()
 
        if not job:
            raise ValueError('Export job not found.')
 
        c.execute(
            """
            UPDATE export_jobs
            SET status='RUNNING', error=NULL
            WHERE task_id=? AND student_id=?
            """,
            (task_id, student_id)
        )
        c.commit()
 
        rows = c.execute(
            """
            SELECT
                u.id AS student_id,
                e.name AS examination_name,
                co.course_code || ' - ' || co.course_name AS course,
                s.slot_date AS examination_date,
                ex.name AS examiner,
                v.total_marks AS marks_obtained,
                b.status AS booking_status
            FROM bookings b
            JOIN users u ON u.id=b.student_id
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            JOIN users ex ON ex.id=s.examiner_id
            LEFT JOIN evaluations v ON v.booking_id=b.id
            WHERE b.student_id=?
            ORDER BY s.slot_date, s.start_time
            """,
            (student_id,)
        ).fetchall()
 
        headers = [
            'Student ID',
            'Examination Name',
            'Course',
            'Examination Date',
            'Examiner',
            'Marks Obtained',
            'Booking Status'
        ]
 
        # utf-8-sig adds a BOM so Excel opens it with the right encoding
        with path.open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerow(headers)
 
            for row in rows:
                writer.writerow([
                    row['student_id'],
                    row['examination_name'],
                    row['course'],
                    row['examination_date'],
                    row['examiner'],
                    row['marks_obtained'],
                    row['booking_status']
                ])
 
        c.execute(
            """
            UPDATE export_jobs
            SET status='COMPLETED',
                filename=?,
                error=NULL,
                completed_at=CURRENT_TIMESTAMP
            WHERE task_id=? AND student_id=?
            """,
            (path.name, task_id, student_id)
        )
        c.commit()
 
        return {
            'filename': path.name,
            'rows': len(rows),
            'alert': 'Your examination history CSV is ready.'
        }
 
    except Exception as e:
        # don't leave a half-written CSV behind
        if path and path.exists():
            try:
                path.unlink()
            except OSError:
                logger.exception('Could not remove incomplete export file.')
 
        try:
            c.execute(
                """
                UPDATE export_jobs
                SET status='FAILED', error=?, filename=NULL
                WHERE task_id=?
                """,
                (str(e)[:500], str(task_id))
            )
            c.commit()
        except Exception:
            c.rollback()
            logger.exception('Could not update failed export job.')
 
        logger.exception('Student CSV export failed for task %s', task_id)
 
        # re-raise so Celery also records the task as failed
        raise
 
    finally:
        c.close()
 