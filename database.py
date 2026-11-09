import os
import sqlite3
import hashlib
import secrets
from pathlib import Path
 
BASE = Path(__file__).resolve().parent
 
DB_PATH = Path(os.getenv("EMP_DATABASE", str(BASE / "emp.db")))
 
 
def get_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
 
    con = sqlite3.connect(str(DB_PATH), timeout=20)
    con.row_factory = sqlite3.Row
 
    # SQLite doesn't enforce foreign keys unless asked to, per connection
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 20000")
 
    return con
 
 
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
 
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        200_000,
    ).hex()
 
    return salt, digest
 
 
def verify_password(password, salt, expected):
    if not all(isinstance(x, str) for x in (password, salt, expected)):
        return False
 
    actual = hash_password(password, salt)[1]
 
    # constant-time compare
    return secrets.compare_digest(actual, expected)
 
 
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('ADMIN', 'EXAMINER', 'STUDENT')),
    department TEXT DEFAULT '',
    contact TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
 
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    course_code TEXT NOT NULL UNIQUE,
    course_name TEXT NOT NULL,
    description TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
 
CREATE TABLE IF NOT EXISTS examinations (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id),
    name TEXT NOT NULL,
    exam_type TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK(duration_minutes > 0),
    max_marks REAL NOT NULL CHECK(max_marks > 0),
 
    slot_creation_start TEXT,
    slot_creation_end TEXT,
    booking_start TEXT,
    booking_end TEXT,
 
    instructions TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'DRAFT',
 
    manual_override INTEGER NOT NULL DEFAULT 0
        CHECK(manual_override IN (0, 1)),
 
    results_published INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
 
CREATE TABLE IF NOT EXISTS examination_examiners (
    examination_id INTEGER NOT NULL
        REFERENCES examinations(id) ON DELETE CASCADE,
    examiner_id INTEGER NOT NULL
        REFERENCES users(id),
    PRIMARY KEY(examination_id, examiner_id)
);
 
CREATE TABLE IF NOT EXISTS rubrics (
    id INTEGER PRIMARY KEY,
    examination_id INTEGER NOT NULL
        REFERENCES examinations(id) ON DELETE CASCADE,
    criterion_name TEXT NOT NULL,
    max_marks REAL NOT NULL CHECK(max_marks > 0),
    weightage REAL DEFAULT 0,
    description TEXT DEFAULT ''
);
 
CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY,
    examination_id INTEGER NOT NULL
        REFERENCES examinations(id) ON DELETE CASCADE,
    examiner_id INTEGER NOT NULL
        REFERENCES users(id),
    slot_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity > 0),
    status TEXT NOT NULL DEFAULT 'AVAILABLE',
    meeting_link TEXT DEFAULT ''
);
 
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL
        REFERENCES users(id),
    slot_id INTEGER NOT NULL
        REFERENCES slots(id),
    booking_date TEXT DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'BOOKED'
);
 
CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY,
    booking_id INTEGER NOT NULL UNIQUE
        REFERENCES bookings(id),
    student_id INTEGER NOT NULL
        REFERENCES users(id),
    examiner_id INTEGER NOT NULL
        REFERENCES users(id),
    total_marks REAL,
    remarks TEXT DEFAULT '',
    evaluation_date TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING'
);
 
CREATE TABLE IF NOT EXISTS evaluation_scores (
    id INTEGER PRIMARY KEY,
    evaluation_id INTEGER NOT NULL
        REFERENCES evaluations(id) ON DELETE CASCADE,
    rubric_id INTEGER NOT NULL
        REFERENCES rubrics(id),
    marks_obtained REAL NOT NULL CHECK(marks_obtained >= 0),
    UNIQUE(evaluation_id, rubric_id)
);
 
CREATE TABLE IF NOT EXISTS export_jobs (
    id INTEGER PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE,
    student_id INTEGER NOT NULL
        REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'QUEUED',
    filename TEXT,
    error TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);
 
CREATE INDEX IF NOT EXISTS idx_exam_status
ON examinations(status);
 
CREATE INDEX IF NOT EXISTS idx_slots_exam
ON slots(examination_id);
 
CREATE INDEX IF NOT EXISTS idx_slots_date
ON slots(slot_date, start_time);
 
CREATE INDEX IF NOT EXISTS idx_booking_student
ON bookings(student_id, status);
 
CREATE INDEX IF NOT EXISTS idx_booking_slot
ON bookings(slot_id, status);
 
-- a student can't hold two active bookings for the same slot
CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_student_slot
ON bookings(student_id, slot_id)
WHERE status = 'BOOKED';
 
CREATE INDEX IF NOT EXISTS idx_evaluation_student
ON evaluations(student_id, status);
 
-- only one ADMIN row can ever exist
CREATE UNIQUE INDEX IF NOT EXISTS idx_only_one_admin
ON users(role)
WHERE role = 'ADMIN';
"""
 
 
def migrate_database(con):
    """Patch older databases without touching existing examination rows."""
    columns = {
        row["name"]
        for row in con.execute("PRAGMA table_info(examinations)").fetchall()
    }
 
    if "manual_override" not in columns:
        con.execute(
            """
            ALTER TABLE examinations
            ADD COLUMN manual_override INTEGER NOT NULL DEFAULT 0
            """
        )
 
    con.execute(
        "UPDATE examinations SET manual_override = 0 WHERE manual_override IS NULL"
    )
 
 
def init_db():
    con = get_db()
 
    try:
        con.executescript(SCHEMA)
        migrate_database(con)
 
        admin_count = con.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'ADMIN'"
        ).fetchone()[0]
 
        # first run: create the admin account from environment variables
        if admin_count == 0:
            email = os.getenv("EMP_ADMIN_EMAIL", "admin@emp.local").strip().lower()
            password = os.getenv("EMP_ADMIN_PASSWORD")
 
            if not password:
                raise RuntimeError(
                    "Set EMP_ADMIN_PASSWORD in your .env file "
                    "before first startup."
                )
 
            salt, digest = hash_password(password)
 
            con.execute(
                """
                INSERT INTO users(name, email, password_hash, password_salt, role)
                VALUES (?, ?, ?, ?, 'ADMIN')
                """,
                ("Administrator", email, digest, salt)
            )
 
        con.commit()
 
    except Exception:
        con.rollback()
        raise
 
    finally:
        con.close()
 