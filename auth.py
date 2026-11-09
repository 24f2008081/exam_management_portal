import re
import sqlite3
 
from flask import Blueprint, request, jsonify, session
 
from database import get_db, hash_password, verify_password
 
auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")
 
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
 
 
@auth_bp.post("/register")
def register():
    data = request.get_json(silent=True) or {}
 
    if not isinstance(data, dict):
        return jsonify(error="Invalid request data."), 400
 
    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = data.get("password", "")
 
    if not name or not re.match(EMAIL_PATTERN, email):
        return jsonify(error="Enter a valid name and email."), 400
 
    if not isinstance(password, str) or len(password) < 8:
        return jsonify(error="Password must contain at least 8 characters."), 400
 
    salt, digest = hash_password(password)
    c = get_db()
 
    try:
        # self-registration is always a student account
        c.execute(
            """
            INSERT INTO users
                (name, email, password_hash, password_salt, role)
            VALUES (?, ?, ?, ?, 'STUDENT')
            """,
            (name, email, digest, salt)
        )
        c.commit()
        return jsonify(message="Student account created."), 201
 
    except sqlite3.IntegrityError:
        return jsonify(error="Email is already registered."), 409
 
    except sqlite3.Error:
        return jsonify(error="Registration failed."), 500
 
    finally:
        c.close()
 
 
@auth_bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
 
    if not isinstance(data, dict):
        return jsonify(error="Invalid request data."), 400
 
    email = str(data.get("email", "")).strip().lower()
    password = data.get("password", "")
 
    if not email or not isinstance(password, str):
        return jsonify(error="Invalid email or password."), 401
 
    c = get_db()
 
    try:
        user = c.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
 
        # same message for unknown user, inactive user and wrong password,
        # so the response doesn't reveal which emails exist
        if (
            not user
            or user["status"] != "ACTIVE"
            or not verify_password(
                password, user["password_salt"], user["password_hash"]
            )
        ):
            return jsonify(error="Invalid email or password."), 401
 
        session.clear()
        session["user_id"] = user["id"]
        session["role"] = user["role"]
 
        return jsonify(
            user={
                "id": user["id"],
                "name": user["name"],
                "email": user["email"],
                "role": user["role"],
            }
        ), 200
 
    finally:
        c.close()
 
 
@auth_bp.get("/me")
def me():
    if not session.get("user_id"):
        return jsonify(error="Not logged in."), 401
 
    c = get_db()
 
    try:
        user = c.execute(
            """
            SELECT id, name, email, role, department, contact
            FROM users
            WHERE id = ? AND status = 'ACTIVE'
            """,
            (session["user_id"],)
        ).fetchone()
 
        # account was deactivated or deleted after the session was created
        if not user:
            session.clear()
            return jsonify(error="Session expired."), 401
 
        return jsonify(user=dict(user)), 200
 
    finally:
        c.close()
 
 
@auth_bp.post("/logout")
def logout():
    session.clear()
    return jsonify(message="Signed out."), 200
 