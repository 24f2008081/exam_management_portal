import os
from pathlib import Path
 
from dotenv import load_dotenv
 
BASE = Path(__file__).resolve().parent
PROJECT_ROOT = BASE.parent
 
# .env has to be loaded before the imports below, since some of them
# read environment variables at import time
load_dotenv(PROJECT_ROOT / ".env")
 
from flask import Flask, send_from_directory, jsonify
 
from database import init_db
from auth import auth_bp
from admin import admin_bp
from examiner import examiner_bp
from student import student_bp
from jobs import jobs_bp
 
 
def create_app():
    app = Flask(
        __name__,
        static_folder=str(PROJECT_ROOT / "frontend" / "static"),
        template_folder=str(PROJECT_ROOT / "frontend" / "templates"),
    )
 
    app.config.update(
        SECRET_KEY=os.getenv("EMP_SECRET_KEY", "change-this-development-secret"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,  # 2 MB upload limit
    )
 
    init_db()
 
    for bp in (auth_bp, admin_bp, examiner_bp, student_bp, jobs_bp):
        app.register_blueprint(bp)
 
    @app.get("/")
    def index():
        return send_from_directory(app.template_folder, "index.html")
 
    @app.get("/api/health")
    def health():
        from cache import check_redis
 
        return jsonify(status="ok", redis=check_redis())
 
    @app.get("/static/<path:filename>")
    def static_files(filename):
        return send_from_directory(app.static_folder, filename)
 
    return app
 
 
app = create_app()
 
 
if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
    )
 