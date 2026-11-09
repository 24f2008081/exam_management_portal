from datetime import datetime
 
from flask import Blueprint, request, jsonify, session
 
from database import get_db
from common import require_role
from cache import (
    get_or_set_cache,
    invalidate_examination_cache,
    invalidate_booking_cache,
    EXAMINATION_TTL,
    SCHEDULE_TTL,
    RUBRIC_TTL,
)
 
examiner_bp = Blueprint('examiner', __name__, url_prefix='/api/examiner')
 
 
# ---------- helpers ----------
 
def _bad(message, code=400):
    return jsonify(error=message), code
 
 
def _is_slot_creation_allowed(exam):
    # The admin controls this: once the status is SLOT_CREATION, examiners can
    # create/edit slots regardless of the configured slot-creation dates.
    return exam['status'] == 'SLOT_CREATION'
 
 
def _active_booking_count(c, slot_id):
    return c.execute(
        "SELECT COUNT(*) FROM bookings WHERE slot_id=? AND status='BOOKED'",
        (slot_id,)
    ).fetchone()[0]
 
 
# ---------- dashboard ----------
 
@examiner_bp.get('/dashboard')
@require_role('EXAMINER')
def dashboard():
    c = get_db()
 
    try:
        uid = session['user_id']
 
        def count(sql):
            return c.execute(sql, (uid,)).fetchone()[0]
 
        assigned_rows = c.execute(
            """
            SELECT e.id, e.name, e.status, co.course_code
            FROM examinations e
            JOIN courses co ON co.id=e.course_id
            JOIN examination_examiners ee ON ee.examination_id=e.id
            WHERE ee.examiner_id=?
            ORDER BY e.id DESC
            """,
            (uid,)
        ).fetchall()
 
        return jsonify(
            assigned=[dict(x) for x in assigned_rows],
 
            assigned_examinations=count(
                "SELECT COUNT(*) FROM examination_examiners WHERE examiner_id=?"
            ),
 
            slots=count(
                "SELECT COUNT(*) FROM slots WHERE examiner_id=?"
            ),
 
            booked_students=count(
                """
                SELECT COUNT(*)
                FROM bookings b
                JOIN slots s ON s.id=b.slot_id
                WHERE s.examiner_id=? AND b.status='BOOKED'
                """
            ),
 
            # booked, but no submitted evaluation yet
            pending_evaluations=count(
                """
                SELECT COUNT(*)
                FROM bookings b
                JOIN slots s ON s.id=b.slot_id
                LEFT JOIN evaluations v
                    ON v.booking_id=b.id AND v.status='SUBMITTED'
                WHERE s.examiner_id=?
                  AND b.status='BOOKED'
                  AND v.id IS NULL
                """
            )
        )
    finally:
        c.close()
 
 
# ---------- examinations (cached) ----------
 
@examiner_bp.get('/examinations')
@require_role('EXAMINER')
def my_exams():
    uid = session['user_id']
 
    def load_examinations():
        c = get_db()
        try:
            rows = c.execute(
                """
                SELECT e.*, co.course_code, co.course_name
                FROM examinations e
                JOIN courses co ON co.id=e.course_id
                JOIN examination_examiners ee ON ee.examination_id=e.id
                WHERE ee.examiner_id=?
                ORDER BY e.id DESC
                """,
                (uid,)
            ).fetchall()
            return [dict(x) for x in rows]
        finally:
            c.close()
 
    examinations = get_or_set_cache(
        f'emp:examinations:examiner:{uid}',
        load_examinations,
        EXAMINATION_TTL
    )
    return jsonify(examinations=examinations)
 
 
# ---------- create slot ----------
 
@examiner_bp.post('/slots')
@require_role('EXAMINER')
def create_slot():
    d = request.get_json(silent=True) or {}
 
    try:
        eid = int(d.get('examination_id'))
        capacity = int(d.get('capacity', 0))
        slot_date = datetime.strptime(d.get('slot_date', ''), '%Y-%m-%d').date()
        start = datetime.strptime(d.get('start_time', ''), '%H:%M').time()
        end = datetime.strptime(d.get('end_time', ''), '%H:%M').time()
    except (ValueError, TypeError):
        return _bad('Use valid examination, date, time and capacity values.')
 
    if capacity < 1:
        return _bad('Capacity must be positive.')
 
    if end <= start:
        return _bad('End time must be later than start time.')
 
    c = get_db()
 
    try:
        e = c.execute(
            'SELECT * FROM examinations WHERE id=?', (eid,)
        ).fetchone()
 
        if not e:
            return _bad('Examination not found.', 404)
 
        uid = session['user_id']
 
        assigned = c.execute(
            """
            SELECT 1 FROM examination_examiners
            WHERE examination_id=? AND examiner_id=?
            """,
            (eid, uid)
        ).fetchone()
 
        if not assigned:
            return _bad('You are not assigned to this examination.', 403)
 
        if not _is_slot_creation_allowed(e):
            return _bad(
                'Slot creation is not currently allowed. '
                'Check the Admin-selected status and slot-creation timeline.',
                403
            )
 
        if datetime.combine(slot_date, start) <= datetime.now():
            return _bad('A slot cannot start in the past.')
 
        # two slots overlap if each one starts before the other ends
        overlap = c.execute(
            """
            SELECT 1 FROM slots
            WHERE examiner_id=?
              AND slot_date=?
              AND status!='CANCELLED'
              AND start_time<?
              AND end_time>?
            """,
            (
                uid,
                slot_date.isoformat(),
                end.strftime('%H:%M'),
                start.strftime('%H:%M')
            )
        ).fetchone()
 
        if overlap:
            return _bad('This slot overlaps another slot assigned to you.', 409)
 
        cur = c.execute(
            """
            INSERT INTO slots(
                examination_id, examiner_id, slot_date,
                start_time, end_time, capacity, meeting_link
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                uid,
                slot_date.isoformat(),
                start.strftime('%H:%M'),
                end.strftime('%H:%M'),
                capacity,
                d.get('meeting_link', '')
            )
        )
        c.commit()
        invalidate_examination_cache(eid)
 
        return jsonify(
            message='Slot created successfully.', slot_id=cur.lastrowid
        ), 201
    finally:
        c.close()
 
 
# ---------- my slots (cached) ----------
 
@examiner_bp.get('/slots')
@require_role('EXAMINER')
def my_slots():
    uid = session['user_id']
 
    def load_slots():
        c = get_db()
        try:
            rows = c.execute(
                """
                SELECT
                    s.*,
                    e.name AS examination_name,
                    (
                        SELECT COUNT(*) FROM bookings b
                        WHERE b.slot_id=s.id AND b.status='BOOKED'
                    ) AS booked_count,
                    (
                        s.capacity - (
                            SELECT COUNT(*) FROM bookings b
                            WHERE b.slot_id=s.id AND b.status='BOOKED'
                        )
                    ) AS available_seats
                FROM slots s
                JOIN examinations e ON e.id=s.examination_id
                WHERE s.examiner_id=?
                ORDER BY s.slot_date, s.start_time
                """,
                (uid,)
            ).fetchall()
            return [dict(x) for x in rows]
        finally:
            c.close()
 
    slots = get_or_set_cache(f'emp:schedules:examiner:{uid}', load_slots, SCHEDULE_TTL)
    return jsonify(slots=slots)
 
 
# ---------- update / cancel slot ----------
 
@examiner_bp.route('/slots/<int:sid>', methods=['PUT', 'DELETE'])
@require_role('EXAMINER')
def manage_slot(sid):
    c = get_db()
 
    try:
        s = c.execute(
            'SELECT * FROM slots WHERE id=? AND examiner_id=?',
            (sid, session['user_id'])
        ).fetchone()
 
        if not s:
            return _bad('Slot not found.', 404)
 
        e = c.execute(
            'SELECT * FROM examinations WHERE id=?', (s['examination_id'],)
        ).fetchone()
 
        if not e or not _is_slot_creation_allowed(e):
            return _bad('Slot modification is not currently allowed.', 403)
 
        if request.method == 'DELETE':
            if _active_booking_count(c, sid):
                return _bad('A slot with active bookings cannot be cancelled.', 409)
 
            # soft delete, the row stays for history
            c.execute("UPDATE slots SET status='CANCELLED' WHERE id=?", (sid,))
 
        else:
            d = request.get_json(silent=True) or {}
 
            # anything not sent keeps its current value
            capacity = int(d.get('capacity', s['capacity']))
            slot_date = datetime.strptime(
                d.get('slot_date', s['slot_date']), '%Y-%m-%d'
            ).date()
            start = datetime.strptime(
                d.get('start_time', s['start_time']), '%H:%M'
            ).time()
            end = datetime.strptime(
                d.get('end_time', s['end_time']), '%H:%M'
            ).time()
 
            if capacity < 1 or end <= start:
                return _bad('Invalid capacity or time range.')
 
            if datetime.combine(slot_date, start) <= datetime.now():
                return _bad('A slot cannot start in the past.')
 
            if capacity < _active_booking_count(c, sid):
                return _bad(
                    'Capacity cannot be lower than the number of active bookings.',
                    409
                )
 
            overlap = c.execute(
                """
                SELECT 1 FROM slots
                WHERE examiner_id=?
                  AND slot_date=?
                  AND id!=?
                  AND status!='CANCELLED'
                  AND start_time<?
                  AND end_time>?
                """,
                (
                    session['user_id'],
                    slot_date.isoformat(),
                    sid,
                    end.strftime('%H:%M'),
                    start.strftime('%H:%M')
                )
            ).fetchone()
 
            if overlap:
                return _bad('Updated slot overlaps another slot.', 409)
 
            c.execute(
                """
                UPDATE slots
                SET slot_date=?, start_time=?, end_time=?,
                    capacity=?, meeting_link=?
                WHERE id=?
                """,
                (
                    slot_date.isoformat(),
                    start.strftime('%H:%M'),
                    end.strftime('%H:%M'),
                    capacity,
                    d.get('meeting_link', s['meeting_link']),
                    sid
                )
            )
 
        c.commit()
        invalidate_examination_cache(s['examination_id'])
 
        return jsonify(
            message=(
                'Slot cancelled successfully.'
                if request.method == 'DELETE'
                else 'Slot updated successfully.'
            )
        )
 
    except (ValueError, TypeError):
        c.rollback()
        return _bad('Invalid slot values.')
 
    finally:
        c.close()
 
 
# ---------- bookings ----------
 
@examiner_bp.get('/bookings')
@require_role('EXAMINER')
def bookings():
    c = get_db()
 
    try:
        rows = c.execute(
            """
            SELECT
                b.id AS booking_id,
                b.status AS booking_status,
                u.name AS student_name,
                u.email AS student_email,
                u.id AS student_id,
                s.slot_date,
                s.start_time,
                s.end_time,
                e.name AS examination_name,
                e.id AS examination_id,
                v.total_marks,
                v.status AS evaluation_status
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            JOIN users u ON u.id=b.student_id
            LEFT JOIN evaluations v ON v.booking_id=b.id
            WHERE s.examiner_id=?
              AND b.status IN ('BOOKED', 'COMPLETED')
            ORDER BY s.slot_date, s.start_time
            """,
            (session['user_id'],)
        ).fetchall()
 
        return jsonify(bookings=[dict(x) for x in rows])
    finally:
        c.close()
 
 
# ---------- rubrics for a booking (cached) ----------
 
@examiner_bp.get('/bookings/<int:bid>/rubrics')
@require_role('EXAMINER')
def booking_rubrics(bid):
    c = get_db()
 
    try:
        b = c.execute(
            """
            SELECT b.*, s.examination_id, s.examiner_id
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            WHERE b.id=?
            """,
            (bid,)
        ).fetchone()
 
        if (
            not b
            or b['examiner_id'] != session['user_id']
            or b['status'] != 'BOOKED'
        ):
            return _bad('Active booking not found.', 404)
 
        eid = b['examination_id']
    finally:
        c.close()
 
    def load_rubrics():
        db = get_db()
        try:
            rows = db.execute(
                'SELECT * FROM rubrics WHERE examination_id=? ORDER BY id',
                (eid,)
            ).fetchall()
            return [dict(x) for x in rows]
        finally:
            db.close()
 
    rubrics = get_or_set_cache(f'emp:rubrics:{eid}', load_rubrics, RUBRIC_TTL)
    return jsonify(rubrics=rubrics)
 
 
# ---------- submit evaluation ----------
 
@examiner_bp.post('/evaluations')
@require_role('EXAMINER')
def submit_evaluation():
    d = request.get_json(silent=True) or {}
 
    bid = d.get('booking_id')
    scores = d.get('scores', [])
 
    if not isinstance(scores, list):
        return _bad('Scores must be a list.')
 
    c = get_db()
 
    try:
        b = c.execute(
            """
            SELECT
                b.*,
                s.examination_id,
                s.examiner_id,
                e.max_marks,
                e.status AS exam_status
            FROM bookings b
            JOIN slots s ON s.id=b.slot_id
            JOIN examinations e ON e.id=s.examination_id
            WHERE b.id=?
            """,
            (bid,)
        ).fetchone()
 
        if (
            not b
            or b['examiner_id'] != session['user_id']
            or b['status'] != 'BOOKED'
        ):
            return _bad('Valid active booking not found.', 404)
 
        rubrics = {
            x['id']: x
            for x in c.execute(
                'SELECT * FROM rubrics WHERE examination_id=?',
                (b['examination_id'],)
            )
        }
 
        if not rubrics or len(scores) != len(rubrics):
            return _bad('Submit a score for every rubric criterion.')
 
        total = 0
        clean = []
        seen = set()
 
        for item in scores:
            rid = int(item['rubric_id'])
            marks = float(item['marks_obtained'])
 
            if rid in seen:
                return _bad('A rubric criterion cannot be submitted twice.')
 
            if (
                rid not in rubrics
                or marks < 0
                or marks > float(rubrics[rid]['max_marks'])
            ):
                return _bad('A rubric score is invalid.')
 
            seen.add(rid)
            clean.append((rid, marks))
            total += marks
 
        # small tolerance for float rounding
        if total > float(b['max_marks']) + 0.001:
            return _bad('Invalid total marks.')
 
        row = c.execute(
            'SELECT id FROM evaluations WHERE booking_id=?', (bid,)
        ).fetchone()
 
        if row:
            # re-submission: update the evaluation and replace its scores
            ev = row['id']
 
            c.execute(
                """
                UPDATE evaluations
                SET total_marks=?,
                    remarks=?,
                    evaluation_date=CURRENT_TIMESTAMP,
                    status='SUBMITTED'
                WHERE id=?
                """,
                (total, d.get('remarks', ''), ev)
            )
            c.execute('DELETE FROM evaluation_scores WHERE evaluation_id=?', (ev,))
        else:
            cur = c.execute(
                """
                INSERT INTO evaluations(
                    booking_id, student_id, examiner_id,
                    total_marks, remarks, evaluation_date, status
                )
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 'SUBMITTED')
                """,
                (
                    bid,
                    b['student_id'],
                    session['user_id'],
                    total,
                    d.get('remarks', '')
                )
            )
            ev = cur.lastrowid
 
        for rid, marks in clean:
            c.execute(
                """
                INSERT INTO evaluation_scores(
                    evaluation_id, rubric_id, marks_obtained
                )
                VALUES (?, ?, ?)
                """,
                (ev, rid, marks)
            )
 
        c.execute("UPDATE bookings SET status='COMPLETED' WHERE id=?", (bid,))
        c.commit()
 
        invalidate_examination_cache(b['examination_id'])
        invalidate_booking_cache(b['examination_id'])
 
        return jsonify(
            message='Evaluation submitted successfully.',
            total_marks=total
        )
 
    except (ValueError, KeyError, TypeError):
        c.rollback()
        return _bad('Invalid evaluation data.')
 
    finally:
        c.close()
 
 
# ---------- exam status ----------
 
# Kept so the old frontend call gets a clear answer instead of a 404.
@examiner_bp.patch('/examinations/<int:eid>/status')
@require_role('EXAMINER')
def complete_exam(eid):
    return _bad(
        'Only Admin can change the examination status or mark it completed.',
        403
    )
 