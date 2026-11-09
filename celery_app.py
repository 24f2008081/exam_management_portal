import os
from pathlib import Path
 
from dotenv import load_dotenv
from celery import Celery
from celery.schedules import crontab
 
BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
load_dotenv(PROJECT_ROOT / ".env")
 
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
 
# Redis is both the broker and the result backend
celery_app = Celery(
    "emp",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["tasks"],
)
 
celery_app.conf.update(
    # crontab times below are in IST, Celery stores everything in UTC internally
    timezone="Asia/Kolkata",
    enable_utc=True,
 
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
 
    task_track_started=True,
    result_expires=86400,  # keep task results for a day
    broker_connection_retry_on_startup=True,
 
    beat_schedule={
        "daily-reminders": {
            "task": "tasks.send_daily_reminders",
            "schedule": crontab(hour=8, minute=0),
        },
        "monthly-admin-report": {
            "task": "tasks.send_monthly_report",
            "schedule": crontab(day_of_month=1, hour=9, minute=0),
        },
    },
)
 