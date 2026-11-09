import uuid
 
from flask import Blueprint, jsonify, send_from_directory, session
 
from database import get_db
from common import require_role
from tasks import generate_student_export, EXPORT_DIR
 
jobs_bp = Blueprint("jobs", __name__, url_prefix="/api/student")
 
 
def _clean_task_id(task_id):
    """Return the task id as a normalized UUID string, or None if invalid."""
    try:
        return str(uuid.UUID(str(task_id)))
    except (ValueError, TypeError, AttributeError):
        return None
 
 
@jobs_bp.post("/exports")
@require_role("STUDENT")
def create_export():
    task_id = str(uuid.uuid4())
    student_id = session["user_id"]
 
    # save the job row first so the status endpoint works right away
    c = get_db()
    try:
        c.execute(
            "INSERT INTO export_jobs (task_id, student_id) VALUES (?, ?)",
            (task_id, student_id)
        )
        c.commit()
    finally:
        c.close()
 
    try:
        generate_student_export.delay(task_id, student_id)
    except Exception as exc:
        # couldn't reach the broker, so mark the job as failed
        c = get_db()
        try:
            c.execute(
                "UPDATE export_jobs SET status = 'FAILED', error = ? WHERE task_id = ?",
                (str(exc)[:500], task_id)
            )
            c.commit()
        finally:
            c.close()
 
        return jsonify(
            error="Could not queue export. "
                  "Confirm Redis and Celery worker are running."
        ), 503
 
    return jsonify(message="Export queued.", task_id=task_id), 202
 
 
@jobs_bp.get("/exports/<task_id>")
@require_role("STUDENT")
def export_status(task_id):
    task_id = _clean_task_id(task_id)
 
    if not task_id:
        return jsonify(error="Invalid export ID."), 400
 
    c = get_db()
    try:
        # student_id in the filter so nobody can look at another student's job
        row = c.execute(
            "SELECT * FROM export_jobs WHERE task_id = ? AND student_id = ?",
            (task_id, session["user_id"])
        ).fetchone()
 
        if not row:
            return jsonify(error="Export not found."), 404
 
        result = dict(row)
 
        if result["status"] == "COMPLETED":
            result["download_url"] = f"/api/student/exports/{task_id}/download"
            result["alert"] = "Your examination history CSV is ready."
 
        return jsonify(job=result)
    finally:
        c.close()
 
 
@jobs_bp.get("/exports/<task_id>/download")
@require_role("STUDENT")
def download_export(task_id):
    task_id = _clean_task_id(task_id)
 
    if not task_id:
        return jsonify(error="Invalid export ID."), 400
 
    c = get_db()
    try:
        row = c.execute(
            """
            SELECT filename
            FROM export_jobs
            WHERE task_id = ?
              AND student_id = ?
              AND status = 'COMPLETED'
            """,
            (task_id, session["user_id"])
        ).fetchone()
 
        if not row or not row["filename"]:
            return jsonify(error="Completed export not found."), 404
 
        return send_from_directory(EXPORT_DIR, row["filename"], as_attachment=True)
    finally:
        c.close()
 