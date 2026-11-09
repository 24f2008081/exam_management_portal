import uuid
from datetime import datetime
from pathlib import Path
 
from flask import Blueprint, request, jsonify, session, send_file
 
from database import get_db
from common import require_role
from cache import get_cached, set_cached, invalidate_examination_cache
from tasks import generate_student_export
 
student_bp = Blueprint('student', __name__, url_prefix='/api/student')
 
 
# ---------- helpers ----------
 
def _bad(message, code=400):
    return jsonify(error=message), code
 
 
def _booking_is_open(exam):
    """Is student booking currently open for this examination row?
 
    Works on sqlite rows and on plain dicts. Rows that come from a join with
    slots carry the exam's status as exam_status, because plain `status`
    would be the slot's.
    """
    keys = exam.keys()
 
    if "exam_status" in keys:
        status = exam["exam_status"]
    elif "status" in keys:
        status = exam["status"]
    else:
        return False
 
    if str(status or "").strip().upper() != "BOOKING_OPEN":
        return False
 
    try:
        manual_override = int(exam["manual_override"] or 0)
    except (ValueError, TypeError, KeyError, IndexError):
        manual_override = 0
 
    # admin forced booking open, so the date window doesn't matter
    if manual_override == 1:
        return True
 
    if "booking_start" not in keys or "booking_end" not in keys:
        return False
 
    start = exam["booking_start"]
    end = exam["booking_end"]
 
    if not start or not end:
        return False
 
    try:
        start = datetime.fromisoformat(str(start).replace("T", " "))
        end = datetime.fromisoformat(str(end).replace("T", " "))
        return start <= datetime.now() <= end
    except (ValueError, TypeError):
        return False
 
 
def _slot_booked_count(c, slot_id):
    return c.execute(
        "SELECT COUNT(*) FROM bookings WHERE slot_id=? AND status='BOOKED'",
        (slot_id,)
    ).fetchone()[0]
 
 
def _sync_slot_status(c, slot_id):
    # FULL when bookings reach capacity, otherwise AVAILABLE.
    # Cancelled / completed slots are left alone.
    c.execute(
        """
        UPDATE slots
        SET status = CASE
            WHEN status IN ('CANCELLED', 'COMPLETED') THEN status
            WHEN (
                SELECT COUNT(*) FROM bookings b
                WHERE b.slot_id=slots.id AND b.status='BOOKED'
            ) >= capacity THEN 'FULL'
            ELSE 'AVAILABLE'
        END
        WHERE id=?
        """,
        (slot_id,)
    )
 
 
def _get_cached_rows(c, key, sql, params=(), ttl=60):
    """Rows from Redis if cached, otherwise from SQLite (then cached).
 
    get_cached / set_cached swallow Redis errors, so a Redis outage just
    means we query SQLite every time.
    """
    cached = get_cached(key)
 
    if cached is not None:
        return cached
 
    rows = [dict(row) for row in c.execute(sql, params).fetchall()]
    set_cached(key, rows, ttl)
 
    return rows
 
 
# ---------- dashboard ----------
 
@student_bp.get('/dashboard')
@require_role('STUDENT')
def dashboard():
    c = get_db()
 
    try:
        uid = session['user_id']
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
 
        upcoming = c.execute(
            """
            SELECT
                e.name AS examination_name,
                co.course_code,
                s.slot_date,
                s.start_time,
                s.end_time,
                u.name AS examiner_name,
                b.status AS booking_status
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            JOIN users u ON u.id=s.examiner_id
            WHERE b.student_id=?
              AND b.status='BOOKED'
              AND datetime(s.slot_date || ' ' || s.start_time)>=datetime(?)
            ORDER BY s.slot_date, s.start_time
            LIMIT 10
            """,
            (uid, now)
        ).fetchall()
 
        exam_rows = c.execute(
            """
            SELECT e.*, co.status AS course_status
            FROM examinations e
            JOIN courses co ON co.id=e.course_id
            WHERE co.status='ACTIVE'
            """
        ).fetchall()
 
        bookable_exam_ids = {
            row['id'] for row in exam_rows if _booking_is_open(row)
        }
        available_examinations = len(bookable_exam_ids)
 
        slot_rows = c.execute(
            """
            SELECT
                s.id,
                s.capacity,
                s.status AS slot_status,
                s.slot_date,
                s.start_time,
                e.id AS examination_id,
                e.status AS exam_status,
                e.manual_override,
                e.booking_start,
                e.booking_end
            FROM slots s
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            JOIN users u ON u.id=s.examiner_id
            WHERE co.status='ACTIVE'
              AND u.status='ACTIVE'
              AND s.status NOT IN ('CANCELLED', 'COMPLETED')
              AND datetime(s.slot_date || ' ' || s.start_time)>=datetime(?)
            """,
            (now,)
        ).fetchall()
 
        # count slots that still have a free seat in an open examination
        available_slots = 0
 
        for slot in slot_rows:
            if slot['examination_id'] not in bookable_exam_ids:
                continue
 
            if not _booking_is_open(slot):
                continue
 
            if _slot_booked_count(c, slot['id']) < slot['capacity']:
                available_slots += 1
 
        active_bookings = c.execute(
            "SELECT COUNT(*) FROM bookings WHERE student_id=? AND status='BOOKED'",
            (uid,)
        ).fetchone()[0]
 
        published_result_count = c.execute(
            """
            SELECT COUNT(*)
            FROM evaluations v
            JOIN bookings b ON b.id=v.booking_id
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            WHERE v.student_id=?
              AND v.status='SUBMITTED'
              AND e.results_published=1
            """,
            (uid,)
        ).fetchone()[0]
 
        published_results = c.execute(
            """
            SELECT
                e.name AS examination_name,
                co.course_code,
                v.total_marks,
                v.remarks,
                v.evaluation_date
            FROM evaluations v
            JOIN bookings b ON b.id=v.booking_id
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            WHERE v.student_id=?
              AND v.status='SUBMITTED'
              AND e.results_published=1
            ORDER BY v.evaluation_date DESC
            LIMIT 5
            """,
            (uid,)
        ).fetchall()
 
        return jsonify(
            available_examinations=available_examinations,
            available_slots=available_slots,
            active_bookings=active_bookings,
            published_result_count=published_result_count,
            published_results=[dict(x) for x in published_results],
            upcoming=[dict(x) for x in upcoming]
        )
    finally:
        c.close()
 
 
# ---------- profile ----------
 
@student_bp.get('/profile')
@require_role('STUDENT')
def profile():
    c = get_db()
 
    try:
        row = c.execute(
            "SELECT id, name, email, department, contact FROM users WHERE id=?",
            (session['user_id'],)
        ).fetchone()
 
        return jsonify(user=dict(row) if row else {})
    finally:
        c.close()
 
 
@student_bp.put('/profile')
@require_role('STUDENT')
def update_profile():
    d = request.get_json(silent=True) or {}
 
    name = str(d.get('name', '')).strip()
 
    if not name:
        return _bad('Name cannot be empty.')
 
    c = get_db()
 
    try:
        c.execute(
            "UPDATE users SET name=?, department=?, contact=? WHERE id=?",
            (
                name,
                d.get('department', ''),
                d.get('contact', ''),
                session['user_id']
            )
        )
        c.commit()
 
        return jsonify(message='Profile updated.')
    finally:
        c.close()
 
 
# ---------- browse examinations ----------
 
@student_bp.get('/examinations')
@require_role('STUDENT')
def examinations():
    q = request.args.get('q', '').strip().lower()
    exam_type = request.args.get('exam_type', '').strip().lower()
    course_id = request.args.get('course_id', '').strip()
 
    c = get_db()
 
    try:
        rows = _get_cached_rows(
            c,
            'emp:examinations:list',
            """
            SELECT
                e.id AS examination_id,
                e.course_id,
                e.name AS examination_name,
                e.exam_type,
                e.duration_minutes,
                e.max_marks,
                e.booking_start,
                e.booking_end,
                e.manual_override,
                e.status,
                e.instructions,
                c.course_code,
                c.course_name
            FROM examinations e
            JOIN courses c ON c.id=e.course_id
            WHERE e.status='BOOKING_OPEN'
              AND c.status='ACTIVE'
            ORDER BY e.id DESC
            """,
            ttl=60
        )
 
        exams = []
        now = datetime.now()
 
        for row in rows:
            # the cached list only filters on status, the booking window
            # has to be checked on every request
            if not _booking_is_open(row):
                continue
 
            exam = dict(row)
            eid = exam['examination_id']
 
            slots = _get_cached_rows(
                c,
                f'emp:schedules:{eid}',
                """
                SELECT
                    s.id AS slot_id,
                    s.slot_date,
                    s.start_time,
                    s.end_time,
                    s.capacity,
                    s.meeting_link,
                    s.status AS slot_status,
                    u.name AS examiner_name,
                    (
                        SELECT COUNT(*) FROM bookings b
                        WHERE b.slot_id=s.id AND b.status='BOOKED'
                    ) AS booked_count
                FROM slots s
                JOIN users u ON u.id=s.examiner_id
                WHERE s.examination_id=?
                  AND s.status NOT IN ('CANCELLED', 'COMPLETED')
                  AND u.status='ACTIVE'
                ORDER BY s.slot_date, s.start_time
                """,
                (eid,),
                ttl=30
            )
 
            available = []
 
            for slot_data in slots:
                slot = dict(slot_data)
 
                slot_start = datetime.strptime(
                    f"{slot['slot_date']} {slot['start_time']}",
                    '%Y-%m-%d %H:%M'
                )
 
                if slot_start <= now:
                    continue
 
                slot['available_seats'] = max(
                    0, int(slot['capacity']) - int(slot['booked_count'])
                )
 
                if slot['available_seats'] > 0:
                    available.append(slot)
 
            exam['slots'] = available
 
            # filters from the query string
            searchable = ' '.join(
                str(exam.get(k, ''))
                for k in ('examination_name', 'exam_type', 'course_code', 'course_name')
            ).lower()
 
            if q and q not in searchable:
                continue
 
            if exam_type and str(exam.get('exam_type', '')).lower() != exam_type:
                continue
 
            if course_id and str(exam.get('course_id', '')) != course_id:
                continue
 
            exams.append(exam)
 
        return jsonify(examinations=exams)
    finally:
        c.close()
 
 
# ---------- history ----------
 
@student_bp.get('/history')
@require_role('STUDENT')
def history():
    c = get_db()
 
    try:
        rows = c.execute(
            """
            SELECT
                b.id AS booking_id,
                b.status AS booking_status,
                b.booking_date,
                s.slot_date,
                s.start_time,
                s.end_time,
                e.name AS examination_name,
                e.exam_type,
                e.status AS examination_status,
                co.course_code,
                co.course_name,
                u.name AS examiner_name,
                v.total_marks,
                v.remarks,
                v.evaluation_date,
                e.results_published
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            JOIN users u ON u.id=s.examiner_id
            LEFT JOIN evaluations v ON v.booking_id=b.id
            WHERE b.student_id=?
            ORDER BY s.slot_date DESC, s.start_time DESC
            """,
            (session['user_id'],)
        ).fetchall()
 
        return jsonify(history=[dict(x) for x in rows])
    finally:
        c.close()
 
 
# ---------- book a slot ----------
 
@student_bp.post('/bookings')
@require_role('STUDENT')
def book_slot():
    d = request.get_json(silent=True) or {}
    sid = d.get('slot_id')
 
    if sid in (None, ''):
        return _bad('Select a slot to book.')
 
    try:
        sid = int(sid)
    except (ValueError, TypeError):
        return _bad('Invalid slot ID.')
 
    c = get_db()
 
    try:
        # take the write lock now so two students can't grab the last seat
        c.execute('BEGIN IMMEDIATE')
 
        slot = c.execute(
            """
            SELECT
                s.*,
                e.status AS exam_status,
                e.manual_override,
                e.booking_start,
                e.booking_end,
                e.course_id,
                co.status AS course_status,
                u.status AS examiner_status
            FROM slots s
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            JOIN users u ON u.id=s.examiner_id
            WHERE s.id=?
            """,
            (sid,)
        ).fetchone()
 
        if not slot:
            c.rollback()
            return _bad('Slot not found.', 404)
 
        exam_status = str(slot['exam_status'] or '').strip().upper()
 
        try:
            manual_override = int(slot['manual_override'] or 0)
        except (ValueError, TypeError):
            manual_override = 0
 
        if exam_status != 'BOOKING_OPEN':
            c.rollback()
            return _bad('Student booking is not currently open.', 403)
 
        # manual override skips only the date window, not the status check
        if manual_override != 1:
            start = slot['booking_start']
            end = slot['booking_end']
 
            if not start or not end:
                c.rollback()
                return _bad('Student booking is not currently open.', 403)
 
            try:
                start = datetime.fromisoformat(str(start).replace('T', ' '))
                end = datetime.fromisoformat(str(end).replace('T', ' '))
 
                if not (start <= datetime.now() <= end):
                    c.rollback()
                    return _bad('Student booking is not currently open.', 403)
 
            except (ValueError, TypeError):
                c.rollback()
                return _bad('Invalid examination booking window.', 400)
 
        if slot['course_status'] != 'ACTIVE':
            c.rollback()
            return _bad('This course is inactive.', 403)
 
        if slot['examiner_status'] != 'ACTIVE':
            c.rollback()
            return _bad('This examiner is inactive.', 403)
 
        if slot['status'] in ('CANCELLED', 'COMPLETED'):
            c.rollback()
            return _bad('This slot is not available.')
 
        if slot['status'] == 'FULL':
            c.rollback()
            return _bad('Slot is full.', 409)
 
        slot_start = datetime.strptime(
            f"{slot['slot_date']} {slot['start_time']}", '%Y-%m-%d %H:%M'
        )
 
        if slot_start <= datetime.now():
            c.rollback()
            return _bad('Cannot book a slot that has already started.')
 
        # one booking per student per examination
        duplicate = c.execute(
            """
            SELECT 1
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            WHERE b.student_id=?
              AND s.examination_id=?
              AND b.status IN ('BOOKED', 'COMPLETED')
            LIMIT 1
            """,
            (session['user_id'], slot['examination_id'])
        ).fetchone()
 
        if duplicate:
            c.rollback()
            return _bad('You already have a booking for this examination.', 409)
 
        # status said AVAILABLE but the count says otherwise: fix it up
        if _slot_booked_count(c, sid) >= slot['capacity']:
            c.execute("UPDATE slots SET status='FULL' WHERE id=?", (sid,))
            c.commit()
            invalidate_examination_cache(slot['examination_id'])
            return _bad('Slot is full.', 409)
 
        cur = c.execute(
            "INSERT INTO bookings(student_id, slot_id) VALUES (?, ?)",
            (session['user_id'], sid)
        )
 
        _sync_slot_status(c, sid)
        c.commit()
        invalidate_examination_cache(slot['examination_id'])
 
        return jsonify(
            message='Slot booked successfully.', booking_id=cur.lastrowid
        ), 201
 
    except Exception:
        c.rollback()
        return _bad('Booking failed. Please refresh and try again.', 409)
 
    finally:
        c.close()
 
 
# ---------- my bookings ----------
 
@student_bp.get('/bookings')
@require_role('STUDENT')
def my_bookings():
    c = get_db()
 
    try:
        rows = c.execute(
            """
            SELECT
                b.id AS booking_id,
                b.status AS booking_status,
                b.booking_date,
                s.id AS slot_id,
                s.slot_date,
                s.start_time,
                s.end_time,
                s.meeting_link,
                e.name AS examination_name,
                e.exam_type,
                e.status AS examination_status,
                e.booking_end,
                u.name AS examiner_name,
                v.total_marks,
                v.remarks,
                e.results_published
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN users u ON u.id=s.examiner_id
            LEFT JOIN evaluations v ON v.booking_id=b.id
            WHERE b.student_id=?
            ORDER BY s.slot_date DESC, s.start_time DESC
            """,
            (session['user_id'],)
        ).fetchall()
 
        return jsonify(bookings=[dict(x) for x in rows])
    finally:
        c.close()
 
 
@student_bp.post('/bookings/<int:bid>/cancel')
@require_role('STUDENT')
def cancel_booking(bid):
    c = get_db()
 
    try:
        c.execute('BEGIN IMMEDIATE')
 
        booking = c.execute(
            """
            SELECT
                b.*,
                s.id AS slot_id,
                s.examination_id,
                e.status AS exam_status,
                e.manual_override,
                e.booking_start,
                e.booking_end
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            WHERE b.id=? AND b.student_id=?
            """,
            (bid, session['user_id'])
        ).fetchone()
 
        if not booking or booking['status'] != 'BOOKED':
            c.rollback()
            return _bad('Active booking not found.', 404)
 
        # cancelling is only allowed while booking is still open
        if not _booking_is_open(booking):
            c.rollback()
            return _bad(
                'Booking cancellation is closed for this examination.', 403
            )
 
        c.execute("UPDATE bookings SET status='CANCELLED' WHERE id=?", (bid,))
 
        # frees the seat, and flips the slot back from FULL if needed
        _sync_slot_status(c, booking['slot_id'])
 
        c.commit()
        invalidate_examination_cache(booking['examination_id'])
 
        return jsonify(message='Booking cancelled successfully.')
 
    except Exception:
        c.rollback()
        return _bad('Could not cancel booking.')
 
    finally:
        c.close()
 
 
# ---------- results ----------
 
@student_bp.get('/results')
@require_role('STUDENT')
def results():
    c = get_db()
 
    try:
        # only results the admin has published
        rows = c.execute(
            """
            SELECT
                v.id,
                e.name AS examination_name,
                co.course_code,
                co.course_name,
                v.total_marks,
                v.remarks,
                v.evaluation_date
            FROM evaluations v
            JOIN bookings b ON b.id=v.booking_id
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN courses co ON co.id=e.course_id
            WHERE v.student_id=?
              AND v.status='SUBMITTED'
              AND e.results_published=1
            ORDER BY v.evaluation_date DESC
            """,
            (session['user_id'],)
        ).fetchall()
 
        return jsonify(results=[dict(x) for x in rows])
    finally:
        c.close()
 
 
# ---------- CSV export (Celery job) ----------
 
@student_bp.post('/exports')
@require_role('STUDENT')
def request_export():
    task_id = str(uuid.uuid4())
    student_id = session['user_id']
 
    c = get_db()
 
    try:
        c.execute(
            "INSERT INTO export_jobs(task_id, student_id, status) VALUES (?, ?, 'QUEUED')",
            (task_id, student_id)
        )
        c.commit()
 
        try:
            generate_student_export.delay(task_id, student_id)
        except Exception:
            # broker unreachable, so record the failure on the job row
            c.execute(
                "UPDATE export_jobs SET status='FAILED', error=? WHERE task_id=?",
                ('Could not connect to the Celery task queue.', task_id)
            )
            c.commit()
 
            return _bad(
                'Could not queue CSV export. Please check that Redis '
                'and the Celery worker are running.',
                503
            )
 
        return jsonify(
            message='CSV export queued successfully.', task_id=task_id
        ), 202
 
    except Exception:
        c.rollback()
        return _bad('Could not create CSV export request.', 500)
 
    finally:
        c.close()
 
 
@student_bp.get('/exports/<task_id>')
@require_role('STUDENT')
def export_status(task_id):
    c = get_db()
 
    try:
        job = c.execute(
            """
            SELECT task_id, status, filename, error, completed_at
            FROM export_jobs
            WHERE task_id=? AND student_id=?
            """,
            (task_id, session['user_id'])
        ).fetchone()
 
        if not job:
            return _bad('Export job not found.', 404)
 
        result = dict(job)
 
        if result['status'] == 'COMPLETED':
            result['alert'] = 'Your examination history CSV is ready.'
            result['download_url'] = f"/api/student/exports/{task_id}/download"
 
        return jsonify(job=result)
    finally:
        c.close()
 
 
@student_bp.get('/exports/<task_id>/download')
@require_role('STUDENT')
def download_export(task_id):
    c = get_db()
 
    try:
        job = c.execute(
            """
            SELECT filename, status
            FROM export_jobs
            WHERE task_id=? AND student_id=?
            """,
            (task_id, session['user_id'])
        ).fetchone()
 
        if not job:
            return _bad('Export job not found.', 404)
 
        if job['status'] != 'COMPLETED' or not job['filename']:
            return _bad('Export is not ready yet.', 409)
 
        export_dir = Path(__file__).resolve().parent / 'exports'
 
        # .name strips any directory part from the stored filename
        filename = Path(job['filename']).name
        file_path = export_dir / filename
 
        if not file_path.is_file():
            return _bad('Generated CSV file could not be found.', 404)
 
        return send_file(
            file_path,
            mimetype='text/csv',
            as_attachment=True,
            download_name=filename
        )
    finally:
        c.close()
 