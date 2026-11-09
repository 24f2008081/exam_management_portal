import os
import json
 
import redis
 
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
 
# cache lifetimes in seconds
DEFAULT_TTL = 300
EXAMINATION_TTL = 120
SCHEDULE_TTL = 60
RUBRIC_TTL = 300
 
client = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
    health_check_interval=30,
)
 
 
# Every helper below swallows Redis errors on purpose: if Redis is down the
# app should just fall back to hitting the database, not crash.
 
def check_redis():
    try:
        return bool(client.ping())
    except redis.RedisError:
        return False
 
 
def get_cached(key):
    try:
        value = client.get(key)
        if value is None:
            return None
        return json.loads(value)
    except (redis.RedisError, ValueError, TypeError):
        return None
 
 
def set_cached(key, value, ttl=DEFAULT_TTL):
    try:
        ttl = max(1, int(ttl))
        # default=str so datetimes etc. don't break serialization
        client.setex(key, ttl, json.dumps(value, default=str))
        return True
    except (redis.RedisError, TypeError, ValueError, OverflowError):
        return False
 
 
def get_or_set_cache(key, loader, ttl=DEFAULT_TTL):
    """Return the cached value, or call loader() and cache what it returns.
 
    loader is usually a small function that queries SQLite.
    """
    cached_value = get_cached(key)
 
    if cached_value is not None:
        return cached_value
 
    value = loader()
 
    if value is not None:
        set_cached(key, value, ttl)
 
    return value
 
 
def delete_cached(key):
    try:
        client.delete(key)
        return True
    except redis.RedisError:
        return False
 
 
def delete_cache_pattern(pattern):
    try:
        keys = list(client.scan_iter(match=pattern, count=200))
        if keys:
            client.delete(*keys)
        return True
    except redis.RedisError:
        return False
 
 
def invalidate_examination_cache(exam_id=None):
    # Wipes everything on purpose. Lists and schedules are cached separately
    # for admins, examiners and students, so targeting one exam would leave
    # stale copies behind. exam_id is accepted but not used.
    for pattern in ("emp:examinations:*", "emp:schedules:*", "emp:rubrics:*"):
        delete_cache_pattern(pattern)
 
 
def invalidate_booking_cache(exam_id=None):
    # called after a student books or cancels a slot
    delete_cache_pattern("emp:schedules:*")
    delete_cache_pattern("emp:examinations:*")
 
    if exam_id is not None:
        delete_cache_pattern(f"emp:rubrics:{exam_id}*")
 
 
def invalidate_rubric_cache(exam_id=None):
    if exam_id is None:
        delete_cache_pattern("emp:rubrics:*")
    else:
        delete_cache_pattern(f"emp:rubrics:{exam_id}*")
 
 
def clear_all_emp_cache():
    delete_cache_pattern("emp:*")
 