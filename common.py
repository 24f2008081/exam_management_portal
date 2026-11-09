from functools import wraps
 
from flask import jsonify, session
 
from database import get_db
 
 
def require_role(*roles):
    """Route decorator: only let logged-in, active users with one of `roles` through."""
 
    def deco(fn):
 
        @wraps(fn)
        def wrapped(*args, **kwargs):
            uid = session.get("user_id")
            role = session.get("role")
 
            if not uid:
                return jsonify(error="Authentication required."), 401
 
            # always re-check the database, the session alone isn't trusted
            c = get_db()
            try:
                user = c.execute(
                    "SELECT role, status FROM users WHERE id = ?", (uid,)
                ).fetchone()
 
                if not user or user["status"] != "ACTIVE":
                    session.clear()
                    return jsonify(error="Account inactive."), 401
 
                # role changed since login, force a fresh login
                if user["role"] != role:
                    session.clear()
                    return jsonify(error="Session role is invalid."), 401
 
                current_role = user["role"]
            finally:
                c.close()
 
            if current_role not in roles:
                return jsonify(error="You are not authorized."), 403
 
            return fn(*args, **kwargs)
 
        return wrapped
 
    return deco
 
 
def error(message, code=400):
    return jsonify(error=message), code
 