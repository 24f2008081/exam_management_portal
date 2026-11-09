from datetime import datetime
 
from flask import Blueprint, request, jsonify
 
from database import get_db, hash_password
from common import require_role
from cache import (
    get_or_set_cache,
    invalidate_examination_cache,
    EXAMINATION_TTL,
    SCHEDULE_TTL,
    RUBRIC_TTL,
)
 
admin_bp = Blueprint('admin', __name__, url_prefix='/api/admin')
 
STATUSES = ['DRAFT', 'SLOT_CREATION', 'BOOKING_OPEN', 'CLOSED', 'COMPLETED']
 
EXAM_TYPES = {'Viva', 'Practical', 'Project Demo', 'Assessment'}
 
# Not enforced by set_exam_status (admin can jump to any status manually),
# kept for reference / other modules.
ALLOWED_TRANSITIONS = {
    'DRAFT': {'SLOT_CREATION'},
    'SLOT_CREATION': {'BOOKING_OPEN'},
    'BOOKING_OPEN': {'CLOSED'},
    'CLOSED': {'COMPLETED'},
}
 
# Rubrics / examiners can only be touched in these stages
EDITABLE_STAGES = ('DRAFT', 'SLOT_CREATION')
 
 
# ---------- helpers ----------
 
def _json():
    return request.get_json(silent=True) or {}
 
 
def _bad(message, code=400):
    return jsonify(error=message), code
 
 
def _exam_exists(c, eid):
    return c.execute(
        'SELECT * FROM examinations WHERE id=?', (eid,)
    ).fetchone()
 
 
def _table_columns(c, table):
    rows = c.execute(f'PRAGMA table_info({table})').fetchall()
    return {row['name'] for row in rows}
 
 
def _invalidate(eid=None):
    invalidate_examination_cache(eid)
 
 
def _cached_data(key, loader, ttl):
    return get_or_set_cache(key, loader, ttl)
 
 
def _validate_exam_dates(d):
    fields = [
        'slot_creation_start',
        'slot_creation_end',
        'booking_start',
        'booking_end',
    ]
 
    # frontend sends "2026-11-07T10:00", fromisoformat wants a space
    vals = {
        k: (str(d.get(k)).replace('T', ' ') if d.get(k) else None)
        for k in fields
    }
 
    for k, v in vals.items():
        if v:
            try:
                datetime.fromisoformat(v)
            except ValueError:
                raise ValueError(f'Invalid date/time for {k}.')
 
    sc_start, sc_end = vals['slot_creation_start'], vals['slot_creation_end']
    bk_start, bk_end = vals['booking_start'], vals['booking_end']
 
    if sc_start and sc_end and sc_start >= sc_end:
        raise ValueError('Slot creation end must be after its start.')
 
    if bk_start and bk_end and bk_start >= bk_end:
        raise ValueError('Booking end must be after its start.')
 
    if sc_end and bk_start and sc_end > bk_start:
        raise ValueError('Slot creation must end before student booking starts.')
 
    return vals
 
 
def _exam_data(d, include_dates=True):
    data = {
        'name': str(d.get('name', '')).strip(),
        'exam_type': d.get('exam_type'),
        'duration_minutes': d.get('duration_minutes'),
        'max_marks': d.get('max_marks'),
        'instructions': d.get('instructions', ''),
    }
 
    if include_dates:
        data.update(_validate_exam_dates(d))
 
    return data
 
 
def _insert(c, table, data):
    # drop anything that isn't an actual column
    columns = _table_columns(c, table)
    data = {k: v for k, v in data.items() if k in columns}
 
    if not data:
        raise ValueError(f'No valid fields supplied for {table}.')
 
    names = ', '.join(data.keys())
    placeholders = ', '.join(['?'] * len(data))
 
    cur = c.execute(
        f'INSERT INTO {table} ({names}) VALUES ({placeholders})',
        tuple(data.values())
    )
    return cur.lastrowid
 
 
# ---------- dashboard ----------
 
@admin_bp.get('/dashboard')
@require_role('ADMIN')
def dashboard():
    c = get_db()
    try:
        counts = {
            r['role'].lower() + 's': r['n']
            for r in c.execute('SELECT role, COUNT(*) n FROM users GROUP BY role')
        }
 
        def count(sql):
            return c.execute(sql).fetchone()[0]
 
        return jsonify(
            courses=count('SELECT COUNT(*) FROM courses'),
            examinations=count('SELECT COUNT(*) FROM examinations'),
            students=counts.get('students', 0),
            examiners=counts.get('examiners', 0),
            slots=count('SELECT COUNT(*) FROM slots'),
            bookings=count('SELECT COUNT(*) FROM bookings'),
            active_bookings=count(
                "SELECT COUNT(*) FROM bookings WHERE status='BOOKED'"
            )
        )
    finally:
        c.close()
 
 
# ---------- users ----------
 
@admin_bp.get('/users')
@require_role('ADMIN')
def users():
    q = '%' + request.args.get('q', '').strip() + '%'
    role = request.args.get('role', '').upper()
    status = request.args.get('status', '').upper()
 
    c = get_db()
    try:
        sql = '''
            SELECT id,name,email,role,department,contact,status,created_at
            FROM users
            WHERE (name LIKE ? OR email LIKE ? OR department LIKE ?)
        '''
        args = [q, q, q]
 
        if role in ('ADMIN', 'EXAMINER', 'STUDENT'):
            sql += ' AND role=?'
            args.append(role)
 
        if status in ('ACTIVE', 'INACTIVE'):
            sql += ' AND status=?'
            args.append(status)
 
        rows = c.execute(sql + ' ORDER BY role,name', args).fetchall()
        return jsonify(users=[dict(x) for x in rows])
    finally:
        c.close()
 
 
@admin_bp.post('/users')
@require_role('ADMIN')
def create_user():
    d = _json()
 
    name = str(d.get('name', '')).strip()
    email = str(d.get('email', '')).strip().lower()
    password = d.get('password', '')
 
    if (
        d.get('role') != 'EXAMINER'
        or not name
        or '@' not in email
        or not isinstance(password, str)
        or len(password) < 8
    ):
        return _bad(
            'Provide a valid name, email and password (at least 8 characters). '
            'Only examiner accounts can be created here.'
        )
 
    salt, digest = hash_password(password)
    c = get_db()
 
    try:
        cur = c.execute(
            '''
            INSERT INTO users(
                name,email,password_hash,password_salt,
                role,department,contact
            )
            VALUES(?,?,?,?,?,?,?)
            ''',
            (
                name, email, digest, salt, 'EXAMINER',
                d.get('department', ''), d.get('contact', '')
            )
        )
        c.commit()
        return jsonify(message='Examiner created.', id=cur.lastrowid), 201
    except Exception:
        c.rollback()
        return _bad('Email already exists or examiner data is invalid.', 409)
    finally:
        c.close()
 
 
@admin_bp.patch('/users/<int:uid>/status')
@require_role('ADMIN')
def update_user_status(uid):
    status = str(_json().get('status', '')).upper()
 
    if status not in ('ACTIVE', 'INACTIVE'):
        return _bad('Status must be ACTIVE or INACTIVE.')
 
    c = get_db()
    try:
        # admins can't be deactivated from here
        cur = c.execute(
            'UPDATE users SET status=? WHERE id=? AND role!=?',
            (status, uid, 'ADMIN')
        )
 
        if cur.rowcount == 0:
            return _bad('User not found or cannot be modified.', 404)
 
        c.commit()
        _invalidate()
        return jsonify(message='User status updated.')
    finally:
        c.close()
 
 
# ---------- courses ----------
 
@admin_bp.get('/courses')
@require_role('ADMIN')
def get_courses():
    c = get_db()
    try:
        rows = c.execute('SELECT * FROM courses ORDER BY course_code').fetchall()
        return jsonify(courses=[dict(x) for x in rows])
    finally:
        c.close()
 
 
@admin_bp.post('/courses')
@require_role('ADMIN')
def create_course():
    d = _json()
    code = str(d.get('course_code', '')).strip().upper()
    name = str(d.get('course_name', '')).strip()
 
    if not code or not name:
        return _bad('Course code and course name are required.')
 
    c = get_db()
    try:
        cur = c.execute(
            '''
            INSERT INTO courses(course_code,course_name,description,status)
            VALUES(?,?,?,?)
            ''',
            (code, name, d.get('description', ''), 'ACTIVE')
        )
        c.commit()
        _invalidate()
        return jsonify(message='Course created.', id=cur.lastrowid), 201
    except Exception:
        c.rollback()
        return _bad('Course code already exists or data is invalid.', 409)
    finally:
        c.close()
 
 
@admin_bp.put('/courses/<int:cid>')
@require_role('ADMIN')
def update_course(cid):
    d = _json()
    c = get_db()
 
    try:
        course = c.execute(
            'SELECT * FROM courses WHERE id=?', (cid,)
        ).fetchone()
 
        if not course:
            return _bad('Course not found.', 404)
 
        fields = {
            k: d[k]
            for k in ('course_code', 'course_name', 'description', 'status')
            if k in d and d[k] is not None
        }
 
        if not fields:
            return _bad('No fields supplied.')
 
        allowed = _table_columns(c, 'courses')
        fields = {k: v for k, v in fields.items() if k in allowed}
 
        if not fields:
            return _bad('No valid course fields supplied.')
 
        assignments = ', '.join(f'{k}=?' for k in fields)
        c.execute(
            f'UPDATE courses SET {assignments} WHERE id=?',
            (*fields.values(), cid)
        )
        c.commit()
        _invalidate()
        return jsonify(message='Course updated.')
    except Exception:
        c.rollback()
        return _bad('Could not update course.', 400)
    finally:
        c.close()
 
 
@admin_bp.delete('/courses/<int:cid>')
@require_role('ADMIN')
def delete_course(cid):
    c = get_db()
    try:
        exists = c.execute(
            'SELECT id FROM courses WHERE id=?', (cid,)
        ).fetchone()
 
        if not exists:
            return _bad('Course not found.', 404)
 
        used = c.execute(
            'SELECT COUNT(*) FROM examinations WHERE course_id=?', (cid,)
        ).fetchone()[0]
 
        if used:
            return _bad('Cannot delete a course that has examinations.')
 
        c.execute('DELETE FROM courses WHERE id=?', (cid,))
        c.commit()
        _invalidate()
        return jsonify(message='Course deleted.')
    finally:
        c.close()
 
 
# ---------- examinations ----------
 
@admin_bp.get('/examinations')
@require_role('ADMIN')
def get_examinations():
 
    def load_examinations():
        c = get_db()
        try:
            rows = c.execute(
                '''
                SELECT e.*, c.course_code, c.course_name
                FROM examinations e
                JOIN courses c ON c.id = e.course_id
                ORDER BY e.created_at DESC
                '''
            ).fetchall()
 
            examinations = []
 
            for row in rows:
                exam = dict(row)
 
                assigned = c.execute(
                    '''
                    SELECT u.id, u.name, u.email, u.department
                    FROM examination_examiners ee
                    JOIN users u ON u.id = ee.examiner_id
                    WHERE ee.examination_id = ?
                    ORDER BY u.name
                    ''',
                    (exam['id'],)
                ).fetchall()
 
                exam['examiners'] = [dict(x) for x in assigned]
                exam['examiner_ids'] = [x['id'] for x in assigned]
                examinations.append(exam)
 
            return examinations
        finally:
            c.close()
 
    examinations = _cached_data(
        'emp:examinations:admin:list',
        load_examinations,
        EXAMINATION_TTL
    )
    return jsonify(examinations=examinations)
 
 
@admin_bp.post('/examinations')
@require_role('ADMIN')
def create_examination():
    d = _json()
 
    try:
        course_id = int(d.get('course_id'))
        data = _exam_data(d)
    except (ValueError, TypeError) as e:
        return _bad(str(e))
 
    if not data['name']:
        return _bad('Examination name is required.')
 
    if data['exam_type'] not in EXAM_TYPES:
        return _bad('Invalid examination type.')
 
    try:
        duration = int(data['duration_minutes'])
        marks = float(data['max_marks'])
        if duration <= 0 or marks <= 0:
            return _bad('Duration and maximum marks must be positive.')
    except (ValueError, TypeError):
        return _bad('Valid duration and maximum marks are required.')
 
    c = get_db()
    try:
        course = c.execute(
            'SELECT id FROM courses WHERE id=?', (course_id,)
        ).fetchone()
 
        if not course:
            return _bad('Selected course does not exist.')
 
        data.update({
            'course_id': course_id,
            'duration_minutes': duration,
            'max_marks': marks,
            'status': 'DRAFT',
        })
 
        eid = _insert(c, 'examinations', data)
        c.commit()
        _invalidate(eid)
 
        return jsonify(message='Examination created.', id=eid), 201
    except Exception as e:
        c.rollback()
        return _bad(f'Could not create examination: {e}')
    finally:
        c.close()
 
 
@admin_bp.put('/examinations/<int:eid>')
@require_role('ADMIN')
def update_examination(eid):
    d = _json()
    c = get_db()
 
    try:
        exam = _exam_exists(c, eid)
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] != 'DRAFT':
            return _bad('Only examinations in DRAFT status can be edited.')
 
        data = {
            key: d[key]
            for key in (
                'name', 'exam_type', 'duration_minutes',
                'max_marks', 'instructions', 'course_id'
            )
            if key in d
        }
 
        date_fields = (
            'slot_creation_start', 'slot_creation_end',
            'booking_start', 'booking_end'
        )
 
        # if any date changed, validate all four together
        # (falling back to the stored values for the ones not sent)
        if any(k in d for k in date_fields):
            try:
                data.update(_validate_exam_dates({
                    key: d.get(key, exam[key]) for key in date_fields
                }))
            except ValueError as e:
                return _bad(str(e))
 
        if 'exam_type' in data and data['exam_type'] not in EXAM_TYPES:
            return _bad('Invalid examination type.')
 
        if 'course_id' in data:
            try:
                data['course_id'] = int(data['course_id'])
            except (ValueError, TypeError):
                return _bad('Invalid course ID.')
 
            course = c.execute(
                'SELECT id FROM courses WHERE id=?', (data['course_id'],)
            ).fetchone()
 
            if not course:
                return _bad('Selected course does not exist.')
 
        if 'duration_minutes' in data:
            try:
                data['duration_minutes'] = int(data['duration_minutes'])
                if data['duration_minutes'] <= 0:
                    return _bad('Duration must be positive.')
            except (ValueError, TypeError):
                return _bad('Invalid examination duration.')
 
        if 'max_marks' in data:
            try:
                data['max_marks'] = float(data['max_marks'])
                if data['max_marks'] <= 0:
                    return _bad('Maximum marks must be positive.')
            except (ValueError, TypeError):
                return _bad('Invalid maximum marks.')
 
        if not data:
            return _bad('No changes supplied.')
 
        columns = _table_columns(c, 'examinations')
        data = {k: v for k, v in data.items() if k in columns}
 
        assignments = ', '.join(f'{k}=?' for k in data)
        c.execute(
            f'UPDATE examinations SET {assignments} WHERE id=?',
            (*data.values(), eid)
        )
        c.commit()
        _invalidate(eid)
 
        return jsonify(message='Examination updated.')
    except Exception as e:
        c.rollback()
        return _bad(f'Could not update examination: {e}')
    finally:
        c.close()
 
 
@admin_bp.delete('/examinations/<int:eid>')
@require_role('ADMIN')
def delete_examination(eid):
    c = get_db()
    try:
        exam = _exam_exists(c, eid)
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] != 'DRAFT':
            return _bad('Only DRAFT examinations can be deleted.')
 
        has_slots = c.execute(
            'SELECT COUNT(*) FROM slots WHERE examination_id=?', (eid,)
        ).fetchone()[0]
 
        if has_slots:
            return _bad('Cannot delete an examination that already has slots.')
 
        c.execute('DELETE FROM examination_examiners WHERE examination_id=?', (eid,))
        c.execute('DELETE FROM rubrics WHERE examination_id=?', (eid,))
        c.execute('DELETE FROM examinations WHERE id=?', (eid,))
        c.commit()
        _invalidate(eid)
 
        return jsonify(message='Examination deleted.')
    finally:
        c.close()
 
 
# ---------- manual status buttons ----------
 
@admin_bp.patch('/examinations/<int:eid>/status')
@require_role('ADMIN')
def set_exam_status(eid):
    new_status = str(_json().get('status', '')).upper().strip()
 
    if new_status not in STATUSES:
        return _bad('Invalid examination status.')
 
    c = get_db()
    try:
        exam = c.execute(
            'SELECT id FROM examinations WHERE id=?', (eid,)
        ).fetchone()
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        # manual_override stops the automatic time-based status update from
        # closing booking again - only relevant when forcing BOOKING_OPEN
        override = new_status == 'BOOKING_OPEN'
 
        c.execute(
            'UPDATE examinations SET status=?, manual_override=? WHERE id=?',
            (new_status, 1 if override else 0, eid)
        )
        c.commit()
        _invalidate(eid)
 
        return jsonify(
            message='Examination status updated successfully.',
            examination_id=eid,
            status=new_status,
            manual_override=override
        ), 200
    except Exception as exc:
        c.rollback()
        return _bad(str(exc), 500)
    finally:
        c.close()
 
 
# ---------- examiner assignment ----------
 
@admin_bp.get('/examiners')
@require_role('ADMIN')
def get_examiners():
    c = get_db()
    try:
        rows = c.execute(
            '''
            SELECT id,name,email,department,status
            FROM users
            WHERE role='EXAMINER'
            ORDER BY name
            '''
        ).fetchall()
        return jsonify(examiners=[dict(x) for x in rows])
    finally:
        c.close()
 
 
@admin_bp.get('/examinations/<int:eid>/examiners')
@require_role('ADMIN')
def get_assigned_examiners(eid):
    c = get_db()
    try:
        if not _exam_exists(c, eid):
            return _bad('Examination not found.', 404)
 
        rows = c.execute(
            '''
            SELECT u.id,u.name,u.email,u.department
            FROM examination_examiners ee
            JOIN users u ON u.id=ee.examiner_id
            WHERE ee.examination_id=?
            ORDER BY u.name
            ''',
            (eid,)
        ).fetchall()
 
        return jsonify(examiners=[dict(x) for x in rows])
    finally:
        c.close()
 
 
# assign a single examiner
@admin_bp.post('/examinations/<int:eid>/examiners')
@require_role('ADMIN')
def assign_examiner(eid):
    d = _json()
 
    try:
        examiner_id = int(d.get('examiner_id'))
    except (ValueError, TypeError):
        return _bad('Valid examiner ID is required.')
 
    c = get_db()
    try:
        exam = _exam_exists(c, eid)
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] not in EDITABLE_STAGES:
            return _bad('Examiners cannot be assigned at this examination stage.')
 
        examiner = c.execute(
            '''
            SELECT id FROM users
            WHERE id=? AND role='EXAMINER' AND status='ACTIVE'
            ''',
            (examiner_id,)
        ).fetchone()
 
        if not examiner:
            return _bad('Active examiner not found.', 404)
 
        c.execute(
            'INSERT INTO examination_examiners(examination_id,examiner_id) VALUES(?,?)',
            (eid, examiner_id)
        )
        c.commit()
        _invalidate(eid)
 
        return jsonify(message='Examiner assigned.'), 201
    except Exception:
        c.rollback()
        return _bad('Examiner is already assigned or assignment failed.', 409)
    finally:
        c.close()
 
 
# replace the whole examiner list for an exam
# frontend may send it as examiner_ids, ids or examiners
@admin_bp.put('/examinations/<int:eid>/examiners')
@require_role('ADMIN')
def replace_examiner_assignments(eid):
    d = _json()
 
    supplied_ids = d.get('examiner_ids', d.get('ids', d.get('examiners')))
 
    if not isinstance(supplied_ids, list):
        return _bad('Examiner IDs must be provided as a list.')
 
    try:
        # dict.fromkeys removes duplicates but keeps the order
        examiner_ids = list(dict.fromkeys(int(x) for x in supplied_ids))
    except (ValueError, TypeError):
        return _bad('All examiner IDs must be valid numbers.')
 
    c = get_db()
    try:
        exam = _exam_exists(c, eid)
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] not in EDITABLE_STAGES:
            return _bad('Examiner assignments cannot be changed at this stage.')
 
        if examiner_ids:
            placeholders = ','.join('?' for _ in examiner_ids)
            valid = c.execute(
                f'''
                SELECT id FROM users
                WHERE role='EXAMINER'
                  AND status='ACTIVE'
                  AND id IN ({placeholders})
                ''',
                examiner_ids
            ).fetchall()
 
            if {row['id'] for row in valid} != set(examiner_ids):
                return _bad('One or more examiner IDs are invalid or inactive.')
 
        c.execute(
            'DELETE FROM examination_examiners WHERE examination_id=?', (eid,)
        )
 
        for examiner_id in examiner_ids:
            c.execute(
                'INSERT INTO examination_examiners(examination_id,examiner_id) VALUES(?,?)',
                (eid, examiner_id)
            )
 
        c.commit()
        _invalidate(eid)
 
        return jsonify(
            message='Examiner assignments updated.',
            examiner_ids=examiner_ids
        )
    except Exception as e:
        c.rollback()
        return _bad(f'Could not update examiner assignments: {e}')
    finally:
        c.close()
 
 
@admin_bp.delete('/examinations/<int:eid>/examiners/<int:examiner_id>')
@require_role('ADMIN')
def remove_examiner(eid, examiner_id):
    c = get_db()
    try:
        exam = _exam_exists(c, eid)
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] not in EDITABLE_STAGES:
            return _bad('Examiner assignment cannot be changed at this stage.')
 
        c.execute(
            '''
            DELETE FROM examination_examiners
            WHERE examination_id=? AND examiner_id=?
            ''',
            (eid, examiner_id)
        )
        c.commit()
        _invalidate(eid)
 
        return jsonify(message='Examiner assignment removed.')
    finally:
        c.close()
 
 
# ---------- rubrics ----------
 
@admin_bp.get('/examinations/<int:eid>/rubrics')
@require_role('ADMIN')
def get_rubrics(eid):
    c = get_db()
    try:
        if not _exam_exists(c, eid):
            return _bad('Examination not found.', 404)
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
 
    rubrics = _cached_data(f'emp:rubrics:{eid}', load_rubrics, RUBRIC_TTL)
    return jsonify(rubrics=rubrics)
 
 
@admin_bp.post('/examinations/<int:eid>/rubrics')
@require_role('ADMIN')
def create_rubric(eid):
    d = _json()
    c = get_db()
 
    try:
        exam = _exam_exists(c, eid)
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] not in EDITABLE_STAGES:
            return _bad('Rubrics cannot be changed after booking opens.')
 
        criterion_name = str(d.get('criterion_name', '')).strip()
        description = str(d.get('description', '')).strip()
 
        try:
            max_marks = float(d.get('max_marks'))
            weightage = float(d.get('weightage', 0))
        except (ValueError, TypeError):
            return _bad('Maximum marks and weightage must be valid numbers.')
 
        if not criterion_name:
            return _bad('Criterion name is required.')
 
        if max_marks <= 0:
            return _bad('Maximum marks must be positive.')
 
        if weightage < 0:
            return _bad('Weightage cannot be negative.')
 
        cur = c.execute(
            '''
            INSERT INTO rubrics (
                examination_id, criterion_name, max_marks, weightage, description
            )
            VALUES (?, ?, ?, ?, ?)
            ''',
            (eid, criterion_name, max_marks, weightage, description)
        )
        rubric_id = cur.lastrowid
 
        c.commit()
        _invalidate(eid)
 
        return jsonify(
            message='Rubric created successfully.', id=rubric_id
        ), 201
    except Exception as e:
        c.rollback()
        return _bad(f'Could not create rubric: {e}', 400)
    finally:
        c.close()
 
 
@admin_bp.delete('/rubrics/<int:rid>')
@require_role('ADMIN')
def delete_rubric(rid):
    c = get_db()
    try:
        rubric = c.execute(
            'SELECT * FROM rubrics WHERE id=?', (rid,)
        ).fetchone()
 
        if not rubric:
            return _bad('Rubric not found.', 404)
 
        exam = _exam_exists(c, rubric['examination_id'])
 
        if exam and exam['status'] not in EDITABLE_STAGES:
            return _bad('Rubrics cannot be deleted after booking opens.')
 
        c.execute('DELETE FROM rubrics WHERE id=?', (rid,))
        c.commit()
        _invalidate(rubric['examination_id'])
 
        return jsonify(message='Rubric deleted.')
    finally:
        c.close()
 
 
# ---------- slots ----------
 
@admin_bp.get('/slots')
@require_role('ADMIN')
def get_all_slots():
 
    def load_slots():
        c = get_db()
        try:
            rows = c.execute(
                '''
                SELECT
                    s.*,
                    e.name AS examination_name,
                    e.status AS examination_status,
                    u.name AS examiner_name,
                    (
                        SELECT COUNT(*) FROM bookings b
                        WHERE b.slot_id=s.id AND b.status='BOOKED'
                    ) AS booked_count
                FROM slots s
                JOIN examinations e ON e.id=s.examination_id
                JOIN users u ON u.id=s.examiner_id
                ORDER BY s.slot_date,s.start_time
                '''
            ).fetchall()
 
            result = []
            for row in rows:
                item = dict(row)
                item['available_seats'] = max(
                    0, int(item['capacity']) - int(item['booked_count'])
                )
                result.append(item)
 
            return result
        finally:
            c.close()
 
    slots = _cached_data('emp:schedules:admin:all', load_slots, SCHEDULE_TTL)
    return jsonify(slots=slots)
 
 

# ---------- bookings ----------
@admin_bp.get('/bookings')
@require_role('ADMIN')
def get_all_bookings():
    c = get_db()
    try:
        q = request.args.get('q', '').strip()

        sql = '''
            SELECT
                b.*,
                b.id AS booking_id,
                b.slot_id AS slot_id,
                s.examiner_id AS examiner_id,

                u.name AS student_name,
                u.email AS student_email,
                u.department AS student_department,

                s.slot_date,
                s.start_time,
                s.end_time,
                s.capacity,

                e.id AS examination_id,
                e.name AS examination_name,
                e.exam_type,
                e.max_marks,
                e.status AS examination_status,
                e.results_published,

                course.course_code,
                course.course_name,

                slot_examiner.name AS examiner_name,
                slot_examiner.email AS examiner_email,

                ev.id AS evaluation_id,
                COALESCE(ev.status, 'NOT_EVALUATED') AS evaluation_status,
                ev.total_marks,
                ev.remarks AS evaluation_remarks,
                ev.evaluation_date,

                evaluation_examiner.name AS evaluated_by

            FROM bookings b

            JOIN users u
                ON u.id = b.student_id

            JOIN slots s
                ON s.id = b.slot_id

            JOIN examinations e
                ON e.id = s.examination_id

            LEFT JOIN courses course
                ON course.id = e.course_id

            LEFT JOIN users slot_examiner
                ON slot_examiner.id = s.examiner_id

            LEFT JOIN evaluations ev
                ON ev.booking_id = b.id

            LEFT JOIN users evaluation_examiner
                ON evaluation_examiner.id = ev.examiner_id
        '''

        params = []

        if q:
            sql += '''
                WHERE
                    u.name LIKE ?
                    OR u.email LIKE ?
                    OR e.name LIKE ?
                    OR course.course_code LIKE ?
                    OR slot_examiner.name LIKE ?
            '''
            search = f'%{q}%'
            params = [search] * 5

        sql += '''
            ORDER BY
                s.slot_date DESC,
                s.start_time DESC,
                b.id DESC
        '''

        rows = c.execute(sql, params).fetchall()

        return jsonify(
            bookings=[dict(row) for row in rows]
        )

    finally:
        c.close()
# ---------- reports ----------
@admin_bp.get('/reports')
@require_role('ADMIN')
def get_reports():
    c = get_db()
    try:
        report_rows = c.execute(
            '''
            SELECT
                e.id AS examination_id,
                e.name AS examination_name,
                e.exam_type,
                e.status,
                e.max_marks,
                e.results_published,

                course.course_code,
                course.course_name,

                COUNT(DISTINCT b.id) AS total_bookings,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'BOOKED'
                    THEN b.id
                END) AS booked_bookings,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'CANCELLED'
                    THEN b.id
                END) AS cancelled_bookings,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'COMPLETED'
                    THEN b.id
                END) AS completed_bookings,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'COMPLETED'
                     AND ev.status = 'SUBMITTED'
                    THEN b.id
                END) AS evaluated_bookings,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'COMPLETED'
                     AND (
                         ev.id IS NULL
                         OR ev.status != 'SUBMITTED'
                     )
                    THEN b.id
                END) AS pending_evaluations,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'BOOKED'
                    THEN b.id
                END) AS bookings_awaiting_completion

            FROM examinations e

            LEFT JOIN courses course
                ON course.id = e.course_id

            LEFT JOIN slots s
                ON s.examination_id = e.id

            LEFT JOIN bookings b
                ON b.slot_id = s.id

            LEFT JOIN evaluations ev
                ON ev.booking_id = b.id

            GROUP BY
                e.id

            ORDER BY
                e.created_at DESC
            '''
        ).fetchall()

        examiner_rows = c.execute(
            '''
            SELECT
                u.id AS examiner_id,
                u.name AS examiner_name,
                u.email AS examiner_email,

                COUNT(DISTINCT ee.examination_id)
                    AS total_examinations,

                COUNT(DISTINCT b.id)
                    AS total_bookings,

                COUNT(DISTINCT CASE
                    WHEN b.status = 'COMPLETED'
                    THEN b.id
                END) AS completed_bookings,

                COUNT(DISTINCT CASE
                    WHEN ev.status = 'SUBMITTED'
                    THEN b.id
                END) AS evaluated_bookings

            FROM users u

            LEFT JOIN examination_examiners ee
                ON ee.examiner_id = u.id

            LEFT JOIN slots s
                ON s.examination_id = ee.examination_id
               AND s.examiner_id = u.id

            LEFT JOIN bookings b
                ON b.slot_id = s.id

            LEFT JOIN evaluations ev
                ON ev.booking_id = b.id

            WHERE u.role = 'EXAMINER'

            GROUP BY u.id

            ORDER BY
                total_bookings DESC,
                u.name

            LIMIT 10
            '''
        ).fetchall()

        return jsonify(
            reports=[dict(row) for row in report_rows],
            most_active_examiners=[
                dict(row) for row in examiner_rows
            ]
        )

    finally:
        c.close()

 
# ---------- publish results ----------
 
@admin_bp.post('/examinations/<int:eid>/publish-results')
@require_role('ADMIN')
def publish_exam_results(eid):
    c = get_db()
    try:
        exam = c.execute(
            'SELECT id, name, status, results_published FROM examinations WHERE id=?',
            (eid,)
        ).fetchone()
 
        if not exam:
            return _bad('Examination not found.', 404)
 
        if exam['status'] != 'COMPLETED':
            return _bad('Only completed examinations can have results published.')
 
        # every completed booking needs a submitted evaluation first
        pending = c.execute(
            '''
            SELECT COUNT(*)
            FROM bookings b
            JOIN slots s ON s.id = b.slot_id
            LEFT JOIN evaluations ev ON ev.booking_id = b.id
            WHERE s.examination_id = ?
              AND b.status = 'COMPLETED'
              AND (ev.id IS NULL OR ev.status != 'SUBMITTED')
            ''',
            (eid,)
        ).fetchone()[0]
 
        if pending > 0:
            return _bad(
                f'Cannot publish results. {pending} completed booking(s) '
                'still have pending evaluations.'
            )
 
        if exam['results_published']:
            return jsonify(
                message='Results have already been published.',
                examination_id=eid,
                results_published=True
            ), 200
 
        c.execute(
            'UPDATE examinations SET results_published = 1 WHERE id = ?', (eid,)
        )
        c.commit()
        _invalidate(eid)
 
        return jsonify(
            message='Examination results published successfully.',
            examination_id=eid,
            results_published=True
        ), 200
    except Exception as exc:
        c.rollback()
        return _bad(f'Could not publish examination results: {exc}', 500)
    finally:
        c.close()
 